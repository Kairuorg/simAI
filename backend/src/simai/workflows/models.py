"""Workflow run records (engine state). Owned exclusively by the workflows module."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, Index, String, UniqueConstraint, text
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
    # Definition version the record was started with.
    version: Mapped[int] = mapped_column(default=1, server_default="1")
    # One record per trigger (rule + event): a retried job never runs the workflow twice.
    dedupe_key: Mapped[str] = mapped_column(String(200))
    # running | awaiting_model | awaiting_approval | completed | cancelled | expired | failed
    status: Mapped[str] = mapped_column(String(20))
    # Index of the current step in the workflow definition.
    step: Mapped[int] = mapped_column(default=0, server_default="0")
    # The latest model run started by a model step.
    run_id: Mapped[uuid.UUID | None]
    # Collected input and step outcomes: deleted with the record after 30 days.
    data: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # Delivered output (e.g. the briefing text).
    result: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    # Step transitions: [{step, outcome, at}], newest last, capped.
    history: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    # When a waiting approval step expires.
    expires_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    finished_at: Mapped[datetime | None]

    __table_args__ = (
        UniqueConstraint("owner_id", "dedupe_key", name="uq_workflow_runs_owner_id_dedupe_key"),
        Index("ix_workflow_runs_owner_id_created_at", "owner_id", "created_at"),
        Index("ix_workflow_runs_run_id", "run_id"),
        Index("ix_workflow_runs_status_expires_at", "status", "expires_at"),
    )


class QuoteFollowup(Base):
    """A sent quote that got no reply, and the follow-up draft SimAI wrote for it.

    One row per sent message (unique), so the same quote is never proposed twice. The
    draft lives only here: SimAI cannot send mail or create Gmail drafts.
    """

    __tablename__ = "quote_followups"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    message_id: Mapped[str] = mapped_column(String(64))
    thread_id: Mapped[str] = mapped_column(String(64))
    recipient: Mapped[str] = mapped_column(String(320))
    subject: Mapped[str] = mapped_column(String(300))
    sent_at: Mapped[datetime]
    # pending_review | drafted | done | dismissed | replied
    status: Mapped[str] = mapped_column(String(20))
    draft_subject: Mapped[str | None] = mapped_column(String(300))
    draft_body: Mapped[str | None] = mapped_column(String(4000))
    # model | template (why the draft looks the way it does)
    draft_source: Mapped[str | None] = mapped_column(String(16))
    workflow_run_id: Mapped[uuid.UUID | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)

    __table_args__ = (
        UniqueConstraint("owner_id", "message_id", name="uq_quote_followups_owner_id_message_id"),
        Index("ix_quote_followups_owner_id_status", "owner_id", "status"),
    )
