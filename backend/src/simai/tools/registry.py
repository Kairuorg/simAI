"""In-process registry of the tools offered to the model."""

import re
from collections.abc import Iterable

from simai.llm.types import ToolSpec
from simai.tools.spec import TOOL_NAME_PATTERN, Tool

_NAME = re.compile(TOOL_NAME_PATTERN)


class ToolRegistry:
    def __init__(self, tools: Iterable[Tool] = ()) -> None:
        self._tools: dict[str, Tool] = {}
        for tool in tools:
            self.register(tool)

    def register(self, tool: Tool) -> None:
        if not _NAME.match(tool.name):
            raise ValueError(f"Invalid tool name {tool.name!r}")
        if tool.name in self._tools:
            raise ValueError(f"Duplicate tool {tool.name!r}")
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def all(self) -> list[Tool]:
        return list(self._tools.values())

    def specs(self, names: Iterable[str]) -> list[ToolSpec]:
        """Specs in a stable order (keeps the prompt prefix cacheable)."""
        return [
            ToolSpec(name=t.name, description=t.description, input_schema=t.input_schema)
            for name in sorted(set(names))
            if (t := self._tools.get(name)) is not None
        ]
