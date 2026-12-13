"""``time_now``: the current date and time in the user's (or a given) time zone."""

from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field

from simai.core.classification import DataClass, ToolCategory
from simai.core.clock import utcnow
from simai.tools.spec import Tool, ToolContext, ToolError, ToolParams


class TimeNowParams(ToolParams):
    timezone: str | None = Field(
        default=None,
        max_length=64,
        description="IANA time zone, e.g. Europe/Istanbul. Defaults to the user's time zone.",
    )


async def _time_now(ctx: ToolContext, params: TimeNowParams) -> dict[str, Any]:
    name = params.timezone or ctx.timezone
    try:
        zone = ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ToolError(f"Unknown time zone {name!r}") from exc
    now = utcnow().astimezone(zone)
    return {
        "iso": now.isoformat(timespec="seconds"),
        "timezone": name,
        "weekday": now.strftime("%A"),
    }


TIME_NOW = Tool(
    name="time_now",
    description=(
        "Get the current date, time and weekday. Use this whenever the answer depends "
        "on today's date or the current time."
    ),
    params=TimeNowParams,
    handler=_time_now,
    category=ToolCategory.READ_ONLY,
    data_class_out=DataClass.PUBLIC,
    idempotent=True,
    reversible=True,
    timeout_seconds=5,
)
