"""Job queue, run event bus, advisory locks, and the real-process worker crash test."""

import asyncio
import os
import signal
import subprocess
import sys
import threading
import uuid
from collections.abc import Iterator
from datetime import timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from simai.core.clock import utcnow
from simai.core.config import Settings
from simai.core.pg import Listener, advisory_lock
from simai.harness import events as events_module
from simai.harness.events import CHANNEL, RunEventBus
from simai.harness.models import Run, RunEventRow
from simai.harness.state import RunStatus
from simai.jobs import queue
from simai.jobs.models import Job
from simai.jobs.worker import RetryLater, Worker
from tests.fakes import ScriptedProvider, reply
from tests.integration.runtime_env import running
from tests.support import llm_stub

BACKEND_DIR = Path(__file__).resolve().parents[2]
LEASE = timedelta(seconds=30)


@pytest.fixture
def maker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


# ----- queue -----------------------------------------------------------------------


async def test_enqueue_dedupe_and_skip_locked_claims(
    db: AsyncSession, maker: async_sessionmaker[AsyncSession]
) -> None:
    first = await queue.enqueue(db, "t.kind", {"n": 1}, dedupe_key="same")
    again = await queue.enqueue(db, "t.kind", {"n": 2}, dedupe_key="same")
    await queue.enqueue(db, "t.kind", {"n": 3})
    await db.commit()
    assert first is not None and again is None
    assert len((await db.execute(select(Job))).scalars().all()) == 2

    # Two workers claiming at the same time get different jobs (SKIP LOCKED).
    async with maker() as a, maker() as b:
        job_a = await queue.claim(a, "A", ["t.kind"], LEASE)
        job_b = await queue.claim(b, "B", ["t.kind"], LEASE)
        assert job_a is not None and job_b is not None and job_a.id != job_b.id
        async with maker() as c:
            assert await queue.claim(c, "C", ["t.kind"], LEASE) is None
        await a.commit()
        await b.commit()


async def test_expired_lease_is_reclaimed_and_gives_up_after_max_attempts(
    db: AsyncSession, maker: async_sessionmaker[AsyncSession]
) -> None:
    await queue.enqueue(db, "t.kind", {}, max_attempts=2)
    await db.commit()
    for attempt, worker_id in enumerate(("A", "B"), start=1):
        async with maker() as s:
            job = await queue.claim(s, worker_id, ["t.kind"], LEASE)
            assert job is not None and job.attempts == attempt
            await s.commit()
        # The worker dies: its lease runs out.
        await db.execute(update(Job).values(lease_until=utcnow() - timedelta(seconds=1)))
        await db.commit()
    async with maker() as s:
        assert await queue.claim(s, "C", ["t.kind"], LEASE) is None
        await s.commit()
    db.expire_all()
    job = (await db.execute(select(Job))).scalar_one()
    assert job.status == "dead" and job.last_error == "lease expired too many times"


async def test_failures_back_off_then_die(
    db: AsyncSession, maker: async_sessionmaker[AsyncSession]
) -> None:
    await queue.enqueue(db, "t.kind", {}, max_attempts=2)
    await db.commit()
    async with maker() as s:
        job = await queue.claim(s, "A", ["t.kind"], LEASE)
        assert job is not None
        assert await queue.fail(s, job.id, "A", "boom") == "queued"
        await s.commit()
    db.expire_all()
    job = (await db.execute(select(Job))).scalar_one()
    assert job.run_after > utcnow()  # backoff
    async with maker() as s:
        assert await queue.claim(s, "A", ["t.kind"], LEASE) is None  # not due yet
        await s.execute(update(Job).values(run_after=utcnow()))
        job = await queue.claim(s, "A", ["t.kind"], LEASE)
        assert job is not None
        assert await queue.fail(s, job.id, "A", "boom again") == "dead"
        # Another worker cannot settle a job it does not hold.
        assert await queue.fail(s, job.id, "B", "x") == "lost"
        await s.commit()


