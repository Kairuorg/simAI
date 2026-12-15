"""Activity: audit log, chain verification and usage/cost summary."""

import calendar
import csv
import io
import uuid
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response

from simai.api.deps import DbDep, RuntimeDep, SessionDep
from simai.audit import service as audit
from simai.core.clock import utcnow
from simai.harness.engine import run_kinds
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


MAX_REPORT_DAYS = 400
# Ledger rows without a run are embedding calls (memory indexing and search).
NO_RUN = "memory"
# The run was deleted (retention, or the chat it belonged to).
UNKNOWN_RUN = "other"


def _local_bounds(start: date, end: date, tz: ZoneInfo) -> tuple[datetime, datetime]:
    """[start 00:00, end+1 00:00) in the owner's time zone, as UTC instants."""
    return (
        datetime.combine(start, time(), tz).astimezone(UTC),
        datetime.combine(end + timedelta(days=1), time(), tz).astimezone(UTC),
    )


def _total(items: list[usage.UsageBucket]) -> dict[str, Any]:
    return {
        "calls": sum(b.calls for b in items),
        "errors": sum(b.errors for b in items),
        "input_tokens": sum(b.input_tokens for b in items),
        "output_tokens": sum(b.output_tokens for b in items),
        # Prompt caching: input read from or written to the provider's cache (billed
        # at different rates; ``input_tokens`` excludes them).
        "cache_read_tokens": sum(b.cache_read_tokens for b in items),
        "cache_write_tokens": sum(b.cache_write_tokens for b in items),
        "cost": str(sum((b.cost_estimated for b in items), start=Decimal(0))),
    }


def _csv_cell(value: str) -> str:
    # Spreadsheet formula injection: never let a cell start with a formula character.
    return "'" + value if value[:1] in ("=", "+", "-", "@", "\t", "\r") else value


@router.get("/usage/report", response_model=None)
async def usage_report(
    current: SessionDep,
    db: DbDep,
    start: Annotated[date | None, Query(alias="from")] = None,
    end: Annotated[date | None, Query(alias="to")] = None,
    group: Literal["day", "model", "kind"] = "day",
    fmt: Literal["json", "csv"] = Query(default="json", alias="format"),
) -> dict[str, Any] | Response:
    """Cost report from the usage ledger: totals per local day, model or run kind.

    Costs are estimates from catalog prices. ``from``/``to`` are inclusive local dates
    (default: the last 30 days); at most 400 days, the ledger's retention.
    """
    tz_name = current.user.timezone
    tz = ZoneInfo(tz_name)
    today = utcnow().astimezone(tz).date()
    end = end or today
    start = start or end - timedelta(days=29)
    if start > end or (end - start).days >= MAX_REPORT_DAYS:
        raise HTTPException(
            422,
            {"error": "invalid_range", "message": f"at most {MAX_REPORT_DAYS} days, from <= to"},
        )
    lo, hi = _local_bounds(start, end, tz)
    items = await usage.buckets(db, current.user.id, lo, hi, tz_name)
    month_start = today.replace(day=1)
    m_lo, m_hi = _local_bounds(month_start, today, tz)
    month = await usage.buckets(db, current.user.id, m_lo, m_hi, tz_name)

    keyed: dict[str, list[usage.UsageBucket]] = {}
    if group == "day":
        for i in range((end - start).days + 1):
            keyed[(start + timedelta(days=i)).isoformat()] = []
        for b in items:
            keyed.setdefault(b.day.isoformat(), []).append(b)
    elif group == "model":
        for b in items:
            keyed.setdefault(b.model, []).append(b)
    else:
        kinds = await run_kinds(db, current.user.id, list({b.run_id for b in items if b.run_id}))
        for b in items:
            kind = NO_RUN if b.run_id is None else kinds.get(b.run_id, UNKNOWN_RUN)
            keyed.setdefault(kind, []).append(b)
    await db.commit()

    rows = [{"key": key, **_total(bs)} for key, bs in keyed.items()]
    if group != "day":
        rows.sort(key=lambda r: Decimal(r["cost"]), reverse=True)
    spent = sum((b.cost_estimated for b in month), start=Decimal(0))
    days_in_month = calendar.monthrange(today.year, today.month)[1]
    projected = spent / today.day * days_in_month

    if fmt == "csv":
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(
            [
                group,
                "calls",
                "errors",
                "input_tokens",
                "output_tokens",
                "cache_read_tokens",
                "cache_write_tokens",
                "cost_usd",
            ]
        )
        for r in rows:
            writer.writerow(
                [
                    _csv_cell(r["key"]),
                    r["calls"],
                    r["errors"],
                    r["input_tokens"],
                    r["output_tokens"],
                    r["cache_read_tokens"],
                    r["cache_write_tokens"],
                    r["cost"],
                ]
            )
        name = f"simai-usage-{start.isoformat()}-{end.isoformat()}-{group}.csv"
        return Response(
            out.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )
    return {
        "currency": "USD",
        "estimated": True,
        "timezone": tz_name,
        "from": start.isoformat(),
        "to": end.isoformat(),
        "group": group,
        "total": _total(items),
        "rows": rows,
        "month": {
            "spent": str(spent),
            "projected": str(projected.quantize(Decimal("0.000001"))),
            "days_elapsed": today.day,
            "days_in_month": days_in_month,
        },
    }
