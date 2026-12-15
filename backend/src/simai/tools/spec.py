"""Tool declarations.

Parameters are a Pydantic model with ``extra="forbid"``; its JSON schema is what the
model sees, and the same model validates the arguments the model sends back.
"""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import cached_property
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from simai.core.classification import DataClass, ToolCategory
from simai.core.hashing import hash_json

TOOL_NAME_PATTERN = r"^[a-z][a-z0-9_]{0,63}$"  # valid for Anthropic and OpenAI-style APIs


class ToolParams(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ToolError(Exception):
    """An expected failure whose message is safe to show to the model and the user."""


@dataclass(frozen=True, slots=True)
class ToolContext:
    owner_id: uuid.UUID
    run_id: uuid.UUID
    timezone: str
    db: AsyncSession
    # True once untrusted content entered the run (taint tracking, ADR-0009).
    tainted: bool = False


Handler = Callable[[ToolContext, Any], Awaitable[dict[str, Any]]]
Preview = Callable[[ToolContext, Any], Awaitable[dict[str, Any]]]


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    params: type[ToolParams]
    handler: Handler
    category: ToolCategory
    data_class_out: DataClass = DataClass.PERSONAL
    idempotent: bool = False
    reversible: bool = False
    # True when the output may contain third-party content (email, web, MCP...).
    untrusted_output: bool = False
    # True when calling the tool sends its arguments to a third party (remote MCP).
    remote: bool = False
    timeout_seconds: float = 30.0
    version: str = "1"
    # What the companion character shows while the tool runs; None shows "working".
    activity: Literal["reading", "writing", "researching"] | None = None
    # Optional read-only description of the target, shown on approval cards.
    preview: Preview | None = None

    @cached_property
    def input_schema(self) -> dict[str, Any]:
        return self.params.model_json_schema()

    @cached_property
    def schema_hash(self) -> str:
        return hash_json({"name": self.name, "version": self.version, "schema": self.input_schema})
