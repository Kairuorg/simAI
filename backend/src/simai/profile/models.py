"""Assistant profile persistence model. Owned exclusively by the profile module."""

import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, String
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
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)
