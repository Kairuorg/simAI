"""Approval decisions. Approving resumes the waiting run."""

import json
import uuid
from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from simai.api.deps import DbDep, RuntimeDep, SessionDep, api_error
from simai.api.routes.chat import approval_out
from simai.audit import service as audit
from simai.harness.models import Run
from simai.harness.state import RunStatus
from simai.mfa import service as mfa_service
from simai.policy import approvals

router = APIRouter(prefix="/api/approvals", tags=["approvals"])

# With "passkey for risky approvals" on, approving these also needs a passkey whose
# challenge is bound to the exact action (approval id and action hash).
RISKY = frozenset({"external_comm", "destructive", "financial", "privileged"})


class PasskeyProofIn(BaseModel):
    challenge_token: str = Field(min_length=1, max_length=128)
    credential: dict[str, Any]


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


async def _needs_passkey(
    db: DbDep, runtime: RuntimeDep, owner_id: uuid.UUID, category: str
) -> bool:
    if category not in RISKY:
        return False
    return (await runtime.mfa.status(db, owner_id)).passkey_for_risky_approvals


async def _pending(db: DbDep, approval_id: uuid.UUID, owner_id: uuid.UUID) -> Any:
    try:
        return await approvals.get(db, approval_id, owner_id)
    except approvals.ApprovalNotFoundError as exc:
        raise api_error(404, "not_found", "Approval not found") from exc


@router.post("/{approval_id}/passkey-options")
async def approval_passkey_options(
    approval_id: uuid.UUID, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> dict[str, Any]:
    approval = await _pending(db, approval_id, current.user.id)
    try:
        token, options = await runtime.mfa.authentication_options(
            db,
            "approval",
            owner_id=current.user.id,
            data={"approval_id": str(approval.id), "action_hash": approval.action_hash},
        )
    except mfa_service.PasskeyError as exc:
        raise api_error(409, "no_passkey", str(exc)) from exc
    await db.commit()
    return {"challenge_token": token, "options": json.loads(options)}


@router.post("/{approval_id}/approve")
async def approve(
    approval_id: uuid.UUID,
    current: SessionDep,
    db: DbDep,
    runtime: RuntimeDep,
    body: PasskeyProofIn | None = None,
) -> dict[str, Any]:
    approval = await _pending(db, approval_id, current.user.id)
    if await _needs_passkey(db, runtime, current.user.id, approval.category):
        if body is None:
            raise api_error(403, "passkey_required", "Confirm this approval with your passkey")
        try:
            proof = await runtime.mfa.verify_passkey(
                db, body.challenge_token, "approval", body.credential
            )
        except mfa_service.PasskeyError as exc:
            await db.commit()
            raise api_error(403, "passkey_failed", str(exc)) from exc
        if (
            proof.owner_id != current.user.id
            or proof.data.get("approval_id") != str(approval.id)
            or proof.data.get("action_hash") != approval.action_hash
        ):
            await db.commit()
            raise api_error(403, "passkey_failed", "The passkey was for another action")
    return await _decide(approval_id, True, current, db, runtime)


@router.post("/{approval_id}/reject")
async def reject(
    approval_id: uuid.UUID, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> dict[str, Any]:
    return await _decide(approval_id, False, current, db, runtime)
