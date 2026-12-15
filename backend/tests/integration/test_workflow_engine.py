"""Workflow engine: sequential steps, conditions, approval steps (with selection, reject,
expiry) and idempotent transitions. Uses a test-only workflow definition."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from simai.core.config import Settings
from simai.jobs import queue as jobs
from simai.jobs.models import Job
from simai.notify.models import Notification
from simai.stream.models import ClientEvent
from simai.workflows.engine import (
    END,
    Act,
    Approval,
    ApprovalRequest,
    Collect,
    Collected,
    Condition,
    ModelCall,
    ModelStep,
    StepEnv,
    WorkflowDefinition,
)
from simai.workflows.models import WorkflowRun
from tests.fakes import ScriptedProvider, reply
from tests.integration.runtime_env import Env, running

COLLECTED: list[uuid.UUID] = []
CLOSED: list[str] = []


class Params(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: int = 3
    review: bool = True


async def _collect(env: StepEnv) -> Collected:
    COLLECTED.append(env.record_id)
    count = int(env.params["items"])
    items = [{"ref": f"Q{i}", "label": f"Teklif {i}"} for i in range(1, count + 1)]
    return Collected({"items": items}, audit=[("test.collected", {"items": count})])


def _review(env: StepEnv) -> ApprovalRequest | None:
    if not env.params["review"]:
        return None
    return ApprovalRequest(
        title="Taslak hazırlansın mı?",
        body=f"{len(env.data['items'])} öğe",
        items=env.data["items"],
        link=f"/workflows/{env.record_id}",
    )


def _selected(env: StepEnv) -> list[str]:
    review = env.step("review")
    if review.get("skipped"):
        return [i["ref"] for i in env.data["items"]]
    return list(review["selected"])


def _build(env: StepEnv) -> ModelCall:
    return ModelCall(
        system=lambda name: f"You are {name}.",
        text="Write drafts for: " + ", ".join(_selected(env)),
        tainted=True,
        max_tokens=512,
    )


def _accept(text: str, _env: StepEnv) -> tuple[dict[str, Any] | None, str]:
    try:
        return dict(json.loads(text)), "ok"
    except ValueError:
        return None, "invalid_json"


async def _finish(_db: AsyncSession, env: StepEnv, record: WorkflowRun) -> dict[str, Any]:
    record.result = {"selected": _selected(env), "reason": env.step("write")["reason"]}
    return {"finished": True}


async def _closed(_db: AsyncSession, _env: StepEnv, record: WorkflowRun) -> None:
    CLOSED.append(record.status)


DEFINITION = WorkflowDefinition(
    name="test_review",
    version=1,
    params=Params,
    on_closed=_closed,
    steps=(
        Collect("collect", _collect),
        Condition("has_items", lambda env: bool(env.data["items"])),
        Approval("review", _review),
        ModelStep("write", "test_workflow", _build, _accept),
        Act("finish", _finish),
    ),
)


async def _start(env: Env, db: AsyncSession, key: str = "1", **params: Any) -> WorkflowRun:
    COLLECTED.clear()
    CLOSED.clear()
    engine = env.runtime.workflows
    engine.definitions[DEFINITION.name] = DEFINITION
    env.runtime.harness.hooks["test_workflow"] = engine.on_run_finished
    await jobs.enqueue(
        db,
        "workflow.run",
        {
            "workflow": DEFINITION.name,
            "owner_id": str(env.user_id),
            "rule_id": key,
            "event_id": key,
            "params": params,
        },
        owner_id=env.user_id,
        dedupe_key=f"test:{key}",
    )
    await db.commit()
    await env.settle()
    return await _record(db)


async def _record(db: AsyncSession) -> WorkflowRun:
    db.expire_all()
    return (
        await db.execute(select(WorkflowRun).order_by(WorkflowRun.created_at.desc()).limit(1))
    ).scalar_one()


async def _decide(env: Env, record: WorkflowRun, approve: bool, selected: list[str]) -> Any:
    return await env.client.post(
        f"/api/workflow-runs/{record.id}/decision",
        json={"approve": approve, "selected": selected},
        headers=env.csrf,
    )


async def _stream(db: AsyncSession, record_id: uuid.UUID) -> list[tuple[str, Any]]:
    """Companion stream events about this workflow (task and review)."""
    db.expire_all()
    rows = await db.execute(select(ClientEvent).order_by(ClientEvent.id))
    ref = str(record_id)
    return [
        (e.type, e.data.get("resolution") or e.data.get("status"))
        for e in rows.scalars()
        if ref in (e.data.get("task_id"), e.data.get("workflow_run_id"))
    ]


async def _audit(env: Env) -> list[str]:
    entries = (await env.client.get("/api/activity/audit", params={"limit": 500})).json()
    return [e["action"] for e in reversed(entries)]


async def test_approval_with_selection_then_model_then_action(
    settings: Settings, db: AsyncSession
) -> None:
    provider = ScriptedProvider(reply('{"drafts": 2}'))
    async with running(settings, db, provider) as env:
        record = await _start(env, db)
        assert record.status == "awaiting_approval" and record.expires_at is not None
        assert provider.requests == []  # nothing goes to the model before the owner says so
        (note,) = (
            await db.execute(select(Notification).where(Notification.kind == "workflow.approval"))
        ).scalars()
        assert note.link == f"/workflows/{record.id}"

        view = (await env.client.get(f"/api/workflow-runs/{record.id}")).json()
        assert [i["ref"] for i in view["approval"]["items"]] == ["Q1", "Q2", "Q3"]
        waiting = (await env.client.get("/api/workflow-runs/waiting")).json()
        assert [w["id"] for w in waiting] == [str(record.id)]

        resp = await _decide(env, record, True, ["Q1", "Q3"])
        assert resp.status_code == 200, resp.text
        await env.settle()

        record = await _record(db)
        assert record.status == "completed"
        assert record.result == {"selected": ["Q1", "Q3"], "reason": "ok"}
        assert record.data["finished"] is True
        (request,) = provider.requests
        assert request.tools == []
        assert "Q1, Q3" in json.dumps(request.model_dump(mode="json"))
        assert [h["step"] for h in record.history] == [
            "collect",
            "has_items",
            "review",
            "review",
            "write",
            "write",
            "finish",
        ]
        run = await env.run(str(record.run_id))
        assert run["kind"] == "test_workflow" and run["tainted"] is True

        # Single use: a second decision is refused and changes nothing.
        resp = await _decide(env, record, False, [])
        assert resp.status_code == 409 and resp.json()["error"] == "not_awaiting_approval"

        actions = await _audit(env)
        chain = [
            "workflow.started",
            "test.collected",
            "workflow.approval_requested",
            "workflow.approval_decided",
            "run.created",
            "workflow.completed",
        ]
        positions = [actions.index(a) for a in chain]
        assert positions == sorted(positions), actions
        assert CLOSED == []
        assert await _stream(db, record.id) == [
            ("task.created", None),
            ("task.started", None),
            ("approval.requested", None),
            ("approval.resolved", "approved"),
            ("task.completed", "completed"),
        ]


async def test_reject_cancels_without_a_model_call(settings: Settings, db: AsyncSession) -> None:
    provider = ScriptedProvider()
    async with running(settings, db, provider) as env:
        record = await _start(env, db)
        resp = await _decide(env, record, False, [])
        assert resp.status_code == 200 and resp.json()["status"] == "cancelled"
        await env.settle()
        record = await _record(db)
        assert record.status == "cancelled" and record.finished_at is not None
        assert provider.requests == []
        assert CLOSED == ["cancelled"]
        assert (await _stream(db, record.id))[-2:] == [
            ("approval.resolved", "rejected"),
            ("task.failed", "cancelled"),
        ]


async def test_invalid_selections_are_refused(settings: Settings, db: AsyncSession) -> None:
    async with running(settings, db, ScriptedProvider()) as env:
        record = await _start(env, db)
        for selected in ([], ["Q9"], ["Q1", "E1"]):
            resp = await _decide(env, record, True, selected)
            assert resp.status_code == 409 and resp.json()["error"] == "invalid_selection"
        assert (await _record(db)).status == "awaiting_approval"
        missing = await env.client.post(
            f"/api/workflow-runs/{uuid.uuid4()}/decision",
            json={"approve": False},
            headers=env.csrf,
        )
        assert missing.status_code == 404
        no_csrf = await env.client.post(
            f"/api/workflow-runs/{record.id}/decision", json={"approve": False}
        )
        assert no_csrf.status_code == 403


async def test_unanswered_approval_expires(settings: Settings, db: AsyncSession) -> None:
    provider = ScriptedProvider()
    async with running(settings, db, provider) as env:
        record = await _start(env, db)
        past = datetime.now(UTC) - timedelta(minutes=1)
        await db.execute(update(WorkflowRun).values(expires_at=past))
        await db.commit()
        # A decision after the deadline is refused and closes the run.
        resp = await _decide(env, record, True, ["Q1"])
        assert resp.status_code == 409 and resp.json()["error"] == "expired"
        assert (await _record(db)).status == "expired"
        assert CLOSED == ["expired"]
        assert (await _stream(db, record.id))[-2:] == [
            ("approval.resolved", "expired"),
            ("task.failed", "expired"),
        ]

        # The maintenance pass closes the ones nobody looked at.
        second = await _start(env, db, key="2")
        await db.execute(
            update(WorkflowRun).where(WorkflowRun.id == second.id).values(expires_at=past)
        )
        await db.commit()
        assert await env.runtime.workflows.expire() == 1
        assert (await _record(db)).status == "expired"
        assert provider.requests == []
        assert "workflow.approval_expired" in await _audit(env)


async def test_condition_false_ends_and_review_can_be_skipped(
    settings: Settings, db: AsyncSession
) -> None:
    provider = ScriptedProvider(reply("not json"))
    async with running(settings, db, provider) as env:
        record = await _start(env, db, key="empty", items=0)
        assert record.status == "completed"
        assert [h["outcome"] for h in record.history] == ["collected", "false"]
        assert provider.requests == []

        record = await _start(env, db, key="auto", items=2, review=False)
        assert record.status == "completed"
        assert record.data["steps"]["review"] == {"skipped": True}
        assert record.result == {"selected": ["Q1", "Q2"], "reason": "invalid_json"}


async def test_retried_jobs_do_nothing(settings: Settings, db: AsyncSession) -> None:
    async with running(settings, db, ScriptedProvider()) as env:
        record = await _start(env, db)
        engine = env.runtime.workflows
        start = (await db.execute(select(Job).where(Job.kind == "workflow.run"))).scalar_one()
        step = (await db.execute(select(Job).where(Job.kind == "workflow.step"))).scalar_one()
        await engine.handle_start(start)
        await engine.handle_step(step)
        await env.settle()
        assert [record.id] == COLLECTED  # collected once
        assert len((await db.execute(select(WorkflowRun))).scalars().all()) == 1
        assert (await _record(db)).status == "awaiting_approval"


async def test_invalid_params_are_refused_by_the_api(settings: Settings, db: AsyncSession) -> None:
    async with running(settings, db, ScriptedProvider()) as env:
        resp = await env.client.post(
            "/api/automations",
            json={
                "name": "x",
                "cron": "0 9 * * 1-5",
                "action": {"kind": "workflow", "workflow": "daily_briefing", "params": {"a": 1}},
            },
            headers=env.csrf,
        )
        assert resp.status_code == 422


def test_definitions_are_checked() -> None:
    with pytest.raises(ValueError, match="duplicate"):
        WorkflowDefinition("x", 1, (Act("a", _finish), Act("a", _finish)), Params)
    with pytest.raises(ValueError, match="forward"):
        WorkflowDefinition(
            "x", 1, (Act("a", _finish), Condition("c", lambda _: True, otherwise="a")), Params
        )
    with pytest.raises(ValueError):
        WorkflowDefinition("x", 1, (Condition("c", lambda _: True, otherwise="zz"),), Params)
    assert END == "end"
