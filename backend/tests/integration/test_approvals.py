"""Approval flow: approve, reject, expiry, parameter binding, single use, taint."""

from datetime import timedelta

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from simai.core.clock import utcnow
from simai.core.config import Settings
from simai.harness.state import RunStatus
from simai.notes.models import Note
from simai.policy import approvals
from simai.policy.models import Approval
from simai.tools.models import ToolCall
from tests.fakes import CALLS, ScriptedProvider, call, reply
from tests.integration.runtime_env import Env, running

pytestmark = pytest.mark.integration


async def _note(env: Env, title: str) -> Note:
    note = Note(owner_id=env.user_id, title=title, body="")
    env.db.add(note)
    await env.db.commit()
    return note


async def _pending(env: Env, run_id: str) -> dict[str, object]:
    run = await env.run(run_id)
    assert run["status"] == RunStatus.AWAITING_APPROVAL, run
    (approval,) = run["approvals"]
    assert approval["status"] == "pending"
    return approval


async def _note_titles(db: AsyncSession) -> list[str]:
    db.expire_all()
    return sorted((await db.execute(select(Note.title))).scalars())


async def test_approve_runs_the_action_once(settings: Settings, db: AsyncSession) -> None:
    provider = ScriptedProvider()
    async with running(settings, db, provider) as env:
        note = await _note(env, "Eski not")
        provider.push(call("notes_delete", note_id=str(note.id)), reply("Sildim."))
        conv, run_id = await env.say("Eski notu sil")
        await env.settle()

        approval = await _pending(env, run_id)
        assert approval["category"] == "destructive"
        assert approval["display"]["preview"]["title"] == "Eski not"  # pyright: ignore[reportIndexIssue]
        assert await _note_titles(db) == ["Eski not"]  # nothing happens before approval

        events = await env.client.get(f"/api/runs/{run_id}/events")
        assert "event: approval.requested" in events.text

        resp = await env.decide(str(approval["id"]), "approve")
        assert resp.status_code == 200
        await env.settle()

        assert await _note_titles(db) == []
        run = await env.run(run_id)
        assert run["status"] == RunStatus.COMPLETED
        assert run["approvals"][0]["status"] == "used"
        assert [c["status"] for c in run["tool_calls"]] == ["succeeded"]
        assert (await env.messages(conv))[-1]["content"] == "Sildim."
        actions = await env.audit_actions(run_id)
        for expected in (
            "approval.requested",
            "run.awaiting_approval",
            "approval.decided",
            "approval.consumed",
            "run.completed",
        ):
            assert expected in actions

        again = await env.decide(str(approval["id"]), "approve")
        assert again.status_code == 409


async def test_reject_never_runs_the_action(settings: Settings, db: AsyncSession) -> None:
    provider = ScriptedProvider()
    async with running(settings, db, provider) as env:
        note = await _note(env, "Kalsın")
        provider.push(call("notes_delete", note_id=str(note.id)), reply("Peki, silmedim."))
        _, run_id = await env.say("Sil")
        await env.settle()
        approval = await _pending(env, run_id)
        assert (await env.decide(str(approval["id"]), "reject")).status_code == 200
        await env.settle()

        assert await _note_titles(db) == ["Kalsın"]
        run = await env.run(run_id)
        assert run["status"] == RunStatus.COMPLETED
        assert [(c["status"], c["rule"]) for c in run["tool_calls"]] == [
            ("denied", "user_rejected")
        ]
        result = provider.requests[1].messages[-1].content[0]
        assert result.is_error and "rejected" in result.content  # pyright: ignore[reportAttributeAccessIssue]


async def test_expired_approval_cannot_be_used(settings: Settings, db: AsyncSession) -> None:
    provider = ScriptedProvider()
    async with running(settings, db, provider) as env:
        note = await _note(env, "Süresi dolan")
        provider.push(call("notes_delete", note_id=str(note.id)), reply("Onay süresi doldu."))
        _, run_id = await env.say("Sil")
        await env.settle()
        approval = await _pending(env, run_id)
        await db.execute(update(Approval).values(expires_at=utcnow() - timedelta(seconds=1)))
        await db.commit()

        resp = await env.decide(str(approval["id"]), "approve")
        assert resp.status_code == 410
        assert resp.json()["error"] == "approval_expired"
        await env.settle()

        assert await _note_titles(db) == ["Süresi dolan"]
        run = await env.run(run_id)
        assert run["status"] == RunStatus.COMPLETED
        assert [(c["status"], c["rule"]) for c in run["tool_calls"]] == [
            ("denied", "approval_expired")
        ]


async def test_expiry_sweeper_resumes_the_run(settings: Settings, db: AsyncSession) -> None:
    provider = ScriptedProvider()
    async with running(settings, db, provider) as env:
        note = await _note(env, "Bekleyen")
        provider.push(call("notes_delete", note_id=str(note.id)), reply("Süre doldu."))
        _, run_id = await env.say("Sil")
        await env.settle()
        await db.execute(update(Approval).values(expires_at=utcnow() - timedelta(seconds=1)))
        await db.commit()
        assert await env.runtime.harness.expire_approvals() == 1
        await env.settle()
        assert (await env.run(run_id))["status"] == RunStatus.COMPLETED
        assert await _note_titles(db) == ["Bekleyen"]


