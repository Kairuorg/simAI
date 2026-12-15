"""Note tools: create and list are allowed by default; delete needs approval."""

import uuid
from typing import Any

from pydantic import Field
from sqlalchemy import delete, func, or_, select

from simai.core.classification import ToolCategory
from simai.notes.models import Note
from simai.tools.spec import Tool, ToolContext, ToolError, ToolParams


class CreateNoteParams(ToolParams):
    title: str = Field(min_length=1, max_length=200, description="Short title")
    body: str = Field(default="", max_length=10_000, description="Note text")


class ListNotesParams(ToolParams):
    query: str | None = Field(
        default=None, max_length=200, description="Optional text to search for"
    )
    limit: int = Field(default=20, ge=1, le=50)


class DeleteNoteParams(ToolParams):
    note_id: uuid.UUID = Field(description="The id of the note to delete (from notes_list)")


def _summary(note: Note) -> dict[str, Any]:
    return {
        "id": str(note.id),
        "title": note.title,
        "updated_at": note.updated_at.isoformat(timespec="seconds"),
    }


async def _create(ctx: ToolContext, params: CreateNoteParams) -> dict[str, Any]:
    count = (
        await ctx.db.execute(
            select(func.count()).select_from(Note).where(Note.owner_id == ctx.owner_id)
        )
    ).scalar_one()
    if count >= 5_000:
        raise ToolError("Note limit reached (5000)")
    note = Note(owner_id=ctx.owner_id, title=params.title, body=params.body)
    ctx.db.add(note)
    await ctx.db.flush()
    return {"created": _summary(note)}


async def _list(ctx: ToolContext, params: ListNotesParams) -> dict[str, Any]:
    query = select(Note).where(Note.owner_id == ctx.owner_id)
    if params.query:
        pattern = (
            "%" + params.query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        )
        query = query.where(
            or_(Note.title.ilike(pattern, escape="\\"), Note.body.ilike(pattern, escape="\\"))
        )
    rows = (
        await ctx.db.execute(query.order_by(Note.updated_at.desc()).limit(params.limit))
    ).scalars()
    return {"notes": [{**_summary(n), "body": n.body[:500]} for n in rows]}


async def _get(ctx: ToolContext, note_id: uuid.UUID) -> Note:
    note = (
        await ctx.db.execute(select(Note).where(Note.id == note_id, Note.owner_id == ctx.owner_id))
    ).scalar_one_or_none()
    if note is None:
        raise ToolError("Note not found")
    return note


async def _delete_preview(ctx: ToolContext, params: DeleteNoteParams) -> dict[str, Any]:
    return _summary(await _get(ctx, params.note_id))


async def _delete(ctx: ToolContext, params: DeleteNoteParams) -> dict[str, Any]:
    note = await _get(ctx, params.note_id)
    await ctx.db.execute(delete(Note).where(Note.id == note.id, Note.owner_id == ctx.owner_id))
    return {"deleted": _summary(note)}


NOTE_TOOLS = (
    Tool(
        name="notes_create",
        activity="writing",
        description="Save a new personal note for the user inside SimAI.",
        params=CreateNoteParams,
        handler=_create,
        category=ToolCategory.REVERSIBLE_WRITE,
        reversible=True,
    ),
    Tool(
        name="notes_list",
        activity="reading",
        description="List or search the user's saved notes (newest first).",
        params=ListNotesParams,
        handler=_list,
        category=ToolCategory.READ_ONLY,
        idempotent=True,
        reversible=True,
    ),
    Tool(
        name="notes_delete",
        description="Delete one of the user's notes by id. The user is asked to approve this.",
        params=DeleteNoteParams,
        handler=_delete,
        preview=_delete_preview,
        category=ToolCategory.DESTRUCTIVE,
    ),
)
