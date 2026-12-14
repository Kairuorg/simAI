"""Run state, budgets, usage and checkpoint shapes (stored as JSONB on ``runs``)."""

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, Field

from simai.core.classification import DataClass
from simai.llm.types import ChatMessage, Reasoning, ToolResultBlock, Usage


class RunStatus(StrEnum):
    QUEUED = "queued"
    EXECUTING = "executing"
    AWAITING_APPROVAL = "awaiting_approval"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


ACTIVE_STATUSES = frozenset({RunStatus.QUEUED, RunStatus.EXECUTING, RunStatus.AWAITING_APPROVAL})


class RunBudgets(BaseModel):
    max_iterations: int
    max_cost_usd: Decimal
    daily_limit_usd: Decimal
    wall_clock_seconds: int


class RunUsage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: Decimal = Decimal(0)
    model_calls: int = 0
    tool_calls: int = 0
    last_model: str | None = None

    def add_call(self, usage: Usage, cost: Decimal, model_id: str) -> None:
        self.model_calls += 1
        self.input_tokens += usage.input_tokens
        self.output_tokens += usage.output_tokens
        self.cost_usd += cost
        self.last_model = model_id


class PendingTools(BaseModel):
    """Tool uses from one assistant turn; results are sent back together, in order."""

    order: list[str]
    results: dict[str, ToolResultBlock] = Field(default_factory=dict)
    awaiting: dict[str, str] = Field(default_factory=dict)  # tool_use_id -> tool_call_id


class Checkpoint(BaseModel):
    system: str
    messages: list[ChatMessage]
    # Number of messages that came from the conversation (the rest belong to this run).
    history_len: int
    tools: list[str]
    data_class: DataClass
    timezone: str
    iteration: int = 0
    seq: int = 0
    call_counts: dict[str, int] = Field(default_factory=dict)
    pending: PendingTools | None = None
    # Memory context for the triggering user turn. Kept apart from ``messages`` and
    # prepended at request time, so it can be dropped when the run ends: deleting a
    # memory must not leave copies in finished runs.
    context: str | None = None
    # Per-run model call shape (e.g. a short JSON answer): output cap and reasoning.
    max_tokens: int | None = None
    reasoning: Reasoning = "default"


@dataclass(frozen=True, slots=True)
class RunSettings:
    """What a background run (automation, workflow) needs from the composition root."""

    route: list[str]
    budgets: RunBudgets
    ceiling: DataClass


# chat model chosen by the owner (or None) → route, budgets and data-class ceiling
RunSettingsFactory = Callable[[str | None], RunSettings]
