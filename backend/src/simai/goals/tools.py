"""Read-only goal tool. There is deliberately no tool to create or change goals."""

from typing import Any, Literal

from pydantic import Field

from simai.core.classification import ToolCategory
from simai.goals import service
from simai.tools.spec import Tool, ToolContext, ToolParams


class ListGoalsParams(ToolParams):
    status: Literal["active", "done", "archived"] = Field(
        default="active", description="Which goals to list"
    )


async def _list(ctx: ToolContext, params: ListGoalsParams) -> dict[str, Any]:
    goals = await service.list_for_owner(ctx.db, ctx.owner_id, status=params.status)
    return {
        "goals": [
            {
                "id": str(g.id),
                "title": g.title,
                "description": g.description[:500],
                "due_at": g.due_at.isoformat(timespec="minutes") if g.due_at else None,
                "progress": g.progress,
            }
            for g in goals[:50]
        ]
    }


GOAL_TOOLS = (
    Tool(
        name="goals_list",
        description="List the user's goals with due dates and progress.",
        params=ListGoalsParams,
        handler=_list,
        category=ToolCategory.READ_ONLY,
        idempotent=True,
        reversible=True,
    ),
)
