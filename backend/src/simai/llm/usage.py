"""Usage ledger queries."""

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from simai.llm.models import UsageRecord


async def spent_since(db: AsyncSession, owner_id: uuid.UUID, since: datetime) -> Decimal:
    total = (
        await db.execute(
            select(func.coalesce(func.sum(UsageRecord.cost_estimated), 0)).where(
                UsageRecord.owner_id == owner_id, UsageRecord.created_at >= since
            )
        )
    ).scalar_one()
    return Decimal(total)


@dataclass(frozen=True, slots=True)
class ModelUsage:
    model: str
    calls: int
    errors: int
    input_tokens: int
    output_tokens: int
    cost_estimated: Decimal


async def summary_since(db: AsyncSession, owner_id: uuid.UUID, since: datetime) -> list[ModelUsage]:
    rows = await db.execute(
        select(
            UsageRecord.model,
            func.count(),
            func.count().filter(UsageRecord.status != "ok"),
            func.coalesce(func.sum(UsageRecord.input_tokens), 0),
            func.coalesce(func.sum(UsageRecord.output_tokens), 0),
            func.coalesce(func.sum(UsageRecord.cost_estimated), 0),
        )
        .where(UsageRecord.owner_id == owner_id, UsageRecord.created_at >= since)
        .group_by(UsageRecord.model)
        .order_by(UsageRecord.model)
    )
    return [
        ModelUsage(str(m), int(c), int(e), int(i), int(o), Decimal(cost))
        for m, c, e, i, o, cost in rows.all()
    ]


async def purge_before(db: AsyncSession, cutoff: datetime) -> int:
    """Delete ledger rows older than ``cutoff`` (retention; the caller commits)."""
    result = await db.execute(
        delete(UsageRecord).where(UsageRecord.created_at < cutoff).returning(UsageRecord.id)
    )
    return len(result.all())
