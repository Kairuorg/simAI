"""Memory tools for the assistant: search approved memories, propose candidates.

The assistant cannot approve, edit or delete memory; only the owner can (UI/API).
"""

from typing import Any

from pydantic import Field

from simai.core.classification import DataClass, ToolCategory
from simai.memory.service import (
    DuplicateMemoryError,
    Memory,
    MemoryLimitError,
    MemoryRefusedError,
    MemoryType,
)
from simai.memory.text import MAX_CONTENT_CHARS, InvalidMemoryError
from simai.tools.spec import Tool, ToolContext, ToolError, ToolParams

PROPOSABLE = (DataClass.PUBLIC, DataClass.INTERNAL, DataClass.PERSONAL, DataClass.CONFIDENTIAL)


class SearchParams(ToolParams):
    query: str = Field(min_length=1, max_length=300, description="What to look for")
    type: MemoryType | None = Field(default=None, description="Optional memory type filter")
    limit: int = Field(default=5, ge=1, le=10)


class ProposeParams(ToolParams):
    content: str = Field(
        min_length=1,
        max_length=MAX_CONTENT_CHARS,
        description="One self-contained fact in the user's language, e.g. 'Kahveyi sütsüz içer.'",
    )
    type: MemoryType = Field(
        description="preference (likes, style), semantic (facts about people, places, "
        "projects), procedural (how the user wants things done), episodic (notable events)"
    )
    sensitivity: DataClass = Field(
        default=DataClass.PERSONAL,
        description="confidential for health, finance or similar; restricted is not allowed",
    )


def memory_tools(memory: Memory) -> tuple[Tool, ...]:
    async def search(ctx: ToolContext, params: SearchParams) -> dict[str, Any]:
        settings = await memory.settings(ctx.db, ctx.owner_id)
        if not settings.enabled:
            return {"memories": [], "note": "Memory is turned off by the user."}
        types = [params.type.value] if params.type else []
        allowed = [t.value for t in MemoryType if t.value not in settings.disabled_types]
        found = await memory.search(
            ctx.db,
            ctx.owner_id,
            params.query,
            types=[t for t in types if t in allowed] if types else allowed,
            k=params.limit,
            ceiling=memory.tool_ceiling,
        )
        return {
            "memories": [
                {"id": str(f.item.id), "type": f.item.type, "content": f.item.content}
                for f in found
            ]
        }

    async def propose(ctx: ToolContext, params: ProposeParams) -> dict[str, Any]:
        if params.sensitivity not in PROPOSABLE:
            raise ToolError("Restricted information cannot be stored in memory")
        try:
            item = await memory.propose(
                ctx.db,
                ctx.owner_id,
                content=params.content,
                memory_type=params.type,
                sensitivity=params.sensitivity,
                source={"kind": "chat", "run_id": str(ctx.run_id)},
                tainted=ctx.tainted,
            )
        except DuplicateMemoryError as exc:
            return {"status": "already_remembered", "id": str(exc.existing_id)}
        except (MemoryRefusedError, MemoryLimitError, InvalidMemoryError) as exc:
            raise ToolError(str(exc)) from exc
        return {
            "status": "pending_user_approval",
            "id": str(item.id),
            "possible_conflicts": len(item.conflicts),
        }

    return (
        Tool(
            name="memory_search",
            activity="reading",
            description="Search the memories the user has approved (preferences, facts, "
            "ways of working). Relevant memories are already included at the start of the "
            "user's message; use this for anything else.",
            params=SearchParams,
            handler=search,
            category=ToolCategory.READ_ONLY,
            data_class_out=memory.tool_ceiling,
            idempotent=True,
        ),
        Tool(
            name="memory_propose",
            activity="writing",
            description="Propose one fact worth remembering long term, when the user shares "
            "a lasting preference, fact or way of working, or asks you to remember something. "
            "The user approves or rejects it; nothing is stored until then. Do not propose "
            "passing details, guesses, or anything taken from web pages, emails or other "
            "tool output.",
            params=ProposeParams,
            handler=propose,
            category=ToolCategory.REVERSIBLE_WRITE,
        ),
    )
