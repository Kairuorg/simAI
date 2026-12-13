"""Memory management for the owner: list, search, add, edit, approve, delete, export."""

import json
import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Response, status
from pydantic import BaseModel, Field

from simai.api.deps import DbDep, RuntimeDep, SessionDep, api_error
from simai.core.classification import DataClass
from simai.memory.service import (
    DuplicateMemoryError,
    InvalidMemoryError,
    MemoryNotFoundError,
    MemoryServiceError,
    MemoryType,
    Status,
    item_out,
)

router = APIRouter(prefix="/api/memory", tags=["memory"])


class MemoryIn(BaseModel):
    content: str = Field(min_length=1, max_length=1000)
    type: MemoryType
    sensitivity: DataClass = DataClass.PERSONAL
    expires_at: datetime | None = None


class MemoryPatch(BaseModel):
    content: str | None = Field(default=None, min_length=1, max_length=1000)
    type: MemoryType | None = None
    sensitivity: DataClass | None = None
    expires_at: datetime | None = None
    clear_expiry: bool = False


class ApproveIn(BaseModel):
    supersede: list[uuid.UUID] = Field(default_factory=list[uuid.UUID], max_length=5)


class SettingsIn(BaseModel):
    enabled: bool
    disabled_types: list[MemoryType] = Field(default_factory=list[MemoryType])


class SuppressionIn(BaseModel):
    pattern: str = Field(min_length=1, max_length=200)


def _error(exc: Exception) -> Exception:
    """Map a memory error to an HTTP error (the caller raises it)."""
    if isinstance(exc, MemoryNotFoundError):
        return api_error(404, "not_found", "Memory not found")
    if isinstance(exc, DuplicateMemoryError):
        return api_error(409, "duplicate", f"Already remembered ({exc.existing_id})")
    if isinstance(exc, InvalidMemoryError):
        return api_error(422, "invalid_input", str(exc))
    if isinstance(exc, MemoryServiceError):
        return api_error(409, exc.code, str(exc))
    return exc


