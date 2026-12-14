"""Rule definitions and their deterministic evaluation (no model involved)."""

import re
from typing import Annotated, Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field

from simai.core.classification import ToolCategory
from simai.core.text import fold
from simai.profile.service import Autonomy

EVENT_TYPE_PATTERN = r"^simai(\.[a-z_]+)+(\.\*)?$"
MAX_CONDITIONS = 10
_TEMPLATE = re.compile(r"\{\{\s*([a-z_][a-z0-9_]*)\s*\}\}")
TEMPLATE_VALUE_CHARS = 200

# What an automation run may use at each autonomy level. Policy still applies on top
# (e.g. external communication always needs approval); this can only narrow it.
AUTONOMY_TOOL_CATEGORIES: dict[Autonomy, frozenset[ToolCategory]] = {
    Autonomy.PASSIVE: frozenset(),
    Autonomy.INFORMATIVE: frozenset({ToolCategory.READ_ONLY}),
    Autonomy.SUGGESTIVE: frozenset({ToolCategory.READ_ONLY, ToolCategory.REVERSIBLE_WRITE}),
    Autonomy.CONTROLLED: frozenset(
        {
            ToolCategory.READ_ONLY,
            ToolCategory.REVERSIBLE_WRITE,
            ToolCategory.SENSITIVE_READ,
            ToolCategory.EXTERNAL_COMM,
        }
    ),
    Autonomy.ADVANCED: frozenset(ToolCategory),
}


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Condition(_Strict):
    path: str = Field(pattern=r"^[a-z_][a-z0-9_]*(\.[a-z_][a-z0-9_]*){0,4}$")
    op: Literal["eq", "ne", "in", "contains", "gt", "gte", "lt", "lte", "exists"]
    value: str | int | float | bool | list[str | int | float] | None = None


class NotifyAction(_Strict):
    kind: Literal["notify"]
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(default="", max_length=2000)
    priority: Literal["low", "normal", "high"] = "normal"


class AgentRunAction(_Strict):
    kind: Literal["agent_run"]
    prompt: str = Field(min_length=1, max_length=4000)
    title: str | None = Field(default=None, max_length=200)


WorkflowParam = str | int | bool | list[str]


class WorkflowAction(_Strict):
    """A workflow implemented in code (e.g. the daily briefing), run by the worker.

    ``params`` are checked against the workflow's own parameter model by the API (the
    workflows module owns them); here only their size is bounded.
    """

    kind: Literal["workflow"]
    workflow: Literal["daily_briefing", "quote_followup"]
    title: str | None = Field(default=None, max_length=200)
    params: dict[str, WorkflowParam] = Field(
        default_factory=dict[str, WorkflowParam], max_length=10
    )


AnyAction = NotifyAction | AgentRunAction | WorkflowAction
Action = Annotated[AnyAction, Field(discriminator="kind")]


class ActionModel(_Strict):
    action: Action


def parse_action(data: dict[str, Any]) -> AnyAction:
    return ActionModel.model_validate({"action": data}).action


def type_matches(pattern: str, event_type: str) -> bool:
    if pattern.endswith(".*"):
        return event_type.startswith(pattern[:-1])
    return pattern == event_type


def _lookup(payload: dict[str, Any], path: str) -> tuple[bool, Any]:
    current: Any = payload
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return False, None
        current = current[part]  # pyright: ignore[reportUnknownVariableType]
    return True, cast(Any, current)


def _compare(op: str, actual: Any, expected: Any) -> bool:
    if op == "eq":
        return actual == expected
    if op == "ne":
        return actual != expected
    if op == "in":
        return isinstance(expected, list) and actual in expected
    if op == "contains":
        if isinstance(actual, str) and isinstance(expected, str):
            # Turkish-aware: "fiyat" matches "FİYAT" and "Fiyat" (see core.text.fold).
            return fold(expected) in fold(actual)
        return isinstance(actual, list) and expected in actual
    numeric = (int, float)
    if not isinstance(actual, numeric) or not isinstance(expected, numeric):
        return False
    if isinstance(actual, bool) or isinstance(expected, bool):
        return False
    return {
        "gt": actual > expected,
        "gte": actual >= expected,
        "lt": actual < expected,
        "lte": actual <= expected,
    }.get(op, False)


def conditions_match(conditions: list[dict[str, Any]], payload: dict[str, Any]) -> bool:
    """All conditions must hold. Malformed conditions never match (fail closed)."""
    for raw in conditions:
        try:
            condition = Condition.model_validate(raw)
        except ValueError:
            return False
        found, actual = _lookup(payload, condition.path)
        if condition.op == "exists":
            if found != bool(condition.value if condition.value is not None else True):
                return False
            continue
        if not found or not _compare(condition.op, actual, condition.value):
            return False
    return True


def render(template: str, payload: dict[str, Any]) -> str:
    """Fill ``{{key}}`` from top-level scalar payload values. Nothing else is evaluated."""

    def value(match: re.Match[str]) -> str:
        item = payload.get(match.group(1))
        if isinstance(item, str | int | float) and not isinstance(item, bool):
            return str(item)[:TEMPLATE_VALUE_CHARS]
        return ""

    return _TEMPLATE.sub(value, template)