async def test_worker_runs_retries_and_releases(
    db: AsyncSession, maker: async_sessionmaker[AsyncSession]
) -> None:
    seen: list[str] = []
    busy_once = {"left": 1}

    async def handler(job: Job) -> None:
        if job.payload.get("busy") and busy_once["left"]:
            busy_once["left"] -= 1
            raise RetryLater(0.0)
        if job.payload.get("crash"):
            raise ValueError("handler failed")
        seen.append(job.payload["name"])

    async with maker() as s:
        await queue.enqueue(s, "t.ok", {"name": "a"})
        await queue.enqueue(s, "t.ok", {"name": "b", "busy": True})
        await queue.enqueue(s, "t.ok", {"name": "c", "crash": True}, max_attempts=1)
        await s.commit()
    worker = Worker(maker, {"t.ok": handler}, poll_seconds=0.02, lease_seconds=5)
    stop = asyncio.Event()
    task = asyncio.create_task(worker.run(stop))
    await worker.wait_idle()
    stop.set()
    await task
    assert sorted(seen) == ["a", "b"]
    async with maker() as s:
        jobs = {j.payload["name"]: j for j in (await s.execute(select(Job))).scalars()}
    assert jobs["a"].status == jobs["b"].status == "done"
    assert jobs["b"].attempts == 1  # the busy retry did not count
    assert jobs["c"].status == "dead" and "handler failed" in (jobs["c"].last_error or "")


# ----- locks and notifications -------------------------------------------------------


async def test_advisory_lock_is_exclusive_and_released(
    db: AsyncSession, engine: AsyncEngine
) -> None:
    async with advisory_lock(engine, "test:lock") as first:
        assert first
        async with advisory_lock(engine, "test:lock") as second:
            assert not second
    async with advisory_lock(engine, "test:lock") as again:
        assert again


