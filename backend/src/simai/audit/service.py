"""Write and verify audit records.

Writers serialize on a transaction-scoped advisory lock so the hash chain stays
linear. Details are redacted with the same rules as logs before they are stored.
"""

import json
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from simai.audit.models import AuditEntry
from simai.core.clock import utcnow
from simai.core.hashing import hash_json
from simai.core.logging import redact_value

GENESIS = "0" * 64
_LOCK_KEY = 0x51A1_A0D1  # arbitrary, constant advisory-lock key for the audit chain


def _entry_hash(entry: AuditEntry) -> str:
    return hash_json(
        {
            "prev": entry.prev_hash,
            "ts": entry.ts.isoformat(),
            "owner_id": str(entry.owner_id) if entry.owner_id else None,
            "actor": entry.actor,
            "action": entry.action,
            "target": entry.target,
            "run_id": str(entry.run_id) if entry.run_id else None,
            "trace_id": entry.trace_id,
            "details": entry.details,
        }
    )


async def record(
    db: AsyncSession,
    *,
    action: str,
    actor: str,
    owner_id: uuid.UUID | None = None,
    target: str | None = None,
    run_id: uuid.UUID | None = None,
    trace_id: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Append an audit record in the caller's transaction (the caller commits)."""
    await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _LOCK_KEY})
    prev = (
        await db.execute(select(AuditEntry.hash).order_by(AuditEntry.id.desc()).limit(1))
    ).scalar_one_or_none()
    # JSON round-trip so the hashed form equals what JSONB stores and returns.
    clean: dict[str, Any] = json.loads(
        json.dumps(redact_value("details", details or {}), default=str)
    )
    entry = AuditEntry(
        ts=utcnow(),
        owner_id=owner_id,
        actor=actor,
        action=action,
        target=target,
        run_id=run_id,
        trace_id=trace_id,
        details=clean,
        prev_hash=prev or GENESIS,
        hash="",
    )
    entry.hash = _entry_hash(entry)
    db.add(entry)
    await db.flush()


@dataclass(frozen=True, slots=True)
class ChainStatus:
    ok: bool
    checked: int
    first_bad_id: int | None = None


async def verify_chain(db: AsyncSession) -> ChainStatus:
    prev = GENESIS
    checked = 0
    rows = await db.stream_scalars(select(AuditEntry).order_by(AuditEntry.id))
    async for entry in rows:
        if entry.prev_hash != prev or _entry_hash(entry) != entry.hash:
            return ChainStatus(ok=False, checked=checked, first_bad_id=entry.id)
        prev = entry.hash
        checked += 1
    return ChainStatus(ok=True, checked=checked)


async def recent(
    db: AsyncSession, owner_id: uuid.UUID, *, limit: int = 100, run_id: uuid.UUID | None = None
) -> list[AuditEntry]:
    query = select(AuditEntry).where(AuditEntry.owner_id == owner_id)
    if run_id is not None:
        query = query.where(AuditEntry.run_id == run_id)
    rows = await db.execute(query.order_by(AuditEntry.id.desc()).limit(limit))
    return list(rows.scalars())
