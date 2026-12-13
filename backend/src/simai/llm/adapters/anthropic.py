"""Anthropic Messages API adapter using the official SDK (streaming)."""

from typing import Any

import anthropic

from simai.llm.errors import (
    ModelError,
    ProviderAuthError,
    ProviderRateLimitError,
    ProviderRequestError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from simai.llm.types import (
    Block,
    ChatMessage,
    OpaqueBlock,
    ProviderRequest,
    ProviderResult,
    StopReason,
    TextBlock,
    TextSink,
    ToolResultBlock,
    ToolUseBlock,
    Usage,
)

PROVIDER = "anthropic"
SERVER_FALLBACK_BETA = "server-side-fallback-2026-07-01"

_STOP_REASONS: dict[str, StopReason] = {
    "end_turn": "end_turn",
    "stop_sequence": "end_turn",
    "tool_use": "tool_use",
    "max_tokens": "max_tokens",
    "model_context_window_exceeded": "max_tokens",
    "refusal": "refusal",
}


class AnthropicProvider:
    name = PROVIDER

    def __init__(self, client: anthropic.AsyncAnthropic) -> None:
        self._client = client

    @classmethod
    def create(
        cls,
        *,
        api_key: str,
        base_url: str | None,
        connect_timeout: float,
        read_timeout: float,
    ) -> "AnthropicProvider":
        client = anthropic.AsyncAnthropic(
            api_key=api_key,
            base_url=base_url,
            max_retries=0,  # the gateway owns retries and fallback
            timeout=anthropic.Timeout(read_timeout, connect=connect_timeout),
        )
        return cls(client)

    async def aclose(self) -> None:
        await self._client.close()

    async def stream(self, request: ProviderRequest, on_text: TextSink) -> ProviderResult:
        params = build_params(request)
        try:
            async with self._client.beta.messages.stream(**params) as stream:
                async for event in stream:
                    if event.type == "text" and event.text:
                        await on_text(event.text)
                final = await stream.get_final_message()
        except anthropic.APIError as exc:
            raise map_error(exc) from exc
        return parse_message(final.model_dump(mode="json", exclude_none=True))


def build_params(request: ProviderRequest) -> dict[str, Any]:
    params: dict[str, Any] = {
        "model": request.model,
        "max_tokens": request.max_tokens,
        "system": request.system,
        "messages": [_message(m) for m in request.messages],
        # Automatic prompt caching of the stable prefix (system, tools, history).
        "cache_control": {"type": "ephemeral"},
    }
    if request.tools:
        params["tools"] = [
            {"name": t.name, "description": t.description, "input_schema": t.input_schema}
            for t in request.tools
        ]
    if request.server_fallback:
        # Server-side refusal fallback, routed by refusal category.
        params["betas"] = [SERVER_FALLBACK_BETA]
        params["fallbacks"] = "default"
    return params


def _message(message: ChatMessage) -> dict[str, Any]:
    content: list[dict[str, Any]] = []
    for block in message.content:
        match block:
            case TextBlock(text=text):
                if text:
                    content.append({"type": "text", "text": text})
            case ToolUseBlock(id=bid, name=name, input=inp):
                content.append({"type": "tool_use", "id": bid, "name": name, "input": inp})
            case ToolResultBlock(tool_use_id=tid, content=text, is_error=err):
                content.append(
                    {"type": "tool_result", "tool_use_id": tid, "content": text, "is_error": err}
                )
            case OpaqueBlock(provider=provider, raw=raw):
                # Thinking/fallback blocks are passed back unchanged, to Anthropic only.
                if provider == PROVIDER:
                    content.append(raw)
    if not content:
        content.append({"type": "text", "text": "(empty)"})
    return {"role": message.role, "content": content}


def _int(value: Any) -> int:
    return int(value) if isinstance(value, int) else 0


def parse_message(data: dict[str, Any]) -> ProviderResult:
    blocks: list[Block] = []
    content: list[dict[str, Any]] = data.get("content") or []
    for raw in content:
        kind = raw.get("type")
        if kind == "text":
            blocks.append(TextBlock(text=str(raw.get("text", "")), provider=PROVIDER))
        elif kind == "tool_use":
            inp: Any = raw.get("input")
            if isinstance(inp, dict):
                args: dict[str, Any] = dict(inp)  # pyright: ignore[reportUnknownArgumentType]
                blocks.append(
                    ToolUseBlock(
                        id=str(raw["id"]), name=str(raw["name"]), input=args, provider=PROVIDER
                    )
                )
            else:
                blocks.append(
                    ToolUseBlock(
                        id=str(raw["id"]),
                        name=str(raw["name"]),
                        input_error="tool input is not a JSON object",
                        provider=PROVIDER,
                    )
                )
        else:
            blocks.append(OpaqueBlock(provider=PROVIDER, raw=raw))
    usage: dict[str, Any] = data.get("usage") or {}
    return ProviderResult(
        content=blocks,
        stop_reason=_STOP_REASONS.get(str(data.get("stop_reason")), "other"),
        usage=Usage(
            input_tokens=_int(usage.get("input_tokens")),
            output_tokens=_int(usage.get("output_tokens")),
            cache_read_tokens=_int(usage.get("cache_read_input_tokens")),
            cache_write_tokens=_int(usage.get("cache_creation_input_tokens")),
        ),
        served_model=str(data.get("model", "")),
        request_id=None,
    )


def map_error(exc: anthropic.APIError) -> ModelError:
    # Messages never include the API key; the SDK error text is safe but kept short.
    if isinstance(exc, anthropic.APITimeoutError):
        return ProviderTimeoutError("Anthropic request timed out")
    if isinstance(exc, anthropic.APIConnectionError):
        return ProviderUnavailableError("Cannot reach the Anthropic API")
    if isinstance(exc, anthropic.RateLimitError):
        return ProviderRateLimitError("Anthropic rate limit reached")
    if isinstance(exc, anthropic.AuthenticationError | anthropic.PermissionDeniedError):
        return ProviderAuthError("Anthropic rejected the API key")
    if isinstance(exc, anthropic.APIStatusError):
        if exc.status_code >= 500:
            return ProviderUnavailableError(f"Anthropic server error ({exc.status_code})")
        return ProviderRequestError(f"Anthropic rejected the request ({exc.status_code})")
    return ProviderUnavailableError("Anthropic stream failed")
