"""Retention (PRIVACY.md) and the audit chain's narrow purge path (Phase 7.3)."""

from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

import simai.audit.service as audit_service
from simai.audit import service as audit
from simai.audit.models import AuditCheckpoint, AuditEntry
from simai.auth.models import SetupToken, UserSession
from simai.auth.service import SessionPolicy
from simai.core.clock import utcnow
from simai.core.config import Settings
from simai.core.db import Base
from simai.harness.models import Run
from simai.llm.models import UsageRecord
from simai.mfa.models import Challenge
from simai.notify.models import Notification
from simai.policy.models import Approval
from simai.runtime.retention import TABLE_RETENTION, run_retention
from simai.tools.models import ToolCall
from tests.fakes import ScriptedProvider, call, reply
from tests.integration.runtime_env import running

# The app's own worker also runs a retention pass soon after it starts, so it may delete
# rows before the explicit call below: tests check the resulting state, not the counts.
POLICY = SessionPolicy(idle_ttl=timedelta(hours=24), absolute_ttl=timedelta(days=30))
PRIVACY = Path(__file__).resolve().parents[3] / "PRIVACY.md"


async def _entries(db: AsyncSession, monkeypatch: pytest.MonkeyPatch, at: datetime, n: int) -> None:
    monkeypatch.setattr(audit_service, "utcnow", lambda: at)
    for i in range(n):
        await audit.record(db, action="test.entry", actor="system", details={"i": i})
    await db.commit()
    monkeypatch.setattr(audit_service, "utcnow", utcnow)


async def _rejected(db: AsyncSession, sql: str, **params: object) -> None:
    with pytest.raises(DBAPIError):
        async with db.begin_nested():
            await db.execute(text("SET LOCAL simai.audit_purge = 'on'"))
            await db.execute(text(sql), params)
    await db.rollback()


