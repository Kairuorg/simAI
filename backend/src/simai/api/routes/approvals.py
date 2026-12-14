"""Approval decisions. Approving resumes the waiting run."""

import uuid
from typing import Any

from fastapi import APIRouter, Query

from simai.api.deps import DbDep, RuntimeDep, SessionDep, api_error
from simai.api.routes.chat import approval_out
from simai.audit import service as audit
from simai.harness.models import Run
from simai.harness.state import RunStatus
from simai.policy import approvals

router = APIRouter(prefix="/api/approvals", tags=["approvals"])


@router.get("")
async def list_approvals(
    current: SessionDep, db: DbDep, status: str | None = Query(default=None, max_length=16)
) -> list[dict[str, Any]]:
    rows = await approvals.list_for_owner(db, current.user.id, status=status)
    await db.commit()
    return [approval_out(a) for a in rows]


async def _decide(
    approval_id: uuid.UUID, approve: bool, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> dict[str, Any]:
    try:
        approval = await approvals.decide(db, approval_id, current.user.id, approve=approve)
    except approvals.ApprovalNotFoundError as exc:
        raise api_error(404, "not_found", "Approval not found") from exc
    except approvals.ApprovalNotPendingError as exc:
        raise api_error(409, exc.code, str(exc)) from exc
    except approvals.ApprovalExpiredError as exc:
        # Persist the expiry and let the run continue so the assistant can report it.
        expired = await approvals.get(db, approval_id, current.user.id)
        await audit.record(
            db,
            action="approval.expired",
            actor="system",
            owner_id=current.user.id,
            target=expired.tool_name,
            run_id=expired.run_id,
            details={"approval_id": str(approval_id)},
        )
        await _resume(db, runtime, expired.run_id, f"expired:{approval_id}")
        await db.commit()
        raise api_error(410, exc.code, str(exc)) from exc
    await audit.record(
        db,
        action="approval.decided",
        actor="user",
        owner_id=current.user.id,
        target=approval.tool_name,
        run_id=approval.run_id,
        details={"approval_id": str(approval.id), "decision": approval.status},
    )
    await _resume(db, runtime, approval.run_id, f"approval:{approval.id}")
    await db.commit()
    return approval_out(approval)


async def _resume(db: DbDep, runtime: RuntimeDep, run_id: uuid.UUID, reason: str) -> None:
    """Queue the waiting run so the worker applies the decision."""
    run = await db.get(Run, run_id)
    if run is not None and run.status == RunStatus.AWAITING_APPROVAL:
        await runtime.harness.enqueue(db, run, reason)


@router.post("/{approval_id}/approve")
async def approve(
    approval_id: uuid.UUID, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> dict[str, Any]:
    return await _decide(approval_id, True, current, db, runtime)


@router.post("/{approval_id}/reject")
async def reject(
    approval_id: uuid.UUID, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> dict[str, Any]:
    return await _decide(approval_id, False, current, db, runtime)
