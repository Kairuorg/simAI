"""Workflow run records. Owned exclusively by the workflows module."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from simai.core.clock import utcnow
from simai.core.db import Base
from simai.core.ids import uuid7


class WorkflowRun(Base):
    __tablename__ = "workflow_runs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    workflow: Mapped[str] = mapped_column(String(48))
    # One record per trigger (rule + event): a retried job never runs the workflow twice.
    dedupe_key: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(16))  # summarizing | delivered
    # The model run that wrote the summary (none when there was nothing to summarise).
    run_id: Mapped[uuid.UUID | None]
    # Collected input (calendar events, goals): deleted with the record after 30 days.
    data: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # Delivered text and validation outcome.
    result: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    finished_at: Mapped[datetime | None]

    __table_args__ = (
        UniqueConstraint("owner_id", "dedupe_key", name="uq_workflow_runs_owner_id_dedupe_key"),
        Index("ix_workflow_runs_owner_id_created_at", "owner_id", "created_at"),
        Index("ix_workflow_runs_run_id", "run_id"),
    )
