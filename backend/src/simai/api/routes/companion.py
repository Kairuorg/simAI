"""Account-wide event stream and companion snapshot (docs/companion/protocol.md)."""

import json
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from simai.api.deps import DbDep, RuntimeDep, SessionDep, SettingsDep, session_policy
from simai.auth import service as auth
from simai.companion import presence as companion
from simai.core.clock import utcnow
from simai.stream import service as stream
from simai.stream.schema_v1 import Envelope, Presence, Snapshot, StreamResync
from simai.stream.service import ClientEventBus

router = APIRouter(prefix="/api", tags=["companion"])


def _message(envelope: Envelope) -> str:
    """One SSE message. Stored events carry ``id`` (resume position); presence does not."""
    head = f"id: {envelope.id}\n" if envelope.id is not None else ""
    body = json.dumps(envelope.model_dump(mode="json"), ensure_ascii=False)
    return f"{head}data: {body}\n\n"


def _presence_message(current: Presence) -> str:
    return _message(
        Envelope(
            id=None,
            type=current.TYPE,
            occurred_at=current.computed_at,
            data=current.model_dump(mode="json"),
        )
    )


def _facts(current: Presence) -> dict[str, Any]:
    """Presence without its sequence and timestamp: what decides "changed"."""
    return current.model_dump(mode="json", exclude={"seq", "computed_at"})


@dataclass
class AccountStream:
    """One client's stream: resync notice, presence, then events and presence changes."""

    maker: async_sessionmaker[AsyncSession]
    bus: ClientEventBus
    owner_id: uuid.UUID
    session_id: str
    policy: auth.SessionPolicy
    emergency_stop: bool
    position: int
    latest: int
    resync: bool
    disconnected: Callable[[], Awaitable[bool]]

    @classmethod
    async def open(
        cls, db: AsyncSession, *, owner_id: uuid.UUID, last_event_id: str, **kwargs: Any
    ) -> "AccountStream":
        position = int(last_event_id) if last_event_id.isdigit() else 0
        latest = await stream.latest_id(db, owner_id)
        # The client's last event is gone (purged, or not this server's): it may have
        # missed events, so it must reload the snapshot.
        resync = position > 0 and (
            position > latest or not await stream.retained(db, owner_id, position)
        )
        await db.commit()
        return cls(owner_id=owner_id, position=position, latest=latest, resync=resync, **kwargs)

    async def _presence(self, seq: int) -> Presence:
        async with self.maker() as db:
            return await companion.presence(
                db, self.owner_id, utcnow(), seq=seq, emergency_stop=self.emergency_stop
            )

    async def _signed_in(self) -> bool:
        async with self.maker() as db:
            return await auth.session_active(db, self.session_id, self.policy)

    async def messages(self) -> AsyncGenerator[str]:
        yield "retry: 3000\n\n"
        start = self.position
        if self.resync:
            start = self.latest
            yield _message(
                Envelope(
                    id=None,
                    type=StreamResync.TYPE,
                    occurred_at=utcnow(),
                    data=StreamResync(last_event_id=self.latest).model_dump(mode="json"),
                )
            )
        seq = start
        sent = await self._presence(seq)
        yield _presence_message(sent)
        async for batch in self.bus.subscribe(self.owner_id, start):
            if await self.disconnected():
                return
            for row in batch:
                seq = row.id
                yield _message(
                    Envelope(id=row.id, type=row.type, occurred_at=row.occurred_at, data=row.data)
                )
            if not batch:
                if not await self._signed_in():
                    return  # signed out or expired: the client reconnects and gets 401
                # A named event (not a comment) so the browser's watchdog sees it.
                yield "event: ping\ndata: {}\n\n"
            fresh = await self._presence(seq)
            if _facts(fresh) != _facts(sent):
                sent = fresh
                yield _presence_message(sent)


def resume_from(header: str | None, after: int) -> str:
    """The resume position: the ``Last-Event-ID`` header wins, else ``after`` (0 = none)."""
    return header or (str(after) if after else "")


@router.get("/stream")
async def account_stream(
    request: Request,
    current: SessionDep,
    db: DbDep,
    runtime: RuntimeDep,
    settings: SettingsDep,
    v: int = Query(default=1, ge=1, le=1),
    after: int = Query(default=0, ge=0),
) -> StreamingResponse:
    """Server-sent events for every client of the owner (v1).

    ``Last-Event-ID`` (or ``after``, for a client that opens a new EventSource) resumes
    after a drop; if that event was purged the stream starts with ``stream.resync`` and
    the client reloads the snapshot. A ``ping`` event every 15 s lets clients detect a
    silent drop.
    """
    del v  # only v1 exists; the parameter pins the client's expectation
    session = await AccountStream.open(
        db,
        owner_id=current.user.id,
        last_event_id=resume_from(request.headers.get("last-event-id"), after),
        maker=request.app.state.sessionmaker,
        bus=runtime.client_bus,
        session_id=current.session.id,
        policy=session_policy(settings),
        emergency_stop=settings.emergency_stop,
        disconnected=request.is_disconnected,
    )
    return StreamingResponse(
        session.messages(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/companion/snapshot")
async def snapshot(current: SessionDep, db: DbDep, settings: SettingsDep) -> Snapshot:
    result = await companion.snapshot(
        db, current.user.id, utcnow(), emergency_stop=settings.emergency_stop
    )
    await db.commit()
    return result


@router.post("/companion/seen", status_code=204)
async def errors_seen(current: SessionDep, db: DbDep) -> None:
    """The owner opened the failures: stop showing "error" on every device."""
    await companion.mark_errors_seen(db, current.user.id, utcnow())
    await db.commit()
