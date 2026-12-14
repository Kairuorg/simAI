"""Memory operations (MEMORY_DESIGN.md). Every rule here is deterministic code.

Write rules:
- The owner's own entries (UI) are stored as ``approved`` with origin ``user_stated``.
- Anything the assistant proposes is a ``pending`` candidate until the owner approves
  it; the model can never approve, edit or delete memory.
- Candidates from runs that saw untrusted content are flagged ``tainted``.
- Suppression rules ("don't remember X") and the per-type switches refuse candidates.
- Near-duplicates are refused; similar memories are flagged as possible conflicts.
"""

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import ARRAY, String, bindparam, delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from simai.audit import service as audit
from simai.core.classification import DataClass
from simai.core.clock import utcnow
from simai.llm.embeddings import EmbeddingService
from simai.llm.errors import ModelError
from simai.memory import retrieval
from simai.memory.models import (
    MemoryEmbedding,
    MemoryItem,
    MemorySettings,
    MemorySuppression,
    MemoryVersion,
    to_pgvector,
)
from simai.memory.text import MAX_PATTERN_CHARS, InvalidMemoryError, clean, fold, query_text

logger = logging.getLogger(__name__)

MAX_ITEMS_PER_OWNER = 10_000
DUPLICATE_TRGM = 0.9
DUPLICATE_COSINE = 0.97
CONFLICT_TRGM = 0.35
CONFLICT_COSINE = 0.8
BACKFILL_BATCH = 16


# Vector-only matches below this cosine similarity are dropped. Measured with bge-m3 on
# the golden set (ADR-0013): relevant pairs >= 0.505, 95% of unrelated pairs < 0.507.
MIN_VECTOR_SIMILARITY = 0.5


class MemoryType(StrEnum):
    EPISODIC = "episodic"
    SEMANTIC = "semantic"
    PROCEDURAL = "procedural"
    PREFERENCE = "preference"


class Origin(StrEnum):
    USER_STATED = "user_stated"
    INFERRED = "inferred"
    IMPORTED = "imported"


