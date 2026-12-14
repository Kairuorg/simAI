"""PostgreSQL coordination helpers: advisory locks and LISTEN/NOTIFY wake-ups.

Both use a dedicated connection outside the ORM session, so a lock or a listener
survives commits and is released when the process (or its connection) dies.
"""

import asyncio
import contextlib
import hashlib
import logging
from collections import defaultdict
from collections.abc import AsyncGenerator
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

logger = logging.getLogger(__name__)


def lock_key(name: str) -> int:
    """Stable signed 64-bit key for ``pg_advisory_lock``."""
    return int.from_bytes(hashlib.sha256(name.encode()).digest()[:8], "big", signed=True)


@contextlib.asynccontextmanager
async def advisory_lock(engine: AsyncEngine, name: str) -> AsyncGenerator[bool]:
    """Try a session-level advisory lock; yields whether it was acquired.

    The lock lives on its own connection and is released on exit, or by PostgreSQL
    when the connection is lost (e.g. the process was killed).
    """
    key = lock_key(name)
    async with engine.connect() as raw:
        conn = await raw.execution_options(isolation_level="AUTOCOMMIT")
        got = bool(
            (await conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": key})).scalar_one()
        )
        try:
            yield got
        finally:
            if got:
                try:
                    await conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": key})
                except Exception:
                    # Never return a connection that may still hold the lock to the pool.
                    await conn.invalidate()


class Listener:
    """One LISTEN connection per process; wakes local waiters by notification payload.

    Missed notifications (e.g. while reconnecting) only add latency: every waiter
    also wakes on a timeout and re-checks the database.
    """

    def __init__(self, engine: AsyncEngine, *channels: str) -> None:
        self._engine = engine
        self._channels = channels
        self._conn: AsyncConnection | None = None
        self._waiters: dict[str, set[asyncio.Event]] = defaultdict(set)

    async def start(self) -> None:
        try:
            conn = await self._engine.connect()
            raw = await conn.get_raw_connection()
            driver: Any = raw.driver_connection
            for channel in self._channels:
                await driver.add_listener(channel, self._notified)
            self._conn = conn
        except Exception:
            logger.warning("listen_unavailable", exc_info=True)
            self._conn = None

    async def ensure(self) -> None:
        """Reconnect if the LISTEN connection was lost."""
        if self._conn is None or self._conn.closed or self._conn.invalidated:
            await self.close()
            await self.start()
        else:
            raw = await self._conn.get_raw_connection()
            driver: Any = raw.driver_connection
            if driver.is_closed():
                await self.close()
                await self.start()

    async def close(self) -> None:
        if self._conn is not None:
            with contextlib.suppress(Exception):
                await self._conn.invalidate()
                await self._conn.close()
            self._conn = None

    def _notified(self, _conn: object, _pid: int, _channel: str, payload: str) -> None:
        for key in (payload, "*"):
            for event in self._waiters.get(key, ()):
                event.set()

    async def wait(self, key: str, seconds: float) -> None:
        """Return when a notification with ``key`` (or any, for ``"*"``) arrives, or on timeout."""
        event = asyncio.Event()
        self._waiters[key].add(event)
        try:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(event.wait(), seconds)
        finally:
            self._waiters[key].discard(event)
            if not self._waiters[key]:
                del self._waiters[key]
