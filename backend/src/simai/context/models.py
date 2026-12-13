"""Context snapshot persistence. Owned exclusively by the context module."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from simai.core.clock import utcnow
from simai.core.db import Base
from simai.core.ids import uuid7


class ContextSnapshot(Base):
    """Which sources went into a run's context. IDs and scores only, never content."""

    __tablename__ = "context_snapshots"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    run_id: Mapped[uuid.UUID] = mapped_column(index=True, unique=True)
    # [{"kind": "memory", "id": "...", "type": "...", "score": 0.03, "chars": 42}]
    items: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    data_class: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
