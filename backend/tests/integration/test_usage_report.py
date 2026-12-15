"""Cost report: grouping by local day, model and run kind; CSV export (Phase 7.4)."""

import csv
import io
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from simai.api.routes.activity import _csv_cell  # pyright: ignore[reportPrivateUsage]
from simai.core.clock import utcnow
from simai.core.config import Settings
from simai.llm.models import UsageRecord
from tests.fakes import ScriptedProvider, reply
from tests.integration.runtime_env import running

URL = "/api/activity/usage/report"


def _record(owner_id: uuid.UUID, at: datetime, model: str, cost: str, **kw: object) -> UsageRecord:
    return UsageRecord(
        owner_id=owner_id,
        model=model,
        status="ok",
        input_tokens=1000,
        output_tokens=100,
        cost_estimated=Decimal(cost),
        created_at=at,
        **kw,
    )


async def test_report_groups_and_exports(settings: Settings, db: AsyncSession) -> None:
    async with running(settings, db, ScriptedProvider(reply("Merhaba"))) as env:
        _, run_id = await env.say("Selam")
        await env.settle()
        await db.execute(
            update(UsageRecord)
            .where(UsageRecord.run_id.is_not(None))
            .values(cost_estimated=Decimal("0.010000"))
        )
        tz = ZoneInfo("Europe/Istanbul")
        today = utcnow().astimezone(tz).date()
        # 00:30 local today is still yesterday in UTC (21:30): the report must use the
        # owner's day, not UTC's.
        local_midnight = datetime.combine(today, datetime.min.time(), tz) + timedelta(minutes=30)
        db.add(_record(env.user_id, local_midnight.astimezone(UTC), "anthropic:x", "0.5"))
        # A run that no longer exists (deleted with its chat, or by retention).
        db.add(
            _record(
                env.user_id,
                utcnow() - timedelta(days=3),
                "anthropic:x",
                "0.25",
                run_id=uuid.uuid4(),
            )
        )
        db.add(_record(env.user_id, utcnow(), "openai_compat:embed", "0"))
        db.add(_record(env.user_id, utcnow() - timedelta(days=40), "anthropic:x", "9"))
        await db.commit()

        r = await env.client.get(URL)
        assert r.status_code == 200
        body = r.json()
        assert body["timezone"] == "Europe/Istanbul" and len(body["rows"]) == 30
        by_day = {row["key"]: row for row in body["rows"]}
        assert Decimal(by_day[today.isoformat()]["cost"]) == Decimal("0.51")
        assert Decimal(body["total"]["cost"]) == Decimal("0.76")  # the 40-day-old row is out
        assert Decimal(body["month"]["projected"]) >= Decimal(body["month"]["spent"])

        kinds = {
            row["key"]: row
            for row in (await env.client.get(URL, params={"group": "kind"})).json()["rows"]
        }
        assert set(kinds) == {"chat", "memory", "other"}
        assert Decimal(kinds["chat"]["cost"]) == Decimal("0.01")
        models = (await env.client.get(URL, params={"group": "model"})).json()["rows"]
        assert models[0]["key"] == "anthropic:x"  # most expensive first

        r = await env.client.get(URL, params={"group": "model", "format": "csv"})
        assert r.headers["content-type"].startswith("text/csv")
        assert "attachment" in r.headers["content-disposition"]
        table = list(csv.reader(io.StringIO(r.text)))
        assert table[0] == [
            "model",
            "calls",
            "errors",
            "input_tokens",
            "output_tokens",
            "cache_read_tokens",
            "cache_write_tokens",
            "cost_usd",
        ]
        assert body["total"]["cache_read_tokens"] == 0
        assert table[1][0] == "anthropic:x" and "openai_compat:embed" in {r[0] for r in table}

        # Ranges are validated; another owner's data never shows (own ledger only).
        bad = await env.client.get(URL, params={"from": "2026-01-10", "to": "2026-01-01"})
        assert bad.status_code == 422
        too_long = await env.client.get(URL, params={"from": "2024-01-01", "to": "2026-01-01"})
        assert too_long.status_code == 422
        assert run_id


def test_csv_cells_cannot_start_a_formula() -> None:
    assert _csv_cell("=HYPERLINK(1)") == "'=HYPERLINK(1)"
    assert _csv_cell("-1") == "'-1"
    assert _csv_cell("anthropic:claude") == "anthropic:claude"