async def test_audit_purge_keeps_a_verifiable_chain(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = utcnow()
    await _entries(db, monkeypatch, now - timedelta(days=200), 3)
    await _entries(db, monkeypatch, now - timedelta(days=40), 1)
    await _entries(db, monkeypatch, now, 2)
    ids = list((await db.execute(select(AuditEntry.id).order_by(AuditEntry.id))).scalars())

    assert await audit.purge_before(db, now - timedelta(days=180)) == 3
    await db.commit()
    status = await audit.verify_chain(db)
    assert status.ok and status.checked == 3 and status.since_id == ids[2]
    assert await audit.purge_before(db, now - timedelta(days=180)) == 0

    # Still append-only for everything else, even with the purge flag set.
    await _rejected(db, "DELETE FROM audit_log WHERE id = :id", id=ids[4])
    await _rejected(db, "UPDATE audit_log SET action = 'x' WHERE id = :id", id=ids[3])
    # A forged checkpoint cannot unlock recent entries: younger than 30 days never go.
    db.add(AuditCheckpoint(through_id=ids[5], through_hash="0" * 64, purged=0))
    await db.commit()
    await _rejected(db, "DELETE FROM audit_log WHERE id = :id", id=ids[5])
    # ...and verification notices the forged checkpoint.
    assert not (await audit.verify_chain(db)).ok
    # Checkpoints themselves are append-only and only move forward.
    await _rejected(db, "DELETE FROM audit_checkpoints")
    await _rejected(db, "UPDATE audit_checkpoints SET through_hash = 'x'")
    with pytest.raises(DBAPIError):
        db.add(AuditCheckpoint(through_id=ids[0], through_hash="0" * 64, purged=0))
        await db.flush()
    await db.rollback()
    # Without the flag nothing old can be deleted either.
    with pytest.raises(DBAPIError):
        await db.execute(text("DELETE FROM audit_log WHERE id = :id"), {"id": ids[3]})
    await db.rollback()


async def test_runs_lose_content_after_30_days_and_go_after_13_months(
    settings: Settings, db: AsyncSession
) -> None:
    provider = ScriptedProvider(
        call("notes_create", title="Gizli", body="Özel içerik"),
        call("notes_delete", note_id="00000000-0000-0000-0000-000000000000"),
        reply("ok"),
    )
    async with running(settings, db, provider) as env:
        _, run_id = await env.say("Not al ve sil")
        await env.settle()
        approval = (await env.run(run_id))["approvals"][0]["id"]
        await env.decide(approval, "reject")
        await env.settle()
        assert (await env.run(run_id))["status"] == "completed"

        await db.execute(update(Run).values(ended_at=utcnow() - timedelta(days=31)))
        await db.commit()
        await run_retention(db, settings, POLICY)
        db.expire_all()
        run = (await db.execute(select(Run))).scalar_one()
        assert run.checkpoint["messages"] == [] and run.usage  # status and cost stay
        for c in (await db.execute(select(ToolCall))).scalars():
            assert c.params == {} and c.result is None and c.params_hash
        assert all(a.display == {} for a in (await db.execute(select(Approval))).scalars())
        assert "Özel içerik" not in str(run.checkpoint)

        await db.execute(update(Run).values(ended_at=utcnow() - timedelta(days=401)))
        await db.execute(update(UsageRecord).values(created_at=utcnow() - timedelta(days=401)))
        await db.commit()
        await run_retention(db, settings, POLICY)
        for model in (Run, ToolCall, Approval, UsageRecord):
            assert (await db.execute(select(model))).first() is None, model


async def test_sessions_setup_codes_and_challenges(settings: Settings, db: AsyncSession) -> None:
    async with running(settings, db, ScriptedProvider()) as env:
        assert (await env.client.post("/api/auth/logout", headers=env.csrf)).status_code == 204
        db.add(
            Challenge(
                id="c" * 64, purpose="login", data={}, expires_at=utcnow() - timedelta(days=2)
            )
        )
        db.add(Challenge(id="d" * 64, purpose="login", data={}, expires_at=utcnow()))
        await db.commit()
        await run_retention(db, settings, POLICY)
        ids = set((await db.execute(select(Challenge.id))).scalars())
        assert ids == {"d" * 64}  # the one that expired 2 days ago is gone
        # Setup codes go once used; the session ended today and stays for now.
        assert (await db.execute(select(SetupToken))).first() is None
        assert (await db.execute(select(UserSession))).first() is not None
        await db.execute(update(UserSession).values(revoked_at=utcnow() - timedelta(days=31)))
        await db.commit()
        await run_retention(db, settings, POLICY)
        assert (await db.execute(select(UserSession))).first() is None
        assert (await db.execute(select(SetupToken))).first() is None


async def test_a_broken_chain_notifies_the_owner(settings: Settings, db: AsyncSession) -> None:
    async with running(settings, db, ScriptedProvider()) as env:
        await audit.record(db, action="test.entry", actor="system", owner_id=env.user_id)
        await db.commit()
        # Someone with database access edits history behind the trigger's back.
        await db.execute(text("ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_update_delete"))
        await db.execute(
            text("UPDATE audit_log SET action = 'rewritten' WHERE action = 'test.entry'")
        )
        await db.execute(text("ALTER TABLE audit_log ENABLE TRIGGER audit_log_no_update_delete"))
        await db.commit()
        result = await run_retention(db, settings, POLICY)
        assert result.chain_ok is False
        alerts = (
            await db.execute(select(Notification).where(Notification.kind == "security"))
        ).scalars()
        (alert,) = list(alerts)
        assert alert.priority == "high" and "audit" in alert.title.lower()
        # Once a day, not on every pass.
        await run_retention(db, settings, POLICY)
        count = await db.execute(text("SELECT count(*) FROM notifications WHERE kind = 'security'"))
        assert count.scalar_one() == 1


def test_every_table_has_a_retention_rule_in_privacy_md() -> None:
    tables = set(Base.metadata.tables)
    assert tables == set(TABLE_RETENTION), (
        f"missing: {sorted(tables - set(TABLE_RETENTION))}, "
        f"stale: {sorted(set(TABLE_RETENTION) - tables)}"
    )
    privacy = PRIVACY.read_text()
    missing = sorted({label for label in TABLE_RETENTION.values() if f"| {label}" not in privacy})
    assert missing == []
