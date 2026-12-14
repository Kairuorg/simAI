"""Proactive engine persistence: events, rules, rule firings and schedules (ADR-0014).

Owned exclusively by the proactive module.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from simai.core.clock import utcnow
from simai.core.db import Base
from simai.core.ids import uuid7


class Event(Base):
    """A normalised trigger (envelope v1, docs/architecture/event-schemas.md)."""

    __tablename__ = "events"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    type: Mapped[str] = mapped_column(String(96))
    schema_version: Mapped[int] = mapped_column(default=1)
    occurred_at: Mapped[datetime]
    source: Mapped[str] = mapped_column(String(64))
    # The same source occurrence is stored once per owner.
    dedupe_key: Mapped[str] = mapped_column(String(200))
    data_class: Mapped[str] = mapped_column(String(16))
    subject_ref: Mapped[str | None] = mapped_column(String(128))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    processed_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    __table_args__ = (
        UniqueConstraint("owner_id", "dedupe_key", name="uq_events_owner_id_dedupe_key"),
        Index("ix_events_owner_id_created_at", "owner_id", "created_at"),
    )


class Schedule(Base):
    """A cron schedule that emits ``simai.schedule.fired`` events."""

    __tablename__ = "schedules"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    cron: Mapped[str] = mapped_column(String(120))
    timezone: Mapped[str] = mapped_column(String(64))
    enabled: Mapped[bool] = mapped_column(default=True)
    next_run_at: Mapped[datetime | None] = mapped_column(index=True)
    last_fired_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class Rule(Base):
    """Deterministic event → action mapping. Evaluated in code, never by a model."""

    __tablename__ = "rules"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(120))
    enabled: Mapped[bool] = mapped_column(default=True)
    # Exact type, or a prefix ending in ".*".
    event_type: Mapped[str] = mapped_column(String(96))
    conditions: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    action: Mapped[dict[str, Any]] = mapped_column(JSONB)
    cooldown_seconds: Mapped[int] = mapped_column(default=0)
    max_per_day: Mapped[int] = mapped_column(default=10)
    schedule_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("schedules.id", ondelete="CASCADE"), index=True
    )
    goal_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    last_fired_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class RuleFiring(Base):
    """One decision of one rule for one event (also the rate-limit ledger)."""

    __tablename__ = "rule_firings"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    rule_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("rules.id", ondelete="CASCADE"))
    event_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"))
    decision: Mapped[str] = mapped_column(String(16))  # fired | skipped
    reason: Mapped[str] = mapped_column(String(48))
    run_id: Mapped[uuid.UUID | None]
    notification_id: Mapped[uuid.UUID | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    __table_args__ = (
        UniqueConstraint("rule_id", "event_id", name="uq_rule_firings_rule_id_event_id"),
        Index("ix_rule_firings_rule_id_created_at", "rule_id", "created_at"),
    )
