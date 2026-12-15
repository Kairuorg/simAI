"""LLM-independent policy evaluation. Called only by the ToolExecutor."""

import tomllib
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from simai.core.classification import DataClass, ToolCategory


class Decision(StrEnum):
    ALLOW = "allow"
    REQUIRE_APPROVAL = "require_approval"
    DENY = "deny"

    @property
    def strictness(self) -> int:
        return _STRICTNESS[self]


_STRICTNESS = {Decision.ALLOW: 0, Decision.REQUIRE_APPROVAL: 1, Decision.DENY: 2}


@dataclass(frozen=True, slots=True)
class PolicyInput:
    tool_name: str
    category: ToolCategory
    tainted: bool = False
    emergency_stop: bool = False
    # The call sends its arguments to a third party (remote MCP tool).
    remote: bool = False
    # The most sensitive data the run holds so far (raised by tool outputs).
    data_class: DataClass = DataClass.PERSONAL


@dataclass(frozen=True, slots=True)
class PolicyDecision:
    decision: Decision
    rule: str
    reason: str


class PolicyConfigError(ValueError):
    pass


def _decision(value: object, where: str) -> Decision:
    try:
        return Decision(str(value))
    except ValueError as exc:
        raise PolicyConfigError(f"Invalid decision {value!r} in {where}") from exc


class PolicyEngine:
    def __init__(
        self,
        categories: dict[ToolCategory, Decision],
        tainted: dict[ToolCategory, Decision],
        tools: dict[str, Decision],
        remote_tainted: Decision | None = None,
        remote_sensitive: tuple[DataClass, Decision] | None = None,
    ) -> None:
        self._categories = categories
        self._tainted = tainted
        self._tools = tools
        self._remote_tainted = remote_tainted
        self._remote_sensitive = remote_sensitive

    @classmethod
    def load(cls, path: Path | None = None) -> "PolicyEngine":
        path = path or Path(__file__).with_name("defaults.toml")
        data = tomllib.loads(path.read_text())
        categories = {
            ToolCategory(k): _decision(v, f"categories.{k}")
            for k, v in data.get("categories", {}).items()
        }
        tainted = {
            ToolCategory(k): _decision(v, f"tainted.{k}")
            for k, v in data.get("tainted", {}).items()
        }
        tools = {str(k): _decision(v, f"tools.{k}") for k, v in data.get("tools", {}).items()}
        remote = data.get("remote", {})
        remote_tainted = (
            _decision(remote["tainted"], "remote.tainted") if "tainted" in remote else None
        )
        remote_sensitive: tuple[DataClass, Decision] | None = None
        if "sensitive" in remote:
            try:
                floor = DataClass(str(remote.get("sensitive_from", DataClass.CONFIDENTIAL)))
            except ValueError as exc:
                raise PolicyConfigError("Invalid data class in remote.sensitive_from") from exc
            remote_sensitive = (floor, _decision(remote["sensitive"], "remote.sensitive"))
        return cls(categories, tainted, tools, remote_tainted, remote_sensitive)

    def evaluate(self, request: PolicyInput) -> PolicyDecision:
        if request.emergency_stop:
            return PolicyDecision(Decision.DENY, "emergency_stop", "Emergency stop is active")
        if request.tool_name in self._tools:
            result = PolicyDecision(
                self._tools[request.tool_name],
                f"tool:{request.tool_name}",
                "Per-tool rule",
            )
        elif request.category in self._categories:
            result = PolicyDecision(
                self._categories[request.category],
                f"category:{request.category}",
                f"Default rule for {request.category}",
            )
        else:
            return PolicyDecision(Decision.DENY, "default_deny", "No rule allows this action")
        escalation = self._tainted.get(request.category) if request.tainted else None
        if escalation is not None and escalation.strictness > result.decision.strictness:
            return PolicyDecision(
                escalation,
                f"tainted:{request.category}",
                "Untrusted content is present in this run",
            )
        remote = self._remote_tainted if request.remote and request.tainted else None
        if remote is not None and remote.strictness > result.decision.strictness:
            # Whatever category the owner gave it, a remote tool receives its arguments:
            # once untrusted content is in the run, those could carry exfiltrated data.
            return PolicyDecision(
                remote, "tainted:remote", "Untrusted content is present and the tool is remote"
            )
        if self._remote_sensitive is not None and request.remote:
            floor, sensitive = self._remote_sensitive
            if (
                request.data_class.rank >= floor.rank
                and sensitive.strictness > result.decision.strictness
            ):
                # The arguments could carry what the run has read; confidential data
                # never leaves for a third party without the owner seeing it first.
                return PolicyDecision(
                    sensitive,
                    "sensitive:remote",
                    "The run holds confidential data and the tool is remote",
                )
        return result

    def visible(self, tool_name: str, category: ToolCategory, *, emergency_stop: bool) -> bool:
        """Whether the model should be offered the tool at all (deny → hidden)."""
        decision = self.evaluate(PolicyInput(tool_name, category, emergency_stop=emergency_stop))
        return decision.decision is not Decision.DENY
