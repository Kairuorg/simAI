"""Workflow runs (the owner's view, approval decisions) and quote follow-up drafts."""

import uuid
from typing import Any, Literal, cast

from fastapi import APIRouter
from pydantic import BaseModel, Field

from simai.api.deps import DbDep, RuntimeDep, SessionDep, api_error
from simai.workflows import followup
from simai.workflows.engine import Approval, WorkflowEngine, WorkflowError
from simai.workflows.models import WorkflowRun

router = APIRouter(prefix="/api", tags=["workflows"])


class DecisionIn(BaseModel):
    approve: bool
    selected: list[str] = Field(default_factory=list[str], max_length=50)


def workflow_out(engine: WorkflowEngine, record: WorkflowRun) -> dict[str, Any]:
    """What the owner sees. The collected data stays server-side except approval items."""
    approval: dict[str, Any] | None = None
    definition = engine.definitions.get(record.workflow)
    if definition is not None:
        for step in definition.steps:
            outcome = record.data.get("steps", {}).get(step.name)
            if isinstance(step, Approval) and outcome and not outcome.get("skipped"):
                approval = {
                    "step": step.name,
                    "items": outcome.get("items", []),
                    "approved": outcome.get("approved"),
                    "selected": outcome.get("selected", []),
                }
    data: dict[str, Any] = record.data or {}
    result: dict[str, Any] = record.result or {}
    found: Any = data.get("items")
    drafts: Any = result.get("drafts")
    return {
        "id": str(record.id),
        "workflow": record.workflow,
        "status": record.status,
        # Counts and the source status only (e.g. "ok", "not_connected", "reauth").
        "summary": {
            "source": data.get("mail") or data.get("calendar"),
            "found": len(cast(list[Any], found)) if isinstance(found, list) else None,
            "drafts": drafts if isinstance(drafts, int) else None,
        },
        "created_at": record.created_at.isoformat(),
        "finished_at": record.finished_at.isoformat() if record.finished_at else None,
        "expires_at": record.expires_at.isoformat() if record.expires_at else None,
        "approval": approval,
        "history": record.history,
    }


@router.get("/workflow-runs/waiting")
async def waiting_runs(current: SessionDep, db: DbDep, runtime: RuntimeDep) -> list[dict[str, Any]]:
    records = await runtime.workflows.waiting(db, current.user.id)
    return [workflow_out(runtime.workflows, r) for r in records]


@router.get("/workflow-runs/latest")
async def latest_run(
    workflow: str, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> dict[str, Any]:
    """The newest run of one workflow, whatever its status (for progress displays)."""
    record = await runtime.workflows.latest(db, current.user.id, workflow, status=None)
    return {"run": workflow_out(runtime.workflows, record) if record else None}


@router.get("/workflow-runs/{record_id}")
async def get_run(
    record_id: uuid.UUID, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> dict[str, Any]:
    record = await runtime.workflows.get(db, current.user.id, record_id)
    if record is None:
        raise api_error(404, "not_found", "Workflow run not found")
    return workflow_out(runtime.workflows, record)


@router.post("/workflow-runs/{record_id}/decision")
async def decide(
    record_id: uuid.UUID, body: DecisionIn, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> dict[str, Any]:
    try:
        record = await runtime.workflows.decide(
            db, current.user.id, record_id, approve=body.approve, selected=body.selected
        )
    except WorkflowError as exc:
        await db.commit()  # an expiry found here is still recorded
        if exc.code == "not_found":
            raise api_error(404, "not_found", "Workflow run not found") from exc
        raise api_error(409, exc.code, "The workflow is not waiting for this decision") from exc
    await db.commit()
    return workflow_out(runtime.workflows, record)


# ----- quote follow-ups ----------------------------------------------------------------


class FollowupPatch(BaseModel):
    status: Literal["done", "dismissed"] | None = None
    draft_subject: str | None = Field(default=None, min_length=1, max_length=200)
    draft_body: str | None = Field(default=None, min_length=1, max_length=4000)


@router.get("/followups")
async def list_followups(
    current: SessionDep, db: DbDep, include_closed: bool = False
) -> list[dict[str, Any]]:
    rows = await followup.list_followups(db, current.user.id, include_closed=include_closed)
    return [followup.followup_out(r) for r in rows]


@router.patch("/followups/{followup_id}")
async def update_followup(
    followup_id: uuid.UUID, body: FollowupPatch, current: SessionDep, db: DbDep
) -> dict[str, Any]:
    try:
        row = await followup.update_followup(
            db, current.user.id, followup_id, **body.model_dump(exclude_unset=True)
        )
    except LookupError as exc:
        raise api_error(404, "not_found", "Follow-up not found") from exc
    except followup.FollowupError as exc:
        raise api_error(409, "not_open", "This follow-up is already closed") from exc
    await db.commit()
    return followup.followup_out(row)
