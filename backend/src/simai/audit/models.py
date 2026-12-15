"""Audit persistence model. Owned exclusively by the audit module.

Rows are append-only: a database trigger (migration 0002) rejects UPDATE and DELETE.
The only exception (migration 0014) is the retention job deleting entries older than
the retention period up to a recorded checkpoint, never younger than 30 days.
Each row's ``hash`` covers its content and the previous row's hash, so any edit or
removal in the middle of the chain is detectable with ``verify_chain``.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, Identity, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from simai.core.clock import utcnow
from simai.core.db import Base


class AuditEntry(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    ts: Mapped[datetime]
    # No FK: audit records must outlive the rows they describe.
    owner_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    actor: Mapped[str] = mapped_column(String(32))
    action: Mapped[str] = mapped_column(String(64), index=True)
    target: Mapped[str | None] = mapped_column(String(256))
    run_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    trace_id: Mapped[str | None] = mapped_column(String(64))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB)
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64))


class AuditCheckpoint(Base):
    """Where the kept chain starts after old entries were purged (append-only)."""

    __tablename__ = "audit_checkpoints"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    through_id: Mapped[int] = mapped_column(BigInteger)
    through_hash: Mapped[str] = mapped_column(String(64))
    purged: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