async def test_run_event_bus_replays_resumes_and_streams_live(
    engine: AsyncEngine, maker: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(events_module, "KEEPALIVE_SECONDS", 0.05)
    listener = Listener(engine, CHANNEL)
    await listener.start()
    bus = RunEventBus(maker, listener)
    run_id = uuid.uuid4()
    try:
        for i in range(3):
            await bus.publish(run_id, "text.delta", {"i": i})
        received: list[str | None] = []
        seqs: list[int] = []

        async def consume(after: int = 0) -> None:
            async for event in bus.subscribe(run_id, after):
                received.append(event.type if event else None)
                if event:
                    seqs.append(event.seq)

        task = asyncio.create_task(consume())
        await asyncio.sleep(0.2)  # idle: keep-alive ticks
        await bus.publish(run_id, "text.delta", {"i": 3})
        await bus.close(run_id)
        await asyncio.wait_for(task, 3)
        assert [r for r in received if r] == ["text.delta"] * 4
        assert None in received
        assert seqs == sorted(seqs)

        # Resume after the second event (Last-Event-ID).
        tail = [e async for e in bus.subscribe(run_id, after=seqs[1])]
        assert [e.data for e in tail if e] == [{"i": 2}, {"i": 3}]
        # A paused run that resumes: events after a close marker keep streaming.
        await bus.publish(run_id, "run.status", {"status": "queued"})
        await bus.close(run_id)
        resumed = [e async for e in bus.subscribe(run_id, after=seqs[-1])]
        assert [e.type for e in resumed if e] == ["run.status"]
        assert await bus.has(run_id) and not await bus.has(uuid.uuid4())
    finally:
        await listener.close()


async def test_run_events_are_purged_after_the_run_ends(
    settings: Settings, db: AsyncSession
) -> None:
    async with running(settings, db, ScriptedProvider(reply("ok"))) as env:
        _, run_id = await env.say("x")
        await env.settle()
        assert await env.runtime.bus.has(uuid.UUID(run_id))
        await db.execute(update(Run).values(ended_at=utcnow() - timedelta(minutes=11)))
        await db.commit()
        assert await env.runtime.bus.purge(db) > 0
        await db.commit()
        assert not await env.runtime.bus.has(uuid.UUID(run_id))
        # The stream still answers with the stored status.
        resp = await env.client.get(f"/api/runs/{run_id}/events")
        assert '"status": "completed"' in resp.text or '"status":"completed"' in resp.text


# ----- the acceptance test: kill a real worker process mid-run ------------------------


@pytest.fixture
def stub_llm() -> Iterator[str]:
    llm_stub.RELEASE.clear()
    llm_stub._stall_state["done"] = False  # pyright: ignore[reportPrivateUsage]
    server = ThreadingHTTPServer(("127.0.0.1", 0), llm_stub.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/v1"
    finally:
        llm_stub.RELEASE.set()
        server.shutdown()
        server.server_close()


def _spawn_worker(settings: Settings, stub_url: str, tmp: Path) -> subprocess.Popen[bytes]:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(tmp),
        "PYTHONPATH": str(BACKEND_DIR / "src"),
        "SIMAI_ENV": "test",
        "SIMAI_DATABASE_URL": settings.database_url.get_secret_value(),
        "SIMAI_PUBLIC_URL": settings.public_url,
        "SIMAI_MASTER_KEY_FILE": str(settings.master_key_file),
        "SIMAI_OPENAI_COMPAT_BASE_URL": stub_url,
        "SIMAI_DEFAULT_CHAT_MODEL": f"openai_compat:{llm_stub.MODEL}",
        "SIMAI_EMBEDDING_MODEL": "",
        "ANTHROPIC_API_KEY": "",
        "SIMAI_JOB_LEASE_SECONDS": "2",
        "SIMAI_WORKER_POLL_SECONDS": "0.1",
        "SIMAI_SCHEDULER_TICK_SECONDS": "0.5",
    }
    return subprocess.Popen(
        [sys.executable, "-m", "simai", "worker"],
        cwd=tmp,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )


async def _wait_for(predicate_db: AsyncSession, run_id: uuid.UUID, what: str) -> None:
    for _ in range(600):
        predicate_db.expire_all()
        if what == "delta":
            found = await predicate_db.execute(
                select(RunEventRow.id).where(
                    RunEventRow.run_id == run_id, RunEventRow.type == "text.delta"
                )
            )
            if found.first() is not None:
                return
        else:
            status = (
                await predicate_db.execute(select(Run.status).where(Run.id == run_id))
            ).scalar_one()
            if status == what:
                return
        await asyncio.sleep(0.05)
    raise AssertionError(f"timed out waiting for {what}")


async def test_killed_worker_process_run_resumes_on_another_worker(
    settings: Settings, db: AsyncSession, stub_llm: str, tmp_path: Path
) -> None:
    async with running(
        settings,
        db,
        from_settings=True,
        embedded_worker=False,
        openai_compat_base_url=stub_llm,
        default_chat_model=f"openai_compat:{llm_stub.MODEL}",
        embedding_model="",
    ) as env:
        conv, run_text_id = await env.say("yavaş cevap ver lütfen")
        run_id = uuid.UUID(run_text_id)

        first = _spawn_worker(settings, stub_llm, tmp_path)
        try:
            await _wait_for(db, run_id, "delta")  # mid-stream, stalled in the model call
        finally:
            first.send_signal(signal.SIGKILL)
            first.communicate(timeout=10)
        db.expire_all()
        assert (await db.execute(select(Run.status).where(Run.id == run_id))).scalar_one() == (
            RunStatus.EXECUTING
        )

        second = _spawn_worker(settings, stub_llm, tmp_path)
        try:
            await _wait_for(db, run_id, RunStatus.COMPLETED)
        finally:
            second.send_signal(signal.SIGTERM)
            _, stderr = second.communicate(timeout=30)
        assert second.returncode == 0, stderr.decode()[-2000:]

        messages = await env.messages(conv)
        assert messages[-1]["content"] == llm_stub.REPLY
        actions = await env.audit_actions(run_text_id)
        assert actions.count("run.recovered") == 1 and actions[-1] == "run.completed"
        job = (await db.execute(select(Job).where(Job.kind == "run.execute"))).scalar_one()
        assert job.status == "done" and job.attempts == 2
