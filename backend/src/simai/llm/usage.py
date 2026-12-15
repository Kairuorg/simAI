"""Usage ledger queries."""

import uuid
from dataclasses import dataclass
from datetime import date, datetime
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


@dataclass(frozen=True, slots=True)
class UsageBucket:
    day: date  # in the owner's time zone
    model: str
    run_id: uuid.UUID | None
    calls: int
    errors: int
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    cost_estimated: Decimal


async def buckets(
    db: AsyncSession, owner_id: uuid.UUID, start: datetime, end: datetime, tz: str
) -> list[UsageBucket]:
    """Ledger totals per local day, model and run in ``[start, end)`` (for the cost report)."""
    day = func.date(func.timezone(tz, UsageRecord.created_at))
    rows = await db.execute(
        select(
            day,
            UsageRecord.model,
            UsageRecord.run_id,
            func.count(),
            func.count().filter(UsageRecord.status != "ok"),
            func.coalesce(func.sum(UsageRecord.input_tokens), 0),
            func.coalesce(func.sum(UsageRecord.output_tokens), 0),
            func.coalesce(func.sum(UsageRecord.cache_read_tokens), 0),
            func.coalesce(func.sum(UsageRecord.cache_write_tokens), 0),
            func.coalesce(func.sum(UsageRecord.cost_estimated), 0),
        )
        .where(
            UsageRecord.owner_id == owner_id,
            UsageRecord.created_at >= start,
            UsageRecord.created_at < end,
        )
        .group_by(day, UsageRecord.model, UsageRecord.run_id)
    )
    return [
        UsageBucket(d, str(m), r, int(c), int(e), int(i), int(o), int(cr), int(cw), Decimal(cost))
        for d, m, r, c, e, i, o, cr, cw, cost in rows.all()
    ]
