"""Concurrent jobs never wait on each other for a database connection (Phase 7.4).

The load test found that with ``SIMAI_WORKER_CONCURRENCY`` above the pool size, runs
held one connection each (their run lock) and waited for a second until the pool
timeout, then crashed. The pool now grows with the worker's concurrency.
"""

import asyncio

from sqlalchemy.ext.asyncio import AsyncSession

from simai.core.config import Settings
from simai.core.db import CONNECTIONS_PER_JOB, pool_size_for
from tests.fakes import ScriptedProvider, reply
from tests.integration.runtime_env import running

JOBS = 6


def test_pool_grows_with_concurrency(settings: Settings) -> None:
    tight = settings.model_copy(update={"db_pool_size": 2})
    assert pool_size_for(tight, jobs=0) == 2
    assert pool_size_for(tight, jobs=JOBS) == 2 + CONNECTIONS_PER_JOB * JOBS


async def test_concurrent_runs_with_a_tiny_base_pool(settings: Settings, db: AsyncSession) -> None:
    gate = asyncio.Event()
    provider = ScriptedProvider(*(reply("Tamam", gate=gate) for _ in range(JOBS)))
    async with running(
        settings,
        db,
        provider,
        worker_concurrency=JOBS,
        db_pool_size=1,
        db_max_overflow=0,
        db_pool_timeout_seconds=2.0,
    ) as env:
        # Without the fix this deadlocks until the pool timeout; never hang the suite.
        async with asyncio.timeout(30):
            runs = [(await env.say(f"Mesaj {i}"))[1] for i in range(JOBS)]
            # Every run is inside its model call, holding its run lock, at the same time.
            while len(provider.requests) < JOBS:  # noqa: ASYNC110 - polls a plain list
                await asyncio.sleep(0.05)
            await asyncio.sleep(0.3)
            gate.set()
            await env.settle()
            statuses = [(await env.run(r))["status"] for r in runs]
        assert statuses == ["completed"] * JOBS
