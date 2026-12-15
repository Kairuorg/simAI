"""Read-only run queries for other modules (the companion presence)."""

import uuid
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from simai.harness.models import Run
from simai.harness.state import ACTIVE_STATUSES, RunStatus


async def active_runs(db: AsyncSession, owner_id: uuid.UUID, limit: int = 20) -> list[Run]:
    """Runs that are queued, executing or waiting for approval, newest first."""
    rows = await db.execute(
        select(Run)
        .where(Run.owner_id == owner_id, Run.status.in_(list(ACTIVE_STATUSES)))
        .order_by(Run.created_at.desc())
        .limit(limit)
    )
    return list(rows.scalars())


async def failed_since(db: AsyncSession, owner_id: uuid.UUID, since: datetime) -> int:
    """Runs that failed (not cancelled) after ``since``."""
    found = await db.execute(
        select(func.count()).where(
            Run.owner_id == owner_id, Run.status == RunStatus.FAILED, Run.ended_at > since
        )
    )
    return int(found.scalar_one())


async def last_completed_at(
    db: AsyncSession, owner_id: uuid.UUID, kinds: list[str]
) -> datetime | None:
    """When a run of one of ``kinds`` last completed successfully."""
    found = await db.execute(
        select(func.max(Run.ended_at)).where(
            Run.owner_id == owner_id, Run.status == RunStatus.COMPLETED, Run.kind.in_(kinds)
        )
    )
    return found.scalar_one()
