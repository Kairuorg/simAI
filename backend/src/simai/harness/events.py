"""In-process run event channels backing the SSE endpoint (ADR-0006).

Events are numbered per run so a client can resume with ``Last-Event-ID``. Channels
live in memory and are dropped some minutes after a run stops; the database remains
the source of truth (Phase 4 moves this to LISTEN/NOTIFY across processes).
"""

import asyncio
import contextlib
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

KEEPALIVE_SECONDS = 15.0


@dataclass(frozen=True, slots=True)
class RunEvent:
    seq: int
    type: str
    data: dict[str, Any]


@dataclass
class _Channel:
    events: list[RunEvent] = field(default_factory=list[RunEvent])
    cond: asyncio.Condition = field(default_factory=asyncio.Condition)
    open: bool = True
    closed_at: float = 0.0


class RunEventBus:
    def __init__(self, *, retention_seconds: float = 600.0) -> None:
        self._channels: dict[uuid.UUID, _Channel] = {}
        self._retention = retention_seconds

    def _gc(self) -> None:
        cutoff = time.monotonic() - self._retention
        for run_id in [k for k, c in self._channels.items() if not c.open and c.closed_at < cutoff]:
            del self._channels[run_id]

    def has(self, run_id: uuid.UUID) -> bool:
        return run_id in self._channels

    async def publish(self, run_id: uuid.UUID, type_: str, data: dict[str, Any]) -> None:
        self._gc()
        channel = self._channels.setdefault(run_id, _Channel())
        async with channel.cond:
            channel.open = True
            channel.events.append(RunEvent(len(channel.events) + 1, type_, data))
            channel.cond.notify_all()

    async def close(self, run_id: uuid.UUID) -> None:
        channel = self._channels.get(run_id)
        if channel is None:
            return
        async with channel.cond:
            channel.open = False
            channel.closed_at = time.monotonic()
            channel.cond.notify_all()

    async def subscribe(self, run_id: uuid.UUID, after: int = 0) -> AsyncIterator[RunEvent | None]:
        """Yield events with seq > ``after``; ``None`` is a keep-alive tick. Ends when closed."""
        channel = self._channels.get(run_id)
        if channel is None:
            return
        position = max(after, 0)
        while True:
            async with channel.cond:
                if len(channel.events) <= position and channel.open:
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(channel.cond.wait(), KEEPALIVE_SECONDS)
                new = channel.events[position:]
                still_open = channel.open
            if not new:
                if not still_open:
                    return
                yield None
                continue
            for event in new:
                position = event.seq
                yield event
