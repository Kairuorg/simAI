"""Activity: audit log, chain verification and usage/cost summary."""

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Query

from simai.api.deps import DbDep, RuntimeDep, SessionDep
from simai.audit import service as audit
from simai.core.clock import utcnow
from simai.llm import usage

router = APIRouter(prefix="/api/activity", tags=["activity"])


@router.get("/audit")
async def audit_log(
    current: SessionDep,
    db: DbDep,
    limit: int = Query(default=100, ge=1, le=500),
    run_id: uuid.UUID | None = None,
) -> list[dict[str, Any]]:
    rows = await audit.recent(db, current.user.id, limit=limit, run_id=run_id)
    await db.commit()
    return [
        {
            "id": e.id,
            "ts": e.ts.isoformat(),
            "actor": e.actor,
            "action": e.action,
            "target": e.target,
            "run_id": str(e.run_id) if e.run_id else None,
            "details": e.details,
        }
        for e in rows
    ]


@router.get("/audit/verify")
async def verify_audit(_: SessionDep, db: DbDep) -> dict[str, Any]:
    result = await audit.verify_chain(db)
    await db.commit()
    return {
        "ok": result.ok,
        "checked": result.checked,
        "first_bad_id": result.first_bad_id,
        "since_id": result.since_id,
    }


@router.get("/usage")
async def usage_summary(current: SessionDep, db: DbDep, runtime: RuntimeDep) -> dict[str, Any]:
    now = utcnow()
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month = datetime(now.year, now.month, 1, tzinfo=UTC)
    today = await usage.summary_since(db, current.user.id, day)
    this_month = await usage.summary_since(db, current.user.id, month)
    await db.commit()

    def rows(items: list[usage.ModelUsage]) -> list[dict[str, Any]]:
        return [
            {
                "model": u.model,
                "calls": u.calls,
                "errors": u.errors,
                "input_tokens": u.input_tokens,
                "output_tokens": u.output_tokens,
                "cost_estimated": str(u.cost_estimated),
            }
            for u in items
        ]

    return {
        "currency": "USD",
        "estimated": True,
        "today": {
            "total": str(sum((u.cost_estimated for u in today), start=0)),
            "models": rows(today),
        },
        "month": {
            "total": str(sum((u.cost_estimated for u in this_month), start=0)),
            "models": rows(this_month),
        },
        "limits": {
            "daily_usd": str(runtime.settings.daily_cost_limit_usd),
            "run_usd": str(runtime.settings.run_max_cost_usd),
            "run_iterations": runtime.settings.run_max_iterations,
        },
    }
