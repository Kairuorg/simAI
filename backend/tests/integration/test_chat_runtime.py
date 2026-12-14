"""Agent runtime end-to-end through the HTTP API, with scripted model providers."""

import asyncio
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from simai.core.classification import DataClass
from simai.core.config import Settings
from simai.harness.state import RunStatus
from simai.llm.errors import (
    ProviderAuthError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from simai.llm.models import UsageRecord
from simai.llm.types import Usage
from simai.notes.models import Note
from simai.tools.models import ToolCall
from tests.fakes import CALLS, ScriptedProvider, Step, call, fail, reply
from tests.integration.runtime_env import running

pytestmark = pytest.mark.integration

OPUS = "anthropic:claude-opus-5-5"
LOCAL = "openai_compat:qwen3.5:4b"


# ----- basic chat -------------------------------------------------------------------


async def test_chat_reply_is_streamed_stored_and_recorded(
    settings: Settings, db: AsyncSession
) -> None:
    provider = ScriptedProvider(reply("Merhaba! Nasıl yardımcı olabilirim?"))
    async with running(settings, db, provider) as env:
        conv, run_id = await env.say("Selam")
        await env.settle()

        messages = await env.messages(conv)
        assert [(m["role"], m["status"]) for m in messages] == [("user", "ok"), ("assistant", "ok")]
        assert messages[1]["content"] == "Merhaba! Nasıl yardımcı olabilirim?"

        run = await env.run(run_id)
        assert run["status"] == RunStatus.COMPLETED
        assert run["usage"]["model_calls"] == 1
        # 100 input * $4/M + 20 output * $20/M
        assert Decimal(run["usage"]["cost_usd"]) == Decimal("0.0008")

        request = provider.requests[0]
        assert request.model == "claude-opus-5-5"
        assert request.server_fallback is True
        assert "SimAI" in request.system and "Europe/Istanbul" in request.system
        assert {t.name for t in request.tools} >= {"time_now", "notes_create", "notes_delete"}

        actions = await env.audit_actions(run_id)
        assert actions[:3] == ["run.created", "run.started", "model.call"]
        assert actions[-1] == "run.completed"

        rows = (await db.execute(select(UsageRecord))).scalars().all()
        assert [(r.model, r.status, r.input_tokens) for r in rows] == [(OPUS, "ok", 100)]


async def test_sse_replays_the_run(settings: Settings, db: AsyncSession) -> None:
    async with running(settings, db, ScriptedProvider(reply("Bir iki üç"))) as env:
        _, run_id = await env.say("Say")
        await env.settle()
        resp = await env.client.get(f"/api/runs/{run_id}/events")
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")
        body = resp.text
        assert "event: text.delta" in body
        assert "event: message.created" in body
        assert '"status": "completed"' in body
        # Resume after the last seen id: only later events are replayed.
        last_ids = [int(line[4:]) for line in body.splitlines() if line.startswith("id: ")]
        tail = await env.client.get(
            f"/api/runs/{run_id}/events", headers={"Last-Event-ID": str(last_ids[-2])}
        )
        assert tail.text.count("\nid: ") + tail.text.startswith("id: ") <= 2
        assert "event: text.delta" not in tail.text


async def test_history_is_sent_on_the_next_turn(settings: Settings, db: AsyncSession) -> None:
    provider = ScriptedProvider(reply("Adın Ayşe."), reply("Tamam."))
    async with running(settings, db, provider) as env:
        conv, _ = await env.say("Benim adım Ayşe, adım ne?")
        await env.settle()
        await env.say("Teşekkürler", conv)
        await env.settle()
        second = provider.requests[1]
        assert [m.role for m in second.messages] == ["user", "assistant", "user"]


async def test_onboarding_profile_and_models(settings: Settings, db: AsyncSession) -> None:
    provider = ScriptedProvider(reply("Ben Nova."))
    async with running(settings, db, provider) as env:
        profile = (await env.client.get("/api/profile")).json()
        assert profile == {
            "assistant_name": "SimAI",
            "chat_model": None,
            "effective_model": OPUS,
            "onboarding_completed": False,
        }
        models = {m["id"]: m for m in (await env.client.get("/api/models")).json()["models"]}
        assert models[OPUS]["available"] is True
        assert models[LOCAL]["available"] is False
        assert models[LOCAL]["reason"] == "provider_not_configured"

        bad = await env.client.put(
            "/api/profile", json={"assistant_name": "Nova", "chat_model": LOCAL}, headers=env.csrf
        )
        assert bad.status_code == 422 and bad.json()["error"] == "model_unavailable"
        unknown = await env.client.put(
            "/api/profile",
            json={"assistant_name": "Nova", "chat_model": "anthropic:gpt-x"},
            headers=env.csrf,
        )
        assert unknown.status_code == 422
        control = await env.client.put(
            "/api/profile",
            json={"assistant_name": "No\u0007va", "chat_model": None},
            headers=env.csrf,
        )
        assert control.status_code == 422

        ok = await env.client.put(
            "/api/profile",
            json={"assistant_name": "  Nova  ", "chat_model": "anthropic:claude-sonnet-5-5"},
            headers=env.csrf,
        )
        assert ok.status_code == 200
        assert ok.json()["onboarding_completed"] is True
        await env.say("Adın ne?")
        await env.settle()
        assert provider.requests[0].model == "claude-sonnet-5-5"
        assert provider.requests[0].system.startswith("You are Nova,")


async def test_no_configured_provider_is_rejected_early(
    settings: Settings, db: AsyncSession
) -> None:
    async with running(settings, db) as env:
        conv = await env.new_conversation()
        resp = await env.client.post(
            f"/api/conversations/{conv}/messages", json={"content": "hi"}, headers=env.csrf
        )
        assert resp.status_code == 409
        assert resp.json()["error"] == "no_model_configured"


async def test_chat_endpoints_require_auth_and_csrf(settings: Settings, db: AsyncSession) -> None:
    async with running(settings, db, ScriptedProvider()) as env:
        conv = await env.new_conversation()
        no_csrf = await env.client.post(
            f"/api/conversations/{conv}/messages", json={"content": "hi"}
        )
        assert no_csrf.status_code == 403
        env.client.cookies.clear()
        assert (await env.client.get("/api/conversations")).status_code == 401
        assert (await env.client.get(f"/api/runs/{conv}/events")).status_code == 401


# ----- tools ------------------------------------------------------------------------


async def test_allowed_tool_runs_and_result_goes_back(settings: Settings, db: AsyncSession) -> None:
    provider = ScriptedProvider(call("time_now", timezone="UTC"), reply("Saat tamam."))
    async with running(settings, db, provider) as env:
        _, run_id = await env.say("Saat kaç?")
        await env.settle()
        run = await env.run(run_id)
        assert run["status"] == RunStatus.COMPLETED
        assert [(c["name"], c["status"], c["decision"]) for c in run["tool_calls"]] == [
            ("time_now", "succeeded", "allow")
        ]
        result = provider.requests[1].messages[-1].content[0]
        assert result.type == "tool_result" and not result.is_error
        assert '"timezone": "UTC"' in result.content


async def test_notes_create_and_list(settings: Settings, db: AsyncSession) -> None:
    provider = ScriptedProvider(
        call("notes_create", title="Alışveriş", body="Süt, ekmek"),
        call("notes_list", query="süt"),
        reply("Kaydettim."),
    )
    async with running(settings, db, provider) as env:
        await env.say("Not al")
        await env.settle()
        notes = (await db.execute(select(Note))).scalars().all()
        assert [(n.title, n.owner_id) for n in notes] == [("Alışveriş", env.user_id)]
        listed = provider.requests[2].messages[-1].content[0]
        assert "Alışveriş" in listed.content  # pyright: ignore[reportAttributeAccessIssue]


async def test_denied_tool_is_hidden_and_never_runs(settings: Settings, db: AsyncSession) -> None:
    CALLS.clear()
    provider = ScriptedProvider(call("test_pay_invoice"), reply("Bunu yapamam."))
    async with running(settings, db, provider) as env:
        _, run_id = await env.say("Faturayı öde")
        await env.settle()
        assert "test_pay_invoice" not in {t.name for t in provider.requests[0].tools}
        run = await env.run(run_id)
        assert [(c["status"], c["rule"]) for c in run["tool_calls"]] == [
            ("denied", "category:financial")
        ]
        assert CALLS.get("test_pay_invoice") is None
        result = provider.requests[1].messages[-1].content[0]
        assert result.is_error and "Denied by policy" in result.content  # pyright: ignore[reportAttributeAccessIssue]


async def test_unknown_tool_and_invalid_arguments(settings: Settings, db: AsyncSession) -> None:
    provider = ScriptedProvider(
        Step(
            calls=[
                ("no_such_tool", {}),
                ("notes_create", {"body": "x"}),
                ("notes_create", {"title": "a", "evil": 1}),
            ]
        ),
        reply("Hata."),
    )
    async with running(settings, db, provider) as env:
        _, run_id = await env.say("x")
        await env.settle()
        run = await env.run(run_id)
        assert [(c["status"], (c["error"] or {}).get("kind")) for c in run["tool_calls"]] == [
            ("denied", "unknown_tool"),
            ("failed", "invalid_arguments"),
            ("failed", "invalid_arguments"),
        ]
        results = provider.requests[1].messages[-1].content
        assert len(results) == 3 and all(r.is_error for r in results)  # pyright: ignore[reportAttributeAccessIssue]
        assert "title" in results[1].content  # pyright: ignore[reportAttributeAccessIssue]
        assert (await db.execute(select(Note))).first() is None


async def test_tool_crash_and_timeout(settings: Settings, db: AsyncSession) -> None:
    provider = ScriptedProvider(
        Step(calls=[("test_boom", {"text": "x"}), ("test_slow_send", {})]), reply("Olmadı.")
    )
    async with running(settings, db, provider) as env:
        _, run_id = await env.say("x")
        await env.settle()
        run = await env.run(run_id)
        assert [c["status"] for c in run["tool_calls"]] == ["failed", "uncertain"]
        results = provider.requests[1].messages[-1].content
        assert results[0].content == "The tool failed with an internal error."  # pyright: ignore[reportAttributeAccessIssue]
        audit = (await env.client.get("/api/activity/audit", params={"limit": 500})).text
        assert "SHOULDNOTLEAK" not in audit and "SHOULDNOTLEAK" not in str(results)


async def test_emergency_stop_denies_everything(settings: Settings, db: AsyncSession) -> None:
    provider = ScriptedProvider(call("time_now"), reply("Araçlar kapalı."))
    async with running(settings, db, provider, emergency_stop=True) as env:
        _, run_id = await env.say("Saat?")
        await env.settle()
        assert provider.requests[0].tools == []
        run = await env.run(run_id)
        assert [(c["status"], c["rule"]) for c in run["tool_calls"]] == [
            ("denied", "emergency_stop")
        ]


async def test_repeated_identical_call_is_stopped(settings: Settings, db: AsyncSession) -> None:
    provider = ScriptedProvider(*[call("time_now", timezone="UTC") for _ in range(3)])
    async with running(settings, db, provider) as env:
        _, run_id = await env.say("Döngü")
        await env.settle()
        run = await env.run(run_id)
        assert run["status"] == RunStatus.FAILED
        assert run["error"]["kind"] == "loop_detected"
        assert len(run["tool_calls"]) == 2


# ----- budgets ----------------------------------------------------------------------


async def test_iteration_budget_is_a_hard_stop(settings: Settings, db: AsyncSession) -> None:
    provider = ScriptedProvider(
        call("time_now", timezone="UTC"), call("time_now", timezone="Europe/Paris")
    )
    async with running(settings, db, provider, run_max_iterations=2) as env:
        conv, run_id = await env.say("x")
        await env.settle()
        run = await env.run(run_id)
        assert run["status"] == RunStatus.FAILED
        assert run["error"] == {"kind": "budget_exceeded", "message": "Step limit reached."}
        assert len(provider.requests) == 2
        messages = await env.messages(conv)
        assert messages[-1]["status"] == "failed"


async def test_daily_cost_limit_blocks_before_any_call(
    settings: Settings, db: AsyncSession
) -> None:
    provider = ScriptedProvider(reply("never"))
    async with running(settings, db, provider, daily_cost_limit_usd=Decimal("2.00")) as env:
        db.add(
            UsageRecord(
                owner_id=env.user_id, model=OPUS, status="ok", cost_estimated=Decimal("2.00")
            )
        )
        await db.commit()
        _, run_id = await env.say("x")
        await env.settle()
        run = await env.run(run_id)
        assert run["error"]["kind"] == "budget_exceeded"
        assert provider.requests == []


async def test_run_cost_cap_limits_output_tokens(settings: Settings, db: AsyncSession) -> None:
    provider = ScriptedProvider(reply("ok"))
    async with running(settings, db, provider, run_max_cost_usd=Decimal("0.05")) as env:
        await env.say("x")
        await env.settle()
        # $0.05 at $20/M output tokens is at most 2500 tokens, minus the input estimate.
        assert 1024 <= provider.requests[0].max_tokens < 2500


async def test_too_small_budget_skips_the_call(settings: Settings, db: AsyncSession) -> None:
    provider = ScriptedProvider(reply("never"))
    async with running(settings, db, provider, run_max_cost_usd=Decimal("0.01")) as env:
        _, run_id = await env.say("x")
        await env.settle()
        assert (await env.run(run_id))["error"]["kind"] == "budget_exceeded"
        assert provider.requests == []


async def test_budget_spent_by_a_call_stops_before_tools_run(
    settings: Settings, db: AsyncSession
) -> None:
    expensive = Step(
        calls=[("notes_create", {"title": "x"})], usage=Usage(input_tokens=200_000, output_tokens=0)
    )
    provider = ScriptedProvider(expensive)
    async with running(settings, db, provider) as env:  # $0.80 > $0.50 run cap
        _, run_id = await env.say("x")
        await env.settle()
        run = await env.run(run_id)
        assert run["error"]["kind"] == "budget_exceeded"
        assert run["tool_calls"] == []
        assert (await db.execute(select(Note))).first() is None


# ----- provider failures --------------------------------------------------------------


async def test_retryable_error_is_retried(settings: Settings, db: AsyncSession) -> None:
    provider = ScriptedProvider(
        fail(ProviderUnavailableError("down")), fail(ProviderTimeoutError("slow")), reply("ok")
    )
    async with running(settings, db, provider) as env:
        _, run_id = await env.say("x")
        await env.settle()
        assert (await env.run(run_id))["status"] == RunStatus.COMPLETED
        statuses = [
            r.status
            for r in (
                await db.execute(select(UsageRecord).order_by(UsageRecord.created_at))
            ).scalars()
        ]
        assert statuses == ["error", "error", "ok"]


async def test_fallback_model_after_non_retryable_error(
    settings: Settings, db: AsyncSession
) -> None:
    primary = ScriptedProvider(fail(ProviderAuthError("bad key")))
    local = ScriptedProvider(reply("Yerel modelden selam."), name="openai_compat")
    async with running(settings, db, primary, local, chat_fallback_models=LOCAL) as env:
        conv, run_id = await env.say("x")
        await env.settle()
        run = await env.run(run_id)
        assert run["status"] == RunStatus.COMPLETED
        assert run["usage"]["last_model"] == LOCAL
        assert len(primary.requests) == 1  # auth errors are not retried
        assert (await env.messages(conv))[-1]["content"] == "Yerel modelden selam."


async def test_all_attempts_fail(settings: Settings, db: AsyncSession) -> None:
    provider = ScriptedProvider(*[fail(ProviderUnavailableError("down")) for _ in range(3)])
    async with running(settings, db, provider) as env:
        conv, run_id = await env.say("x")
        await env.settle()
        run = await env.run(run_id)
        assert run["error"]["kind"] == "provider_unavailable"
        assert len(provider.requests) == 3  # 1 try + 2 retries
        assert (await env.messages(conv))[-1]["status"] == "failed"


async def test_mid_stream_failure_is_not_retried(settings: Settings, db: AsyncSession) -> None:
    provider = ScriptedProvider(
        fail(ProviderUnavailableError("cut"), text="Yarım cev"), reply("never")
    )
    local = ScriptedProvider(reply("never"), name="openai_compat")
    async with running(settings, db, provider, local, chat_fallback_models=LOCAL) as env:
        _, run_id = await env.say("x")
        await env.settle()
        assert (await env.run(run_id))["error"]["kind"] == "provider_unavailable"
        assert len(provider.requests) == 1 and local.requests == []


async def test_data_class_ceiling_blocks_the_provider(settings: Settings, db: AsyncSession) -> None:
    provider = ScriptedProvider(reply("never"))
    async with running(settings, db, provider, anthropic_max_data_class=DataClass.INTERNAL) as env:
        _, run_id = await env.say("kişisel bir şey")
        await env.settle()
        run = await env.run(run_id)
        assert run["error"]["kind"] == "no_model_available"
        assert "data_class" in run["error"]["message"]
        assert provider.requests == []


# ----- cancellation and recovery ----------------------------------------------------------


async def test_cancel_during_a_model_call(settings: Settings, db: AsyncSession) -> None:
    gate = asyncio.Event()
    provider = ScriptedProvider(
        Step(text="Uzun cevap", calls=[("notes_create", {"title": "x"})], gate=gate)
    )
    async with running(settings, db, provider) as env:
        conv, run_id = await env.say("x")
        for _ in range(100):
            if provider.requests:
                break
            await asyncio.sleep(0.01)
        resp = await env.client.post(f"/api/runs/{run_id}/cancel", headers=env.csrf)
        assert resp.status_code == 202
        gate.set()
        await env.settle()
        run = await env.run(run_id)
        assert run["status"] == RunStatus.CANCELLED
        assert run["tool_calls"] == []  # cancelled before the tool step
        assert (await env.messages(conv))[-1]["status"] == "cancelled"


async def test_one_active_run_per_conversation(settings: Settings, db: AsyncSession) -> None:
    gate = asyncio.Event()
    provider = ScriptedProvider(Step(text="...", gate=gate))
    async with running(settings, db, provider) as env:
        conv, _ = await env.say("ilk")
        busy = await env.client.post(
            f"/api/conversations/{conv}/messages", json={"content": "ikinci"}, headers=env.csrf
        )
        assert busy.status_code == 409 and busy.json()["error"] == "conversation_busy"
        gate.set()


async def test_interrupted_run_resumes_and_never_repeats_the_tool(
    settings: Settings, db: AsyncSession
) -> None:
    """The worker dies while a tool runs: the next attempt resumes from the checkpoint.

    The call caught mid-execution becomes ``uncertain`` and is not run again; the model
    is not asked again for the turn that requested it. (Real-process kill: test_jobs.py.)
    """
    provider = ScriptedProvider(call("test_hang"), reply("Sonucu doğrulayamadım."))
    async with running(settings, db, provider) as env:
        conv, run_id = await env.say("x")
        for _ in range(300):
            db.expire_all()
            if (await db.execute(select(ToolCall.status))).scalar_one_or_none() == "executing":
                break
            await asyncio.sleep(0.02)
        worker = env.app.state.background.worker
        for task in list(worker._inflight):  # pyright: ignore[reportPrivateUsage]
            task.cancel()  # the job is abandoned mid-tool, as in a crash
        await env.settle()
        run = await env.run(run_id)
        assert run["status"] == RunStatus.COMPLETED
        assert [c["status"] for c in run["tool_calls"]] == ["uncertain"]
        assert len(provider.requests) == 2
        assert "run.recovered" in await env.audit_actions(run_id)
        assert (await env.messages(conv))[-1]["content"] == "Sonucu doğrulayamadım."


async def test_other_owners_cannot_see_runs(settings: Settings, db: AsyncSession) -> None:
    async with running(settings, db, ScriptedProvider()) as env:
        assert (await env.client.get(f"/api/runs/{uuid.uuid4()}")).status_code == 404
        assert (await env.client.get(f"/api/conversations/{uuid.uuid4()}")).status_code == 404


async def test_usage_summary(settings: Settings, db: AsyncSession) -> None:
    async with running(settings, db, ScriptedProvider(reply("ok"))) as env:
        await env.say("x")
        await env.settle()
        usage = (await env.client.get("/api/activity/usage")).json()
        assert usage["today"]["total"] == "0.000800"
        assert usage["today"]["models"][0]["model"] == OPUS
        assert usage["limits"]["daily_usd"] == "2.00"
