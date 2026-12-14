"""Provider-neutral request/response types.

Blocks produced by a provider may carry ``raw`` (the provider's own JSON for that
block). When a transcript is sent back to the same provider, the raw form is used
unchanged; this keeps provider-specific data (e.g. Anthropic thinking signatures)
byte-stable across tool-use turns.
"""

from collections.abc import Awaitable, Callable
from typing import Annotated, Any, Literal, Protocol

from pydantic import BaseModel, Field

from simai.core.classification import DataClass


class TextBlock(BaseModel):
    type: Literal["text"] = "text"
    text: str
    provider: str | None = None
    raw: dict[str, Any] | None = None


class ToolUseBlock(BaseModel):
    type: Literal["tool_use"] = "tool_use"
    id: str
    name: str
    input: dict[str, Any] = Field(default_factory=dict)
    # Set when the provider returned arguments that are not a JSON object.
    input_error: str | None = None
    provider: str | None = None
    raw: dict[str, Any] | None = None


class ToolResultBlock(BaseModel):
    type: Literal["tool_result"] = "tool_result"
    tool_use_id: str
    content: str
    is_error: bool = False


class OpaqueBlock(BaseModel):
    """A provider-specific block (thinking, fallback marker...) replayed only to its provider."""

    type: Literal["opaque"] = "opaque"
    provider: str
    raw: dict[str, Any]


Block = Annotated[
    TextBlock | ToolUseBlock | ToolResultBlock | OpaqueBlock, Field(discriminator="type")
]


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: list[Block]

    @classmethod
    def user_text(cls, text: str) -> "ChatMessage":
        return cls(role="user", content=[TextBlock(text=text)])

    @classmethod
    def assistant_text(cls, text: str) -> "ChatMessage":
        return cls(role="assistant", content=[TextBlock(text=text)])


class ToolSpec(BaseModel):
    name: str
    description: str
    input_schema: dict[str, Any]


StopReason = Literal["end_turn", "tool_use", "max_tokens", "refusal", "other"]
# "off": a short, structured task; models that think by default are asked not to,
# where the model's catalog entry says the endpoint supports that.
Reasoning = Literal["default", "off"]


class Usage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0


class ProviderRequest(BaseModel):
    """What an adapter receives: a concrete model name and an output token cap."""

    model: str
    system: str
    messages: list[ChatMessage]
    tools: list[ToolSpec] = Field(default_factory=list[ToolSpec])
    max_tokens: int
    server_fallback: bool = False
    reasoning_off: bool = False


class ProviderResult(BaseModel):
    content: list[Block]
    stop_reason: StopReason
    usage: Usage
    served_model: str
    request_id: str | None = None


class ChatRequest(BaseModel):
    """What the harness asks the gateway for."""

    system: str
    messages: list[ChatMessage]
    tools: list[ToolSpec] = Field(default_factory=list[ToolSpec])
    data_class: DataClass = DataClass.PERSONAL
    max_tokens: int | None = None
    reasoning: Reasoning = "default"


TextSink = Callable[[str], Awaitable[None]]


class ChatProvider(Protocol):
    """A provider adapter. Implementations must not retry; the gateway does."""

    name: str

    async def stream(self, request: ProviderRequest, on_text: TextSink) -> ProviderResult: ...
