"""Background work for one process: the job worker and the leader-elected scheduler.

Run by ``python -m simai worker`` (or inside the API with ``SIMAI_EMBEDDED_WORKER``).
Any number of worker processes may run; one of them holds the scheduler lock.
"""

import asyncio
import contextlib
import logging
import signal
import time
from collections.abc import Awaitable, Callable
from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from simai.auth import service as auth
from simai.core.config import Settings
from simai.core.db import create_engine, create_sessionmaker
from simai.core.pg import Listener, advisory_lock
from simai.feeds import service as feeds
from simai.harness import engine as harness_engine
from simai.jobs import queue as jobs
from simai.jobs.worker import Handler, Worker
from simai.notify import service as notify
from simai.proactive import engine as proactive_engine
from simai.runtime import Runtime, build_runtime
from simai.runtime.retention import retention_task
from simai.stream import service as stream
from simai.vault.keyring import Keyring
from simai.workflows import engine as workflow_engine
from simai.workflows import followup

logger = logging.getLogger(__name__)

SCHEDULER_LOCK = "simai:scheduler"
LEADER_TERM_SECONDS = 60.0  # re-acquire the lock regularly (detects a lost connection)
JOB_RETENTION = timedelta(days=7)

Task = Callable[[], Awaitable[object]]


class Background:
    def __init__(
        self,
        runtime: Runtime,
        sessionmaker: async_sessionmaker[AsyncSession],
        engine: AsyncEngine,
        *,
        extra_handlers: dict[str, Handler] | None = None,
        scheduled: list[Task] | None = None,
    ) -> None:
        settings = runtime.settings
        self.runtime = runtime
        self._sessionmaker = sessionmaker
        self._engine = engine
        self.listener = Listener(engine, jobs.CHANNEL)
        handlers: dict[str, Handler] = {
            harness_engine.JOB_KIND: runtime.harness.handle_job,
            proactive_engine.JOB_KIND: runtime.proactive.handle_job,
            workflow_engine.START_JOB: runtime.workflows.handle_start,
            workflow_engine.STEP_JOB: runtime.workflows.handle_step,
            feeds.POLL_JOB: runtime.feeds.handle_job,
        }
        if runtime.push is not None:
            handlers[notify.PUSH_JOB] = runtime.push.handle_job
        handlers.update(extra_handlers or {})
        self.worker = Worker(
            sessionmaker,
            handlers,
            listener=self.listener,
            concurrency=settings.worker_concurrency,
            lease_seconds=settings.job_lease_seconds,
            poll_seconds=settings.worker_poll_seconds,
        )
        # Fired on every scheduler tick (schedules, deadlines).
        self.scheduled: list[Task] = [
            runtime.proactive.tick,
            runtime.feeds.schedule_due,
            *(scheduled or []),
        ]
        self._last_maintenance = 0.0
        self._last_retention: float | None = None  # first pass soon after start

    async def run(self, stop: asyncio.Event) -> None:
        await self.listener.start()
        try:
            await asyncio.gather(self.worker.run(stop), self._schedule(stop))
        finally:
            await self.listener.close()

    async def _schedule(self, stop: asyncio.Event) -> None:
        tick = self.runtime.settings.scheduler_tick_seconds
        while not stop.is_set():
            try:
                async with advisory_lock(self._engine, SCHEDULER_LOCK) as leader:
                    term_end = time.monotonic() + (LEADER_TERM_SECONDS if leader else tick * 2)
                    while not stop.is_set() and time.monotonic() < term_end:
                        if leader:
                            await self.tick()
                        await _wait(stop, tick)
            except Exception:
                logger.exception("scheduler_failed")
                await _wait(stop, tick)

    async def tick(self) -> None:
        """One scheduler pass. Each task is isolated: one failing does not stop the others."""
        for task in self.scheduled:
            await _guarded(task)
        now = time.monotonic()
        if now - self._last_maintenance >= self.runtime.settings.maintenance_interval_seconds:
            self._last_maintenance = now
            await self.maintenance()
        interval = self.runtime.settings.retention_interval_seconds
        if self._last_retention is None or now - self._last_retention >= interval:
            self._last_retention = now
            await _guarded(self._retention)
        await self.listener.ensure()

    async def maintenance(self) -> None:
        runtime = self.runtime
        await _guarded(runtime.harness.expire_approvals)
        await _guarded(runtime.harness.reconcile)
        await _guarded(self._memory_backfill)
        await _guarded(self._memory_retention)
        await _guarded(runtime.integrations.health_check)
        await _guarded(runtime.workflows.expire)
        await _guarded(runtime.mcp.refresh_due)
        await _guarded(self._purge)

    async def _retention(self) -> None:
        s = self.runtime.settings
        policy = auth.SessionPolicy(
            idle_ttl=timedelta(hours=s.session_idle_ttl_hours),
            absolute_ttl=timedelta(hours=s.session_absolute_ttl_hours),
        )
        await retention_task(self._sessionmaker, s, policy)

    async def _memory_backfill(self) -> None:
        async with self._sessionmaker() as db:
            if await self.runtime.memory.backfill(db):
                await db.commit()

    async def _memory_retention(self) -> None:
        async with self._sessionmaker() as db:
            if await self.runtime.memory.purge_expired(db):
                await db.commit()

    async def _purge(self) -> None:
        async with self._sessionmaker() as db:
            await self.runtime.bus.purge(db)
            await stream.purge(db)
            await jobs.purge(db, JOB_RETENTION)
            await notify.purge(db)
            await self.runtime.proactive.purge(db)
            await self.runtime.workflows.purge(db)
            await followup.purge(db)
            await self.runtime.feeds.purge(db)
            await self.runtime.integrations.purge_states(db)
            await db.commit()


async def _guarded(task: Task) -> None:
    try:
        await task()
    except Exception:
        logger.exception("scheduled_task_failed", extra={"task": getattr(task, "__name__", "")})


async def _wait(stop: asyncio.Event, seconds: float) -> None:
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(stop.wait(), seconds)


async def run_worker(settings: Settings) -> None:
    """``python -m simai worker``: run jobs and the scheduler until SIGTERM/SIGINT."""
    engine = create_engine(settings.database_url.get_secret_value())
    sessionmaker = create_sessionmaker(engine)
    keyring = Keyring.from_file(settings.master_key_file) if settings.master_key_file else None
    runtime = build_runtime(settings, sessionmaker, keyring=keyring)
    if not runtime.providers:
        logger.warning("No model provider configured: runs will fail until one is set")
    background = Background(runtime, sessionmaker, engine)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    try:
        await background.run(stop)
    finally:
        await runtime.aclose()
        await engine.dispose()