@router.get("")
async def list_memories(
    current: SessionDep,
    db: DbDep,
    runtime: RuntimeDep,
    status_filter: Annotated[Status | None, Query(alias="status")] = None,
    type_filter: Annotated[MemoryType | None, Query(alias="type")] = None,
    q: Annotated[str | None, Query(max_length=300)] = None,
) -> list[dict[str, Any]]:
    memory = runtime.memory
    if q and q.strip():
        found = await memory.search(
            db,
            current.user.id,
            q,
            types=[type_filter.value] if type_filter else [],
            k=50,
        )
        await db.commit()
        return [item_out(f.item) | {"score": round(f.hit.score, 5)} for f in found]
    items = await memory.list_items(
        db, current.user.id, status=status_filter, memory_type=type_filter
    )
    await db.commit()
    return [item_out(i) for i in items]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_memory(
    body: MemoryIn, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> dict[str, Any]:
    try:
        item = await runtime.memory.create(
            db,
            current.user.id,
            content=body.content,
            memory_type=body.type,
            sensitivity=body.sensitivity,
            expires_at=body.expires_at,
        )
    except (MemoryServiceError, InvalidMemoryError) as exc:
        raise _error(exc) from exc
    await db.commit()
    return item_out(item)


@router.get("/export")
async def export_memories(
    current: SessionDep,
    db: DbDep,
    runtime: RuntimeDep,
    fmt: Annotated[Literal["json", "md"], Query(alias="format")] = "json",
) -> Response:
    items = await runtime.memory.export(db, current.user.id)
    await db.commit()
    stamp = datetime.now().strftime("%Y%m%d")
    if fmt == "md":
        lines = ["# SimAI memory export", ""]
        for item in items:
            lines.append(
                f"- **{item['type']}** ({item['status']}, {item['sensitivity']}): {item['content']}"
            )
        body, media, ext = "\n".join(lines) + "\n", "text/markdown; charset=utf-8", "md"
    else:
        body = json.dumps({"version": 1, "memories": items}, ensure_ascii=False, indent=2)
        media, ext = "application/json", "json"
    return Response(
        content=body,
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="simai-memory-{stamp}.{ext}"'},
    )


@router.get("/settings")
async def get_settings(current: SessionDep, db: DbDep, runtime: RuntimeDep) -> dict[str, Any]:
    row = await runtime.memory.settings(db, current.user.id)
    suppressions = await runtime.memory.suppressions(db, current.user.id)
    await db.commit()
    return {
        "enabled": row.enabled,
        "disabled_types": row.disabled_types,
        "embeddings": runtime.memory.embedder.model_id if runtime.memory.embedder else None,
        "suppressions": [
            {"id": str(s.id), "pattern": s.pattern, "created_at": s.created_at.isoformat()}
            for s in suppressions
        ],
    }


@router.put("/settings")
async def put_settings(
    body: SettingsIn, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> dict[str, Any]:
    await runtime.memory.update_settings(
        db,
        current.user.id,
        enabled=body.enabled,
        disabled_types=[t.value for t in body.disabled_types],
    )
    await db.commit()
    return await get_settings(current, db, runtime)


@router.post("/suppressions", status_code=status.HTTP_201_CREATED)
async def add_suppression(
    body: SuppressionIn, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> dict[str, Any]:
    try:
        row = await runtime.memory.add_suppression(db, current.user.id, body.pattern)
    except InvalidMemoryError as exc:
        raise _error(exc) from exc
    await db.commit()
    return {"id": str(row.id), "pattern": row.pattern, "created_at": row.created_at.isoformat()}


@router.delete("/suppressions/{suppression_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_suppression(
    suppression_id: uuid.UUID, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> Response:
    try:
        await runtime.memory.delete_suppression(db, current.user.id, suppression_id)
    except MemoryServiceError as exc:
        raise _error(exc) from exc
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{memory_id}")
async def get_memory(
    memory_id: uuid.UUID, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> dict[str, Any]:
    try:
        item = await runtime.memory.get(db, current.user.id, memory_id)
        versions = await runtime.memory.versions(db, current.user.id, memory_id)
    except MemoryServiceError as exc:
        raise _error(exc) from exc
    await db.commit()
    return item_out(item) | {
        "versions": [
            {
                "version": v.version,
                "type": v.type,
                "content": v.content,
                "sensitivity": v.sensitivity,
                "changed_by": v.changed_by,
                "created_at": v.created_at.isoformat(),
            }
            for v in versions
        ]
    }


@router.patch("/{memory_id}")
async def update_memory(
    memory_id: uuid.UUID, body: MemoryPatch, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> dict[str, Any]:
    try:
        item = await runtime.memory.update(
            db,
            current.user.id,
            memory_id,
            content=body.content,
            memory_type=body.type,
            sensitivity=body.sensitivity,
            expires_at=body.expires_at,
            clear_expiry=body.clear_expiry,
        )
    except (MemoryServiceError, InvalidMemoryError) as exc:
        raise _error(exc) from exc
    await db.commit()
    return item_out(item)


@router.post("/{memory_id}/approve")
async def approve_memory(
    memory_id: uuid.UUID, body: ApproveIn, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> dict[str, Any]:
    try:
        item = await runtime.memory.approve(
            db, current.user.id, memory_id, supersede=body.supersede
        )
    except MemoryServiceError as exc:
        raise _error(exc) from exc
    await db.commit()
    return item_out(item)


@router.post("/{memory_id}/reject", status_code=status.HTTP_204_NO_CONTENT)
async def reject_memory(
    memory_id: uuid.UUID, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> Response:
    try:
        await runtime.memory.reject(db, current.user.id, memory_id)
    except MemoryServiceError as exc:
        raise _error(exc) from exc
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/{memory_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_memory(
    memory_id: uuid.UUID, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> Response:
    try:
        await runtime.memory.delete(db, current.user.id, memory_id)
    except MemoryServiceError as exc:
        raise _error(exc) from exc
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
