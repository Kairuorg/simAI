"""Parameter-bound, single-use, expiring approvals.

Lifecycle: pending → approved | rejected | expired; approved → used (consumed once).
"""

import uuid
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from simai.core.clock import utcnow
from simai.core.hashing import canonical_json, sha256_hex
from simai.policy.models import Approval
from simai.stream import service as stream
from simai.stream.schema_v1 import ApprovalRequested, ApprovalResolved, Resolution


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    USED = "used"


class ApprovalError(Exception):
    code = "approval_error"


class ApprovalNotFoundError(ApprovalError):
    code = "approval_not_found"


class ApprovalNotPendingError(ApprovalError):
    code = "approval_not_pending"


class ApprovalExpiredError(ApprovalError):
    code = "approval_expired"


class ApprovalMismatchError(ApprovalError):
    code = "approval_mismatch"


def action_hash(tool_name: str, schema_hash: str, params: dict[str, Any]) -> str:
    return sha256_hex("\x1f".join([tool_name, schema_hash, canonical_json(params)]))


async def create(
    db: AsyncSession,
    *,
    owner_id: uuid.UUID,
    run_id: uuid.UUID,
    tool_call_id: uuid.UUID,
    tool_name: str,
    category: str,
    action: str,
    display: dict[str, Any],
    reason: str,
    ttl: timedelta,
    link: str = "/",
) -> Approval:
    now = utcnow()
    approval = Approval(
        owner_id=owner_id,
        run_id=run_id,
        tool_call_id=tool_call_id,
        tool_name=tool_name,
        category=category,
        action_hash=action,
        display=display,
        reason=reason[:256],
        status=ApprovalStatus.PENDING,
        created_at=now,
        expires_at=now + ttl,
    )
    db.add(approval)
    await db.flush()
    await stream.publish(
        db,
        owner_id,
        ApprovalRequested(
            approval_id=str(approval.id),
            task_id=str(run_id),
            tool_name=tool_name,
            category=category,
            link=link,
            expires_at=approval.expires_at,
        ),
    )
    return approval


async def _resolved(db: AsyncSession, approval: Approval, resolution: Resolution) -> None:
    await stream.publish(
        db,
        approval.owner_id,
        ApprovalResolved(
            approval_id=str(approval.id), task_id=str(approval.run_id), resolution=resolution
        ),
    )


async def get(db: AsyncSession, approval_id: uuid.UUID, owner_id: uuid.UUID) -> Approval:
    approval = (
        await db.execute(
            select(Approval).where(Approval.id == approval_id, Approval.owner_id == owner_id)
        )
    ).scalar_one_or_none()
    if approval is None:
        raise ApprovalNotFoundError("Approval not found")
    return approval


async def get_for_tool_call(db: AsyncSession, tool_call_id: uuid.UUID) -> Approval | None:
    return (
        await db.execute(select(Approval).where(Approval.tool_call_id == tool_call_id))
    ).scalar_one_or_none()


async def decide(
    db: AsyncSession, approval_id: uuid.UUID, owner_id: uuid.UUID, *, approve: bool
) -> Approval:
    """Record the owner's decision. Expired approvals cannot be approved."""
    approval = (
        await db.execute(
            select(Approval)
            .where(Approval.id == approval_id, Approval.owner_id == owner_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if approval is None:
        raise ApprovalNotFoundError("Approval not found")
    if approval.status != ApprovalStatus.PENDING:
        raise ApprovalNotPendingError(f"Approval is {approval.status}")
    now = utcnow()
    if approval.expires_at <= now:
        approval.status = ApprovalStatus.EXPIRED
        approval.decided_at = now
        await db.flush()
        await _resolved(db, approval, "expired")
        raise ApprovalExpiredError("Approval has expired")
    approval.status = ApprovalStatus.APPROVED if approve else ApprovalStatus.REJECTED
    approval.decided_at = now
    await db.flush()
    await _resolved(db, approval, "approved" if approve else "rejected")
    return approval


async def consume(db: AsyncSession, tool_call_id: uuid.UUID, expected_hash: str) -> Approval:
    """Use an approval exactly once, for exactly the approved action."""
    approval = (
        await db.execute(
            select(Approval).where(Approval.tool_call_id == tool_call_id).with_for_update()
        )
    ).scalar_one_or_none()
    if approval is None:
        raise ApprovalNotFoundError("No approval for this tool call")
    if approval.status != ApprovalStatus.APPROVED:
        raise ApprovalNotPendingError(f"Approval is {approval.status}")
    if approval.action_hash != expected_hash:
        raise ApprovalMismatchError("The action differs from what was approved")
    # Approval was valid when granted; consumption happens immediately after, but a
    # resumed run must still respect the expiry.
    if approval.expires_at <= utcnow():
        approval.status = ApprovalStatus.EXPIRED
        await db.flush()
        raise ApprovalExpiredError("Approval has expired")
    approval.status = ApprovalStatus.USED
    approval.used_at = utcnow()
    await db.flush()
    return approval


async def expire_due(db: AsyncSession, now: datetime | None = None) -> list[Approval]:
    now = now or utcnow()
    rows = await db.execute(
        update(Approval)
        .where(Approval.status == ApprovalStatus.PENDING, Approval.expires_at <= now)
        .values(status=ApprovalStatus.EXPIRED, decided_at=now)
        .returning(Approval)
    )
    expired = list(rows.scalars())
    for approval in expired:
        await _resolved(db, approval, "expired")
    return expired


async def expire_for_run(db: AsyncSession, run_id: uuid.UUID) -> None:
    now = utcnow()
    rows = await db.execute(
        update(Approval)
        .where(Approval.run_id == run_id, Approval.status == ApprovalStatus.PENDING)
        .values(status=ApprovalStatus.EXPIRED, decided_at=now)
        .returning(Approval)
    )
    for approval in rows.scalars().all():
        await _resolved(db, approval, "expired")


async def pending(db: AsyncSession, owner_id: uuid.UUID, now: datetime) -> list[Approval]:
    """Approvals the owner can still decide (pending and not yet expired)."""
    rows = await db.execute(
        select(Approval)
        .where(
            Approval.owner_id == owner_id,
            Approval.status == ApprovalStatus.PENDING,
            Approval.expires_at > now,
        )
        .order_by(Approval.created_at)
    )
    return list(rows.scalars())


async def redact_for_runs(db: AsyncSession, owner_id: uuid.UUID, run_ids: list[uuid.UUID]) -> None:
    """Remove the parameter preview of approvals that belong to finished runs."""
    if run_ids:
        await db.execute(
            update(Approval)
            .where(Approval.owner_id == owner_id, Approval.run_id.in_(run_ids))
            .values(display={})
        )


async def list_for_owner(
    db: AsyncSession,
    owner_id: uuid.UUID,
    *,
    status: str | None = None,
    run_id: uuid.UUID | None = None,
) -> list[Approval]:
    query = select(Approval).where(Approval.owner_id == owner_id)
    if status is not None:
        query = query.where(Approval.status == status)
    if run_id is not None:
        query = query.where(Approval.run_id == run_id)
    return list((await db.execute(query.order_by(Approval.created_at.desc()).limit(100))).scalars())


async def redact_runs(db: AsyncSession, run_ids: list[uuid.UUID]) -> None:
    """Retention: drop the parameter preview of these runs' approvals."""
    if run_ids:
        await db.execute(update(Approval).where(Approval.run_id.in_(run_ids)).values(display={}))


async def delete_for_runs(db: AsyncSession, run_ids: list[uuid.UUID]) -> None:
    if run_ids:
        await db.execute(delete(Approval).where(Approval.run_id.in_(run_ids)))
