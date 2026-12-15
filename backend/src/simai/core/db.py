"""SQLAlchemy base, naming conventions and async engine/session factories."""

from collections.abc import AsyncGenerator
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, MetaData
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

if TYPE_CHECKING:
    from simai.core.config import Settings

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    type_annotation_map = {datetime: DateTime(timezone=True)}  # noqa: RUF012


def create_engine(
    database_url: str, *, pool_size: int = 5, max_overflow: int = 10, pool_timeout: float = 30.0
) -> AsyncEngine:
    return create_async_engine(
        database_url,
        pool_pre_ping=True,
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_timeout=pool_timeout,
    )


# A running job can hold this many connections at once: its run lock (held for the
# whole job), its own session, and a short-lived one that publishes a run event.
CONNECTIONS_PER_JOB = 3


def pool_size_for(settings: "Settings", *, jobs: int) -> int:
    """Base pool plus room for ``jobs`` concurrent jobs, so jobs never wait on each
    other for a connection (with a fixed pool they could all hold one and wait for a
    second until the pool timeout; found by the Phase 7 load test)."""
    return settings.db_pool_size + CONNECTIONS_PER_JOB * jobs


def engine_for(settings: "Settings", *, jobs: int = 0) -> AsyncEngine:
    """The engine with the pool sizes from settings; ``jobs``: concurrent jobs this
    process runs (the worker's concurrency, or 0 for an API without a worker)."""
    return create_engine(
        settings.database_url.get_secret_value(),
        pool_size=pool_size_for(settings, jobs=jobs),
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout_seconds,
    )


def create_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


async def session_scope(
    maker: async_sessionmaker[AsyncSession],
) -> AsyncGenerator[AsyncSession]:
    """Yield a session; commit on success, roll back on error."""
    async with maker() as session:
        try:
            yield session
            await session.commit()
        except BaseException:
            await session.rollback()
            raise
