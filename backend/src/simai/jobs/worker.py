"""Job worker: claims jobs, renews their leases and records the outcome.

Handlers are injected by the composition root (``simai.runtime``), so this module
knows nothing about runs or events.
"""

import asyncio
import contextlib
import logging
import os
import secrets
import socket
from collections.abc import Awaitable, Callable
from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from simai.core.pg import Listener
from simai.jobs import queue
from simai.jobs.models import Job

logger = logging.getLogger(__name__)

Handler = Callable[[Job], Awaitable[None]]


class RetryLater(Exception):  # noqa: N818 - control flow, not an error
    """Raised by a handler whose resource is busy: the job is retried, not failed."""

    def __init__(self, delay: float = 1.0) -> None:
        super().__init__(f"retry in {delay}s")
        self.delay = delay


class Worker:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        handlers: dict[str, Handler],
        *,
        listener: Listener | None = None,
        concurrency: int = 4,
        lease_seconds: float = 60.0,
        poll_seconds: float = 2.0,
        shutdown_grace_seconds: float = 20.0,
        worker_id: str | None = None,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._handlers = handlers
        self._listener = listener
        self.concurrency = concurrency
        self.lease = timedelta(seconds=lease_seconds)
        self.poll_seconds = poll_seconds
        self.shutdown_grace_seconds = shutdown_grace_seconds
        self.worker_id = worker_id or (
            f"{socket.gethostname()[:32]}:{os.getpid()}:{secrets.token_hex(3)}"
        )
        self._inflight: set[asyncio.Task[None]] = set()
        self._freed = asyncio.Event()

    @property
    def busy(self) -> int:
        return len(self._inflight)

    async def run(self, stop: asyncio.Event) -> None:
        logger.info("worker_started", extra={"worker_id": self.worker_id})
        try:
            while not stop.is_set():
                if not await self._fill():
                    await self._idle(stop)
        finally:
            await self._shutdown()

    async def _fill(self) -> bool:
        claimed = False
        while len(self._inflight) < self.concurrency:
            try:
                job = await self._claim()
            except Exception:
                logger.exception("job_claim_failed")
                return claimed
            if job is None:
                break
            task = asyncio.create_task(self._execute(job), name=f"job-{job.kind}-{job.id}")
            self._inflight.add(task)
            task.add_done_callback(self._done)
            claimed = True
        return claimed

    def _done(self, task: asyncio.Task[None]) -> None:
        self._inflight.discard(task)
        self._freed.set()

    async def _idle(self, stop: asyncio.Event) -> None:
        self._freed.clear()
        waits: list[asyncio.Task[object]] = [
            asyncio.create_task(stop.wait()),
            asyncio.create_task(self._freed.wait()),
        ]
        if self._listener is not None:
            waits.append(asyncio.create_task(self._listener.wait("*", self.poll_seconds)))
        else:
            waits.append(asyncio.create_task(asyncio.sleep(self.poll_seconds)))
        try:
            await asyncio.wait(waits, timeout=self.poll_seconds, return_when="FIRST_COMPLETED")
        finally:
            for task in waits:
                task.cancel()

    async def _claim(self) -> Job | None:
        async with self._sessionmaker() as db:
            job = await queue.claim(db, self.worker_id, list(self._handlers), self.lease)
            await db.commit()
            return job

    async def _execute(self, job: Job) -> None:
        beat = asyncio.create_task(self._heartbeat(job))
        try:
            await self._handlers[job.kind](job)
        except RetryLater as retry:
            delay = retry.delay
            await self._settle(lambda db: queue.release(db, job.id, self.worker_id, delay))
        except asyncio.CancelledError:
            # Shutting down: hand the job back so a restart resumes it right away.
            with contextlib.suppress(Exception):
                await self._settle(lambda db: queue.release(db, job.id, self.worker_id, 0.0))
            raise
        except Exception as exc:
            logger.exception("job_failed", extra={"job_id": str(job.id), "kind": job.kind})
            error = f"{type(exc).__name__}: {exc}"
            await self._settle(lambda db: queue.fail(db, job.id, self.worker_id, error))
        else:
            await self._settle(lambda db: queue.complete(db, job.id, self.worker_id))
        finally:
            beat.cancel()

    async def _settle(self, action: Callable[[AsyncSession], Awaitable[object]]) -> None:
        async with self._sessionmaker() as db:
            await action(db)
            await db.commit()

    async def _heartbeat(self, job: Job) -> None:
        interval = max(self.lease.total_seconds() / 3, 0.05)
        while True:
            await asyncio.sleep(interval)
            try:
                async with self._sessionmaker() as db:
                    ours = await queue.heartbeat(db, job.id, self.worker_id, self.lease)
                    await db.commit()
            except Exception:
                logger.warning("job_heartbeat_failed", extra={"job_id": str(job.id)})
                continue
            if not ours:
                logger.warning("job_lease_lost", extra={"job_id": str(job.id)})
                return

    async def _shutdown(self) -> None:
        if not self._inflight:
            return
        _, pending = await asyncio.wait(set(self._inflight), timeout=self.shutdown_grace_seconds)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)

    async def wait_idle(self, limit_seconds: float = 20.0) -> None:
        """Wait until nothing is running or due (tests and embedded mode)."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + limit_seconds
        while True:
            if not self._inflight:
                async with self._sessionmaker() as db:
                    due = await queue.pending_count(db, within=timedelta(seconds=1))
                if due == 0 and not self._inflight:
                    return
            if loop.time() > deadline:
                raise TimeoutError("job queue did not become idle")
            await asyncio.sleep(0.02)