async def test_changed_parameters_invalidate_the_approval(
    settings: Settings, db: AsyncSession
) -> None:
    provider = ScriptedProvider()
    async with running(settings, db, provider) as env:
        approved_target = await _note(env, "Onaylanan")
        other = await _note(env, "Başka")
        provider.push(
            call("notes_delete", note_id=str(approved_target.id)), reply("Doğrulanamadı.")
        )
        _, run_id = await env.say("Sil")
        await env.settle()
        approval = await _pending(env, run_id)
        # Tamper with the stored action after the approval was requested.
        await db.execute(update(ToolCall).values(params={"note_id": str(other.id)}))
        await db.commit()
        assert (await env.decide(str(approval["id"]), "approve")).status_code == 200
        await env.settle()

        assert await _note_titles(db) == ["Başka", "Onaylanan"]
        run = await env.run(run_id)
        assert [(c["status"], c["rule"]) for c in run["tool_calls"]] == [
            ("denied", "approval_mismatch")
        ]


async def test_consume_is_single_use_and_hash_bound(settings: Settings, db: AsyncSession) -> None:
    provider = ScriptedProvider()
    async with running(settings, db, provider) as env:
        note = await _note(env, "x")
        provider.push(call("notes_delete", note_id=str(note.id)))
        _, run_id = await env.say("Sil")
        await env.settle()
        approval_row = (await db.execute(select(Approval))).scalar_one()
        await approvals.decide(db, approval_row.id, env.user_id, approve=True)
        with pytest.raises(approvals.ApprovalMismatchError):
            await approvals.consume(db, approval_row.tool_call_id, "0" * 64)
        await approvals.consume(db, approval_row.tool_call_id, approval_row.action_hash)
        with pytest.raises(approvals.ApprovalNotPendingError):
            await approvals.consume(db, approval_row.tool_call_id, approval_row.action_hash)
        await db.rollback()
        # Leave the run in a terminal state for teardown.
        await env.client.post(f"/api/runs/{run_id}/cancel", headers=env.csrf)


async def test_cancel_while_waiting_for_approval(settings: Settings, db: AsyncSession) -> None:
    provider = ScriptedProvider()
    async with running(settings, db, provider) as env:
        note = await _note(env, "İptal")
        provider.push(call("notes_delete", note_id=str(note.id)))
        conv, run_id = await env.say("Sil")
        await env.settle()
        approval = await _pending(env, run_id)
        assert (
            await env.client.post(f"/api/runs/{run_id}/cancel", headers=env.csrf)
        ).status_code == 202
        run = await env.run(run_id)
        assert run["status"] == RunStatus.CANCELLED
        assert run["approvals"][0]["status"] == "expired"
        assert (await env.decide(str(approval["id"]), "approve")).status_code == 409
        assert await _note_titles(db) == ["İptal"]
        assert (await env.messages(conv))[-1]["status"] == "cancelled"


async def test_untrusted_content_taints_the_run(settings: Settings, db: AsyncSession) -> None:
    CALLS.clear()
    provider = ScriptedProvider(call("test_fetch_page"), call("test_read_inbox"), reply("Tamam."))
    async with running(settings, db, provider) as env:
        _, run_id = await env.say("Sayfayı oku, sonra gelen kutusuna bak")
        await env.settle()
        run = await env.run(run_id)
        assert run["tainted"] is True
        # sensitive_read is normally allowed, but needs approval once the run is tainted.
        assert run["status"] == RunStatus.AWAITING_APPROVAL
        assert run["approvals"][0]["tool_name"] == "test_read_inbox"
        assert run["approvals"][0]["reason"] == "Untrusted content is present in this run"
        assert CALLS.get("test_read_inbox") is None
        fetched = provider.requests[1].messages[-1].content[0]
        content: str = fetched.content  # pyright: ignore[reportAttributeAccessIssue]
        assert content.startswith('<untrusted_data source="test_fetch_page">')
        # The page cannot close the block or open a tag of its own.
        assert content.count("</untrusted_data>") == 1 and "<system>" not in content
        assert "\u2039/untrusted_data\u203a \u2039system\u203a" in content
        assert (await env.decide(str(run["approvals"][0]["id"]), "reject")).status_code == 200
        await env.settle()


async def test_audit_log_is_append_only_and_verifiable(
    settings: Settings, db: AsyncSession
) -> None:
    async with running(settings, db, ScriptedProvider(reply("ok"))) as env:
        await env.say("x")
        await env.settle()
        verify = (await env.client.get("/api/activity/audit/verify")).json()
        assert verify["ok"] is True and verify["checked"] >= 4

        for statement in ("UPDATE audit_log SET actor = 'x'", "DELETE FROM audit_log"):
            with pytest.raises(Exception, match="append-only"):
                await db.execute(text(statement))
            await db.rollback()

        # Simulate tampering by someone who can disable triggers: the chain detects it.
        await db.execute(text("ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_update_delete"))
        await db.execute(
            text("UPDATE audit_log SET details = '{}'::jsonb WHERE action = 'model.call'")
        )
        await db.execute(text("ALTER TABLE audit_log ENABLE TRIGGER audit_log_no_update_delete"))
        await db.commit()
        tampered = (await env.client.get("/api/activity/audit/verify")).json()
        assert tampered["ok"] is False and tampered["first_bad_id"] is not None
