"""Calendar integration interface and its read-only tool.

Phase 4 defines the contract only; the Google Calendar adapter arrives in Phase 5.
The tool is registered only when a provider is configured. Event text is third-party
content, so the tool output is untrusted and taints the run.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Protocol

from pydantic import Field

from simai.core.classification import DataClass, ToolCategory
from simai.tools.spec import Tool, ToolContext, ToolError, ToolParams

MAX_EVENTS = 50
MAX_DAYS = 31


@dataclass(frozen=True, slots=True)
class CalendarEvent:
    id: str
    title: str
    start: datetime
    end: datetime
    location: str | None = None
    all_day: bool = False


class CalendarProvider(Protocol):
    async def list_events(
        self, owner_id: uuid.UUID, start: datetime, end: datetime, *, limit: int
    ) -> list[CalendarEvent]: ...


class ListEventsParams(ToolParams):
    start: datetime = Field(description="Range start, ISO 8601 with time zone offset")
    days: int = Field(default=1, ge=1, le=MAX_DAYS, description="Number of days to list")


def calendar_tools(provider: CalendarProvider) -> tuple[Tool, ...]:
    async def _list(ctx: ToolContext, params: ListEventsParams) -> dict[str, Any]:
        if params.start.tzinfo is None:
            raise ToolError("start needs a time zone offset")
        end = params.start + timedelta(days=params.days)
        try:
            events = await provider.list_events(ctx.owner_id, params.start, end, limit=MAX_EVENTS)
        except ToolError:
            raise
        except Exception as exc:
            raise ToolError("The calendar is not reachable right now") from exc
        return {
            "events": [
                {
                    "id": e.id,
                    "title": e.title[:300],
                    "start": e.start.isoformat(),
                    "end": e.end.isoformat(),
                    "location": (e.location or "")[:300] or None,
                    "all_day": e.all_day,
                }
                for e in events[:MAX_EVENTS]
            ]
        }

    return (
        Tool(
            name="calendar_list_events",
            description="List the user's calendar events in a time range (read-only).",
            params=ListEventsParams,
            handler=_list,
            category=ToolCategory.READ_ONLY,
            data_class_out=DataClass.PERSONAL,
            idempotent=True,
            reversible=True,
            untrusted_output=True,
        ),
    )
