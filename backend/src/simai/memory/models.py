"""Memory persistence models (MEMORY_DESIGN.md). Owned exclusively by the memory module."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Computed, Float, ForeignKey, Index, String, Text
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.dialects.postgresql.base import ischema_names  # pyright: ignore[reportUnknownVariableType]
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import UserDefinedType

from simai.core.clock import utcnow
from simai.core.db import Base
from simai.core.ids import uuid7


class Vector(UserDefinedType[list[float]]):
    """pgvector ``vector`` without a fixed dimension (each row records its model).

    Values travel as pgvector's text form, so no extra driver codec or numpy is needed.
    """

    cache_ok = True

    def get_col_spec(self, **_: Any) -> str:
        return "vector"

    def bind_processor(self, dialect: Dialect) -> Any:
        def process(value: list[float] | None) -> str | None:
            return None if value is None else to_pgvector(value)

        return process

    def result_processor(self, dialect: Dialect, coltype: object) -> Any:
        def process(value: str | None) -> list[float] | None:
            return None if value is None else [float(x) for x in value.strip("[]").split(",") if x]

        return process


def to_pgvector(values: list[float]) -> str:
    return "[" + ",".join(repr(float(v)) for v in values) + "]"


# Let reflection (Alembic's drift check) recognise the column type.
ischema_names["vector"] = Vector

# Full-text vector: Turkish and English stems of the content, plus the folded text
# (lower case, Turkish letters mapped to ASCII) for prefix matching. Turkish stemming
# in Postgres is weak, so prefix matching on folded words carries much of the recall.
TSV_EXPRESSION = (
    "to_tsvector('turkish'::regconfig, content) || "
    "to_tsvector('english'::regconfig, content) || "
    "to_tsvector('simple'::regconfig, search_text)"
)


class MemoryItem(Base):
    __tablename__ = "memory_items"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    type: Mapped[str] = mapped_column(String(16))  # episodic|semantic|procedural|preference
    content: Mapped[str] = mapped_column(Text)
    # Folded copy of content used for search (see memory.text.fold).
    search_text: Mapped[str] = mapped_column(Text)
    origin: Mapped[str] = mapped_column(String(16))  # user_stated | inferred | imported
    status: Mapped[str] = mapped_column(String(16), index=True)  # pending|approved|superseded
    sensitivity: Mapped[str] = mapped_column(String(16))
    confidence: Mapped[float] = mapped_column(Float)
    # Where it came from: {"kind": "ui"|"chat", "run_id", "conversation_id", "tool_call"}.
    source: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # True if untrusted content was in the run that proposed it (never auto-approved).
    tainted: Mapped[bool] = mapped_column(default=False)
    version: Mapped[int] = mapped_column(default=1)
    superseded_by: Mapped[uuid.UUID | None]
    # Similar approved memories found at write time: [{"id", "kind", "score"}].
    conflicts: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    expires_at: Mapped[datetime | None]
    approved_at: Mapped[datetime | None]
    last_used_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)
    tsv: Mapped[Any] = mapped_column(TSVECTOR, Computed(TSV_EXPRESSION, persisted=True))

    __table_args__ = (
        Index("ix_memory_items_tsv", "tsv", postgresql_using="gin"),
        Index(
            "ix_memory_items_search_text_trgm",
            "search_text",
            postgresql_using="gin",
            postgresql_ops={"search_text": "gin_trgm_ops"},
        ),
    )


class MemoryVersion(Base):
    """Previous contents of a memory; written on every edit."""

    __tablename__ = "memory_versions"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)
    memory_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("memory_items.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int]
    type: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(Text)
    sensitivity: Mapped[str] = mapped_column(String(16))
    changed_by: Mapped[str] = mapped_column(String(16))  # user | system
    reason: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class MemoryEmbedding(Base):
    __tablename__ = "memory_embeddings"

    memory_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("memory_items.id", ondelete="CASCADE"), primary_key=True
    )
    model_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    dims: Mapped[int]
    embedding: Mapped[list[float]] = mapped_column(Vector())
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class MemorySuppression(Base):
    """A "don't remember this" rule: candidates containing the pattern are refused."""

    __tablename__ = "memory_suppressions"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    pattern: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class MemorySettings(Base):
    """Per-owner memory switches."""

    __tablename__ = "memory_settings"

    owner_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    enabled: Mapped[bool] = mapped_column(default=True)
    # Memory types the assistant may not propose or use, e.g. ["episodic"].
    disabled_types: Mapped[list[str]] = mapped_column(JSONB, default=list)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)
