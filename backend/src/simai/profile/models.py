"""Assistant profile persistence model. Owned exclusively by the profile module."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from simai.core.clock import utcnow
from simai.core.db import Base


class AssistantProfile(Base):
    __tablename__ = "assistant_profiles"

    owner_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    assistant_name: Mapped[str] = mapped_column(String(40))
    # None means "use the server default" (SIMAI_DEFAULT_CHAT_MODEL).
    chat_model: Mapped[str | None] = mapped_column(String(128))
    onboarding_completed_at: Mapped[datetime | None]
    # How much the assistant may do on its own (ADR-0014). Narrows, never widens, policy.
    autonomy_level: Mapped[str] = mapped_column(String(16), server_default="informative")
    # Local "HH:MM" times; notifications in this window wait until it ends.
    quiet_hours_start: Mapped[str | None] = mapped_column(String(5))
    quiet_hours_end: Mapped[str | None] = mapped_column(String(5))
    # Failures before this moment no longer show the companion's "error" state.
    companion_errors_seen_at: Mapped[datetime | None]
    # Text style and companion look (profile/personality.py): fixed options only.
    personality: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    character: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)