class Status(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    SUPERSEDED = "superseded"


class MemoryServiceError(Exception):
    code = "memory_error"


class MemoryNotFoundError(MemoryServiceError):
    code = "not_found"


class MemoryStateError(MemoryServiceError):
    code = "invalid_state"


class DuplicateMemoryError(MemoryServiceError):
    code = "duplicate"

    def __init__(self, existing_id: uuid.UUID) -> None:
        super().__init__(f"Already remembered as {existing_id}")
        self.existing_id = existing_id


class MemoryRefusedError(MemoryServiceError):
    """The owner's settings or suppression rules refuse this memory."""

    code = "refused"


class MemoryLimitError(MemoryServiceError):
    code = "limit_reached"


@dataclass(frozen=True, slots=True)
class Similar:
    id: uuid.UUID
    kind: str  # duplicate | possible_conflict
    score: float


@dataclass(frozen=True, slots=True)
class Found:
    item: MemoryItem
    hit: retrieval.Hit


def sensitivities_up_to(ceiling: DataClass) -> list[str]:
    return [d.value for d in DataClass if ceiling.allows(d)]


class Memory:
    """Memory store bound to an optional embedder. Stateless apart from configuration."""

    def __init__(
        self, embedder: EmbeddingService | None, *, tool_ceiling: DataClass = DataClass.PERSONAL
    ) -> None:
        self.embedder = embedder
        # Highest sensitivity the memory_search tool may return (the lowest ceiling of
        # the configured chat providers, so any model in a route may receive it).
        self.tool_ceiling = tool_ceiling

    # ----- settings and suppressions ---------------------------------------------------

    async def settings(self, db: AsyncSession, owner_id: uuid.UUID) -> MemorySettings:
        row = await db.get(MemorySettings, owner_id)
        return row or MemorySettings(owner_id=owner_id, enabled=True, disabled_types=[])

    async def update_settings(
        self, db: AsyncSession, owner_id: uuid.UUID, *, enabled: bool, disabled_types: list[str]
    ) -> MemorySettings:
        types = sorted({MemoryType(t).value for t in disabled_types})
        row = await db.get(MemorySettings, owner_id)
        if row is None:
            row = MemorySettings(owner_id=owner_id)
            db.add(row)
        row.enabled = enabled
        row.disabled_types = types
        await audit.record(
            db,
            action="memory.settings_updated",
            actor="user",
            owner_id=owner_id,
            details={"enabled": enabled, "disabled_types": types},
        )
        await db.flush()
        return row

    async def suppressions(self, db: AsyncSession, owner_id: uuid.UUID) -> list[MemorySuppression]:
        rows = await db.execute(
            select(MemorySuppression)
            .where(MemorySuppression.owner_id == owner_id)
            .order_by(MemorySuppression.created_at)
        )
        return list(rows.scalars())

    async def add_suppression(
        self, db: AsyncSession, owner_id: uuid.UUID, pattern: str
    ) -> MemorySuppression:
        row = MemorySuppression(owner_id=owner_id, pattern=clean(pattern, limit=MAX_PATTERN_CHARS))
        db.add(row)
        await audit.record(
            db, action="memory.suppression_added", actor="user", owner_id=owner_id, details={}
        )
        await db.flush()
        return row

    async def delete_suppression(
        self, db: AsyncSession, owner_id: uuid.UUID, suppression_id: uuid.UUID
    ) -> None:
        deleted = (
            await db.execute(
                delete(MemorySuppression)
                .where(
                    MemorySuppression.id == suppression_id, MemorySuppression.owner_id == owner_id
                )
                .returning(MemorySuppression.id)
            )
        ).scalar_one_or_none()
        if deleted is None:
            raise MemoryNotFoundError(str(suppression_id))

    async def _suppressed(self, db: AsyncSession, owner_id: uuid.UUID, content: str) -> bool:
        folded = fold(content)
        return any(fold(s.pattern) in folded for s in await self.suppressions(db, owner_id))

    # ----- reading -------------------------------------------------------------------------

    async def get(self, db: AsyncSession, owner_id: uuid.UUID, memory_id: uuid.UUID) -> MemoryItem:
        item = (
            await db.execute(
                select(MemoryItem).where(
                    MemoryItem.id == memory_id, MemoryItem.owner_id == owner_id
                )
            )
        ).scalar_one_or_none()
        if item is None:
            raise MemoryNotFoundError(str(memory_id))
        return item

    async def list_items(
        self,
        db: AsyncSession,
        owner_id: uuid.UUID,
        *,
        status: Status | None = None,
        memory_type: MemoryType | None = None,
        limit: int = 200,
    ) -> list[MemoryItem]:
        query = select(MemoryItem).where(MemoryItem.owner_id == owner_id)
        if status is not None:
            query = query.where(MemoryItem.status == status)
        if memory_type is not None:
            query = query.where(MemoryItem.type == memory_type)
        rows = await db.execute(query.order_by(MemoryItem.updated_at.desc()).limit(limit))
        return list(rows.scalars())

    async def versions(
        self, db: AsyncSession, owner_id: uuid.UUID, memory_id: uuid.UUID
    ) -> list[MemoryVersion]:
        await self.get(db, owner_id, memory_id)
        rows = await db.execute(
            select(MemoryVersion)
            .where(MemoryVersion.memory_id == memory_id)
            .order_by(MemoryVersion.version.desc())
        )
        return list(rows.scalars())

    async def search(
        self,
        db: AsyncSession,
        owner_id: uuid.UUID,
        query: str,
        *,
        ceiling: DataClass = DataClass.RESTRICTED,
        types: list[str] | None = None,
        k: int = 10,
        min_similarity: float = MIN_VECTOR_SIMILARITY,
    ) -> list[Found]:
        """Hybrid search over approved memories. Falls back to full text without embeddings."""
        query = query.strip()
        if not query:
            return []
        vector: list[float] | None = None
        embedder = self.embedder
        if embedder is not None and embedder.allows(DataClass.PERSONAL):
            try:
                (vector,) = await embedder.embed(
                    db, owner_id, [query], data_class=DataClass.PERSONAL
                )
            except ModelError as exc:
                logger.warning("query_embedding_failed", extra={"kind": exc.kind})
        raw, folded = query_text(query)
        hits = await retrieval.search(
            db,
            owner_id=owner_id,
            query=raw,
            folded=folded,
            sensitivities=sensitivities_up_to(ceiling),
            types=list(types or []),
            k=k,
            query_vector=vector,
            model_id=embedder.model_id if embedder else None,
            min_similarity=min_similarity,
        )
        if not hits:
            return []
        items = {
            i.id: i
            for i in (
                await db.execute(select(MemoryItem).where(MemoryItem.id.in_([h.id for h in hits])))
            ).scalars()
        }
        return [Found(items[h.id], h) for h in hits if h.id in items]

    async def mark_used(self, db: AsyncSession, ids: list[uuid.UUID]) -> None:
        if ids:
            rows = await db.execute(select(MemoryItem).where(MemoryItem.id.in_(ids)))
            now = utcnow()
            for item in rows.scalars():
                item.last_used_at = now

    # ----- writing -------------------------------------------------------------------------

    async def create(
        self,
        db: AsyncSession,
        owner_id: uuid.UUID,
        *,
        content: str,
        memory_type: MemoryType,
        sensitivity: DataClass = DataClass.PERSONAL,
        expires_at: datetime | None = None,
    ) -> MemoryItem:
        """The owner adds a memory directly: approved, user_stated."""
        return await self._insert(
            db,
            owner_id,
            content=content,
            memory_type=memory_type,
            sensitivity=sensitivity,
            origin=Origin.USER_STATED,
            status=Status.APPROVED,
            confidence=1.0,
            source={"kind": "ui"},
            tainted=False,
            expires_at=expires_at,
            actor="user",
        )

    async def propose(
        self,
        db: AsyncSession,
        owner_id: uuid.UUID,
        *,
        content: str,
        memory_type: MemoryType,
        sensitivity: DataClass,
        source: dict[str, Any],
        tainted: bool,
    ) -> MemoryItem:
        """The assistant proposes a memory: always a pending candidate."""
        settings = await self.settings(db, owner_id)
        if not settings.enabled:
            raise MemoryRefusedError("Memory is turned off by the user")
        if memory_type.value in settings.disabled_types:
            raise MemoryRefusedError(f"The user turned off {memory_type.value} memories")
        if await self._suppressed(db, owner_id, content):
            raise MemoryRefusedError("The user asked not to remember this")
        return await self._insert(
            db,
            owner_id,
            content=content,
            memory_type=memory_type,
            sensitivity=sensitivity,
            origin=Origin.INFERRED,
            status=Status.PENDING,
            confidence=0.3 if tainted else 0.6,
            source=source,
            tainted=tainted,
            expires_at=None,
            actor="assistant",
        )

    async def _insert(
        self,
        db: AsyncSession,
        owner_id: uuid.UUID,
        *,
        content: str,
        memory_type: MemoryType,
        sensitivity: DataClass,
        origin: Origin,
        status: Status,
        confidence: float,
        source: dict[str, Any],
        tainted: bool,
        expires_at: datetime | None,
        actor: str,
    ) -> MemoryItem:
        content = clean(content)
        count = (
            await db.execute(
                select(func.count()).select_from(MemoryItem).where(MemoryItem.owner_id == owner_id)
            )
        ).scalar_one()
        if count >= MAX_ITEMS_PER_OWNER:
            raise MemoryLimitError(f"Memory limit reached ({MAX_ITEMS_PER_OWNER})")
        vector = await self._embed_one(db, owner_id, content, sensitivity)
        similar = await self.similar(db, owner_id, content, memory_type=memory_type, vector=vector)
        duplicate = next((s for s in similar if s.kind == "duplicate"), None)
        if duplicate is not None:
            raise DuplicateMemoryError(duplicate.id)
        item = MemoryItem(
            owner_id=owner_id,
            type=memory_type.value,
            content=content,
            search_text=fold(content),
            origin=origin.value,
            status=status.value,
            sensitivity=sensitivity.value,
            confidence=confidence,
            source=source,
            tainted=tainted,
            conflicts=[
                {"id": str(s.id), "kind": s.kind, "score": round(s.score, 3)} for s in similar
            ],
            expires_at=expires_at,
            approved_at=utcnow() if status == Status.APPROVED else None,
        )
        db.add(item)
        await db.flush()
        if vector is not None and self.embedder is not None:
            db.add(
                MemoryEmbedding(
                    memory_id=item.id,
                    model_id=self.embedder.model_id,
                    dims=len(vector),
                    embedding=vector,
                )
            )
        # Audit records ids and metadata only: the audit log is append-only, and memory
        # content must disappear completely when the owner deletes it.
        await audit.record(
            db,
            action="memory.created" if status == Status.APPROVED else "memory.proposed",
            actor=actor,
            owner_id=owner_id,
            target=str(item.id),
            run_id=_uuid_or_none(source.get("run_id")),
            details={
                "type": item.type,
                "origin": item.origin,
                "sensitivity": item.sensitivity,
                "tainted": tainted,
                "conflicts": len(similar),
            },
        )
        await db.flush()
        return item

    async def similar(
        self,
        db: AsyncSession,
        owner_id: uuid.UUID,
        content: str,
        *,
        memory_type: MemoryType,
        vector: list[float] | None = None,
        exclude: uuid.UUID | None = None,
    ) -> list[Similar]:
        """Approved or pending memories that duplicate or may contradict ``content``."""
        folded = fold(clean(content))
        use_vector = vector is not None and self.embedder is not None
        cosine = (
            "(SELECT 1 - (e.embedding <=> CAST(:qvec AS vector)) FROM memory_embeddings AS e"
            " WHERE e.memory_id = m.id AND e.model_id = :model)"
            if use_vector
            else "NULL::float8"
        )
        # Built from constants only; all values are bound parameters.
        sql = f"""
        SELECT id, type, search_text, trgm, cos FROM (
            SELECT m.id, m.type, m.search_text,
                   similarity(m.search_text, :folded) AS trgm, {cosine} AS cos
              FROM memory_items AS m
             WHERE m.owner_id = :owner
               AND m.status = ANY(:statuses)
               AND (CAST(:exclude AS uuid) IS NULL OR m.id <> CAST(:exclude AS uuid))
        ) AS s
        WHERE trgm >= :conflict_trgm OR coalesce(cos, 0) >= :conflict_cos
        ORDER BY greatest(trgm, coalesce(cos, 0)) DESC
        LIMIT 5"""  # noqa: S608
        params: dict[str, Any] = {
            "folded": folded,
            "owner": owner_id,
            "statuses": [Status.APPROVED.value, Status.PENDING.value],
            "exclude": exclude,
            "conflict_trgm": CONFLICT_TRGM,
            "conflict_cos": CONFLICT_COSINE,
        }
        if use_vector:
            params |= {
                "qvec": to_pgvector(vector or []),
                "model": self.embedder.model_id if self.embedder else "",
            }
        rows = await db.execute(
            text(sql).bindparams(bindparam("statuses", type_=ARRAY(String))), params
        )
        found: list[Similar] = []
        for row in rows:
            trgm, cos = float(row.trgm), float(row.cos) if row.cos is not None else 0.0
            if row.search_text == folded or trgm >= DUPLICATE_TRGM or cos >= DUPLICATE_COSINE:
                found.append(Similar(row.id, "duplicate", max(trgm, cos)))
            elif row.type == memory_type.value:
                found.append(Similar(row.id, "possible_conflict", max(trgm, cos)))
        return found

    async def approve(
        self,
        db: AsyncSession,
        owner_id: uuid.UUID,
        memory_id: uuid.UUID,
        *,
        supersede: list[uuid.UUID] | None = None,
    ) -> MemoryItem:
        item = await self.get(db, owner_id, memory_id)
        if item.status != Status.PENDING:
            raise MemoryStateError("Only pending candidates can be approved")
        item.status = Status.APPROVED.value
        item.approved_at = utcnow()
        replaced: list[str] = []
        for old_id in supersede or []:
            old = await self.get(db, owner_id, old_id)
            if old.id == item.id or old.status != Status.APPROVED:
                raise MemoryStateError("Only other approved memories can be superseded")
            old.status = Status.SUPERSEDED.value
            old.superseded_by = item.id
            replaced.append(str(old.id))
        await audit.record(
            db,
            action="memory.approved",
            actor="user",
            owner_id=owner_id,
            target=str(item.id),
            details={"superseded": replaced},
        )
        await db.flush()
        return item

    async def reject(self, db: AsyncSession, owner_id: uuid.UUID, memory_id: uuid.UUID) -> None:
        item = await self.get(db, owner_id, memory_id)
        if item.status != Status.PENDING:
            raise MemoryStateError("Only pending candidates can be rejected")
        await db.delete(item)
        await audit.record(
            db, action="memory.rejected", actor="user", owner_id=owner_id, target=str(memory_id)
        )
        await db.flush()

    async def update(
        self,
        db: AsyncSession,
        owner_id: uuid.UUID,
        memory_id: uuid.UUID,
        *,
        content: str | None = None,
        memory_type: MemoryType | None = None,
        sensitivity: DataClass | None = None,
        expires_at: datetime | None = None,
        clear_expiry: bool = False,
    ) -> MemoryItem:
        """Owner edit. The previous version is kept; an edited candidate stays pending."""
        item = await self.get(db, owner_id, memory_id)
        db.add(
            MemoryVersion(
                memory_id=item.id,
                version=item.version,
                type=item.type,
                content=item.content,
                sensitivity=item.sensitivity,
                changed_by="user",
                reason="edit",
            )
        )
        content_changed = content is not None and clean(content) != item.content
        if content is not None:
            item.content = clean(content)
            item.search_text = fold(item.content)
        if memory_type is not None:
            item.type = memory_type.value
        if sensitivity is not None:
            item.sensitivity = sensitivity.value
        if clear_expiry:
            item.expires_at = None
        elif expires_at is not None:
            item.expires_at = expires_at
        item.version += 1
        if item.origin == Origin.INFERRED and item.status == Status.APPROVED:
            item.confidence = 1.0  # the owner reviewed and edited it
        await db.flush()
        if content_changed or sensitivity is not None:
            await db.execute(delete(MemoryEmbedding).where(MemoryEmbedding.memory_id == item.id))
            await self._store_embedding(db, item)
        await audit.record(
            db,
            action="memory.updated",
            actor="user",
            owner_id=owner_id,
            target=str(item.id),
            details={"version": item.version, "content_changed": content_changed},
        )
        await db.flush()
        return item

    async def delete(self, db: AsyncSession, owner_id: uuid.UUID, memory_id: uuid.UUID) -> None:
        """Hard delete: the row, its versions and embeddings go in one transaction."""
        item = await self.get(db, owner_id, memory_id)
        await db.execute(delete(MemoryEmbedding).where(MemoryEmbedding.memory_id == item.id))
        await db.execute(delete(MemoryVersion).where(MemoryVersion.memory_id == item.id))
        await db.execute(delete(MemoryItem).where(MemoryItem.id == item.id))
        await audit.record(
            db, action="memory.deleted", actor="user", owner_id=owner_id, target=str(memory_id)
        )
        await db.flush()

    async def purge_expired(self, db: AsyncSession, *, batch: int = 200) -> int:
        """Retention: hard delete memories past ``expires_at`` (same as a user delete)."""
        expired = list(
            (
                await db.execute(
                    select(MemoryItem.id, MemoryItem.owner_id)
                    .where(MemoryItem.expires_at < utcnow())
                    .limit(batch)
                )
            ).all()
        )
        for memory_id, owner_id in expired:
            await db.execute(delete(MemoryEmbedding).where(MemoryEmbedding.memory_id == memory_id))
            await db.execute(delete(MemoryVersion).where(MemoryVersion.memory_id == memory_id))
            await db.execute(delete(MemoryItem).where(MemoryItem.id == memory_id))
            await audit.record(
                db,
                action="memory.expired",
                actor="system",
                owner_id=owner_id,
                target=str(memory_id),
            )
        await db.flush()
        return len(expired)

    async def export(self, db: AsyncSession, owner_id: uuid.UUID) -> list[dict[str, Any]]:
        items = await self.list_items(db, owner_id, limit=MAX_ITEMS_PER_OWNER)
        await audit.record(
            db,
            action="memory.exported",
            actor="user",
            owner_id=owner_id,
            details={"count": len(items)},
        )
        return [item_out(i) for i in reversed(items)]

    # ----- embeddings ----------------------------------------------------------------------

    async def _embed_one(
        self, db: AsyncSession, owner_id: uuid.UUID, content: str, sensitivity: DataClass
    ) -> list[float] | None:
        if self.embedder is None or not self.embedder.allows(sensitivity):
            return None
        try:
            (vector,) = await self.embedder.embed(db, owner_id, [content], data_class=sensitivity)
        except ModelError as exc:
            # Best effort: the backfill retries later; full-text search works meanwhile.
            logger.warning("memory_embedding_failed", extra={"kind": exc.kind})
            return None
        return vector

    async def _store_embedding(self, db: AsyncSession, item: MemoryItem) -> None:
        if self.embedder is None:
            return
        vector = await self._embed_one(db, item.owner_id, item.content, DataClass(item.sensitivity))
        if vector is not None:
            db.add(
                MemoryEmbedding(
                    memory_id=item.id,
                    model_id=self.embedder.model_id,
                    dims=len(vector),
                    embedding=vector,
                )
            )

    async def backfill(self, db: AsyncSession, *, batch: int = BACKFILL_BATCH) -> int:
        """Embed memories that have no embedding for the current model. Returns the count."""
        embedder = self.embedder
        if embedder is None:
            return 0
        allowed = sensitivities_up_to(embedder.max_data_class)
        missing = (
            (
                await db.execute(
                    select(MemoryItem)
                    .where(
                        MemoryItem.status.in_([Status.APPROVED.value, Status.PENDING.value]),
                        MemoryItem.sensitivity.in_(allowed),
                        ~select(MemoryEmbedding.memory_id)
                        .where(
                            MemoryEmbedding.memory_id == MemoryItem.id,
                            MemoryEmbedding.model_id == embedder.model_id,
                        )
                        .exists(),
                    )
                    .order_by(MemoryItem.created_at)
                    .limit(batch)
                )
            )
            .scalars()
            .all()
        )
        done = 0
        for owner_id in {i.owner_id for i in missing}:
            items = [i for i in missing if i.owner_id == owner_id]
            data_class = max((DataClass(i.sensitivity) for i in items), key=lambda d: d.rank)
            try:
                vectors = await embedder.embed(
                    db, owner_id, [i.content for i in items], data_class=data_class
                )
            except ModelError as exc:
                logger.warning("memory_backfill_failed", extra={"kind": exc.kind})
                continue
            for item, vector in zip(items, vectors, strict=True):
                db.add(
                    MemoryEmbedding(
                        memory_id=item.id,
                        model_id=embedder.model_id,
                        dims=len(vector),
                        embedding=vector,
                    )
                )
                done += 1
        await db.flush()
        return done


def _uuid_or_none(value: object) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value)) if value else None
    except ValueError:
        return None


def item_out(item: MemoryItem) -> dict[str, Any]:
    return {
        "id": str(item.id),
        "type": item.type,
        "content": item.content,
        "origin": item.origin,
        "status": item.status,
        "sensitivity": item.sensitivity,
        "confidence": item.confidence,
        "source": item.source,
        "tainted": item.tainted,
        "version": item.version,
        "superseded_by": str(item.superseded_by) if item.superseded_by else None,
        "conflicts": item.conflicts,
        "expires_at": item.expires_at.isoformat() if item.expires_at else None,
        "approved_at": item.approved_at.isoformat() if item.approved_at else None,
        "last_used_at": item.last_used_at.isoformat() if item.last_used_at else None,
        "created_at": item.created_at.isoformat(),
        "updated_at": item.updated_at.isoformat(),
    }


__all__ = [
    "DuplicateMemoryError",
    "Found",
    "InvalidMemoryError",
    "Memory",
    "MemoryLimitError",
    "MemoryNotFoundError",
    "MemoryRefusedError",
    "MemoryServiceError",
    "MemoryStateError",
    "MemoryType",
    "Origin",
    "Similar",
    "Status",
    "item_out",
    "sensitivities_up_to",
]
