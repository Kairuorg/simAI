"""Workflow runs: the owner's view of a run and decisions on its approval step."""

import uuid
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from simai.api.deps import DbDep, RuntimeDep, SessionDep, api_error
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
    return {
        "id": str(record.id),
        "workflow": record.workflow,
        "status": record.status,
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
