"""Append, read, follow and purge client events.

``publish`` runs in the caller's transaction: the event becomes visible exactly when
the change it describes commits, and ``pg_notify`` (delivered on commit) wakes the API
processes that stream to this owner.
"""

import asyncio
import time
import uuid
from collections.abc import AsyncIterator, Sequence
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from simai.core.clock import utcnow
from simai.core.pg import Listener
from simai.stream.models import ClientEvent
from simai.stream.schema_v1 import EventData, TaskProgress

CHANNEL = "simai_client_events"
RETENTION = timedelta(days=7)
MAX_PER_OWNER = 10_000
KEEPALIVE_SECONDS = 15.0
POLL_SECONDS = 5.0
BATCH = 200
MAX_TEXT = 200  # display fields are cut to this length


def short(text: str | None) -> str | None:
    """A display field: trimmed and cut, never a whole document."""
    if text is None:
        return None
    return text.strip()[:MAX_TEXT] or None


async def publish(db: AsyncSession, owner_id: uuid.UUID, event: EventData) -> None:
    """Append an event in the caller's transaction (ids and display fields only)."""
    db.add(
        ClientEvent(
            owner_id=owner_id,
            type=event.TYPE,
            data=event.model_dump(mode="json", exclude_none=True),
            occurred_at=utcnow(),
        )
    )
    await db.flush()
    await db.execute(select(func.pg_notify(CHANNEL, str(owner_id))))


async def latest_id(db: AsyncSession, owner_id: uuid.UUID) -> int:
    found = await db.execute(
        select(func.max(ClientEvent.id)).where(ClientEvent.owner_id == owner_id)
    )
    return int(found.scalar_one() or 0)


async def retained(db: AsyncSession, owner_id: uuid.UUID, event_id: int) -> bool:
    """Whether the event a client last saw is still stored.

    Purging removes the oldest events first, so if it is still here every later event
    is too; if it is gone the client may have missed events and must resync.
    """
    found = await db.execute(
        select(ClientEvent.id).where(ClientEvent.owner_id == owner_id, ClientEvent.id == event_id)
    )
    return found.first() is not None


async def after(
    db: AsyncSession, owner_id: uuid.UUID, position: int, limit: int = BATCH
) -> list[ClientEvent]:
    rows = await db.execute(
        select(ClientEvent)
        .where(ClientEvent.owner_id == owner_id, ClientEvent.id > position)
        .order_by(ClientEvent.id)
        .limit(limit)
    )
    return list(rows.scalars())


async def latest_progress(
    db: AsyncSession, owner_id: uuid.UUID, task_ids: Sequence[str]
) -> dict[str, str]:
    """The last reported activity per task (``task.progress`` events)."""
    if not task_ids:
        return {}
    task = ClientEvent.data["task_id"].astext
    rows = await db.execute(
        select(task, ClientEvent.data["activity"].astext)
        .where(
            ClientEvent.owner_id == owner_id,
            ClientEvent.type == TaskProgress.TYPE,
            task.in_(list(task_ids)),
        )
        .order_by(ClientEvent.id)
    )
    return {task_id: activity for task_id, activity in rows.all() if task_id and activity}


async def purge(db: AsyncSession, now: datetime | None = None) -> int:
    """Keep 7 days and at most 10,000 events per owner (the replay window)."""
    now = now or utcnow()
    old = await db.execute(
        delete(ClientEvent)
        .where(ClientEvent.occurred_at < now - RETENTION)
        .returning(ClientEvent.id)
    )
    removed = len(old.all())
    ranked = select(
        ClientEvent.id,
        func.row_number()
        .over(partition_by=ClientEvent.owner_id, order_by=ClientEvent.id.desc())
        .label("rank"),
    ).subquery()
    excess = select(ranked.c.id).where(ranked.c.rank > MAX_PER_OWNER)
    extra = await db.execute(
        delete(ClientEvent).where(ClientEvent.id.in_(excess)).returning(ClientEvent.id)
    )
    return removed + len(extra.all())


class ClientEventBus:
    """Follows one owner's events for the SSE endpoint (one per API process)."""

    def __init__(
        self, sessionmaker: async_sessionmaker[AsyncSession], listener: Listener | None = None
    ) -> None:
        self._sessionmaker = sessionmaker
        self.listener = listener

    async def subscribe(
        self, owner_id: uuid.UUID, position: int
    ) -> AsyncIterator[list[ClientEvent]]:
        """Yield batches of events with id > ``position``; an empty batch is a keep-alive tick."""
        last_sent = time.monotonic()
        while True:
            async with self._sessionmaker() as db:
                rows = await after(db, owner_id, position)
            if rows:
                position = rows[-1].id
                last_sent = time.monotonic()
                yield rows
                continue
            if time.monotonic() - last_sent >= KEEPALIVE_SECONDS:
                last_sent = time.monotonic()
                yield []
            idle = min(POLL_SECONDS, max(KEEPALIVE_SECONDS - (time.monotonic() - last_sent), 0.01))
            if self.listener is not None:
                await self.listener.wait(str(owner_id), idle)
            else:
                await asyncio.sleep(min(idle, 0.25))
