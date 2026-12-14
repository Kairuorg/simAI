"""Run events for the SSE endpoint (ADR-0006), shared across processes (ADR-0014).

The worker that executes a run appends events to ``run_events`` and sends
``NOTIFY simai_run_events '<run_id>'``; the API process streams them to the browser.
Event ids are the table's identity values: increasing per run, so a client resumes
with ``Last-Event-ID``. Events written by the API (e.g. "queued") are inserted in the
same transaction that enqueues the run, so they always precede the worker's events.

Rows hold streamed text, so they are deleted shortly after the run stops (``purge``).
"""

import asyncio
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from simai.core.clock import utcnow
from simai.core.pg import Listener
from simai.harness.models import Run, RunEventRow
from simai.harness.state import ACTIVE_STATUSES

CHANNEL = "simai_run_events"
CLOSE = "_close"  # internal marker: the stream pauses (run ended or waits for approval)
KEEPALIVE_SECONDS = 15.0
POLL_SECONDS = 1.0
BATCH = 200


@dataclass(frozen=True, slots=True)
class RunEvent:
    seq: int
    type: str
    data: dict[str, Any]


class RunEventBus:
    def __init__(
        self, sessionmaker: async_sessionmaker[AsyncSession], listener: Listener | None = None
    ) -> None:
        self._sessionmaker = sessionmaker
        self.listener = listener

    async def publish(
        self,
        run_id: uuid.UUID,
        type_: str,
        data: dict[str, Any],
        *,
        db: AsyncSession | None = None,
    ) -> None:
        """Append an event. With ``db`` it commits with the caller's transaction."""
        if db is not None:
            await self._insert(db, run_id, type_, data)
            return
        async with self._sessionmaker() as own:
            await self._insert(own, run_id, type_, data)
            await own.commit()

    async def close(self, run_id: uuid.UUID, *, db: AsyncSession | None = None) -> None:
        await self.publish(run_id, CLOSE, {}, db=db)

    @staticmethod
    async def _insert(
        db: AsyncSession, run_id: uuid.UUID, type_: str, data: dict[str, Any]
    ) -> None:
        db.add(RunEventRow(run_id=run_id, type=type_, data=data))
        await db.flush()
        await db.execute(select(func.pg_notify(CHANNEL, str(run_id))))

    async def has(self, run_id: uuid.UUID) -> bool:
        async with self._sessionmaker() as db:
            return bool(
                (await db.execute(select(exists().where(RunEventRow.run_id == run_id)))).scalar()
            )

    async def _after(self, run_id: uuid.UUID, position: int) -> list[RunEventRow]:
        async with self._sessionmaker() as db:
            rows = await db.execute(
                select(RunEventRow)
                .where(RunEventRow.run_id == run_id, RunEventRow.id > position)
                .order_by(RunEventRow.id)
                .limit(BATCH)
            )
            return list(rows.scalars())

    async def subscribe(self, run_id: uuid.UUID, after: int = 0) -> AsyncIterator[RunEvent | None]:
        """Yield events with id > ``after``; ``None`` is a keep-alive tick.

        Ends when the latest event is the close marker.
        """
        position = max(after, 0)
        last_sent = time.monotonic()
        while True:
            rows = await self._after(run_id, position)
            for row in rows:
                position = row.id
                if row.type != CLOSE:
                    last_sent = time.monotonic()
                    yield RunEvent(row.id, row.type, row.data)
            if rows and rows[-1].type == CLOSE and len(rows) < BATCH:
                if not await self._after(run_id, position):
                    return
                continue
            if rows:
                continue
            if time.monotonic() - last_sent >= KEEPALIVE_SECONDS:
                last_sent = time.monotonic()
                yield None
            idle = min(POLL_SECONDS, max(KEEPALIVE_SECONDS - (time.monotonic() - last_sent), 0.01))
            if self.listener is not None:
                await self.listener.wait(str(run_id), idle)
            else:
                await asyncio.sleep(min(idle, POLL_SECONDS / 4))

    async def purge(self, db: AsyncSession, *, grace: timedelta = timedelta(minutes=10)) -> int:
        """Delete events of runs that stopped more than ``grace`` ago (and anything a day old)."""
        now = utcnow()
        stopped = select(Run.id).where(
            Run.status.not_in(list(ACTIVE_STATUSES)), Run.ended_at < now - grace
        )
        result = await db.execute(
            delete(RunEventRow)
            .where(
                or_(
                    RunEventRow.run_id.in_(stopped),
                    RunEventRow.created_at < now - timedelta(days=1),
                )
            )
            .returning(RunEventRow.id)
        )
        return len(result.all())
