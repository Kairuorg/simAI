"""Registry of the tools offered to the model: built-in tools plus dynamic providers.

Dynamic tools (remote MCP tools the owner approved) live in the database; a provider
returns the current set and ``sync`` refreshes the registry from it. Every process
(API, worker) syncs before it offers or executes tools, so a change made in one process
is seen by the other at the next run step.
"""

import re
from collections.abc import Iterable
from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from simai.llm.types import ToolSpec
from simai.tools.spec import TOOL_NAME_PATTERN, Tool

_NAME = re.compile(TOOL_NAME_PATTERN)


class ToolProvider(Protocol):
    async def load(self, db: AsyncSession) -> list[Tool]:
        """The tools this provider currently offers (already approved by the owner)."""
        ...


class ToolRegistry:
    def __init__(self, tools: Iterable[Tool] = ()) -> None:
        self._tools: dict[str, Tool] = {}
        self._dynamic: dict[str, Tool] = {}
        self._providers: list[ToolProvider] = []
        for tool in tools:
            self.register(tool)

    def register(self, tool: Tool) -> None:
        if not _NAME.match(tool.name):
            raise ValueError(f"Invalid tool name {tool.name!r}")
        if tool.name in self._tools:
            raise ValueError(f"Duplicate tool {tool.name!r}")
        self._tools[tool.name] = tool

    def add_provider(self, provider: ToolProvider) -> None:
        self._providers.append(provider)

    async def sync(self, db: AsyncSession) -> None:
        """Reload dynamic tools. Built-in names always win; invalid names are skipped."""
        if not self._providers:
            return
        dynamic: dict[str, Tool] = {}
        for provider in self._providers:
            for tool in await provider.load(db):
                if _NAME.match(tool.name) and tool.name not in self._tools:
                    dynamic.setdefault(tool.name, tool)
        self._dynamic = dynamic

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name) or self._dynamic.get(name)

    def all(self) -> list[Tool]:
        return [*self._tools.values(), *self._dynamic.values()]

    def specs(self, names: Iterable[str]) -> list[ToolSpec]:
        """Specs in a stable order (keeps the prompt prefix cacheable)."""
        return [
            ToolSpec(name=t.name, description=t.description, input_schema=t.input_schema)
            for name in sorted(set(names))
            if (t := self.get(name)) is not None
        ]
