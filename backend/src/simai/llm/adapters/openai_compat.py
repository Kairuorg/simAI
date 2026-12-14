"""OpenAI-compatible Chat Completions adapter (Ollama, vLLM, LM Studio, OpenAI...).

Uses streaming with ``stream_options.include_usage``. Tool-call argument fragments
are accumulated per index and parsed once the stream ends.
"""

import json
from dataclasses import dataclass, field
from typing import Any

import httpx2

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
    ProviderRequest,
    ProviderResult,
    StopReason,
    TextBlock,
    TextSink,
    ToolResultBlock,
    ToolUseBlock,
    Usage,
)

PROVIDER = "openai_compat"

_FINISH: dict[str, StopReason] = {
    "stop": "end_turn",
    "tool_calls": "tool_use",
    "function_call": "tool_use",
    "length": "max_tokens",
    "content_filter": "refusal",
}


@dataclass
class _PendingCall:
    id: str = ""
    name: str = ""
    arguments: list[str] = field(default_factory=list[str])


@dataclass
class StreamAccumulator:
    """Folds streamed chat-completion chunks into a single result."""

    text: list[str] = field(default_factory=list[str])
    calls: dict[int, _PendingCall] = field(default_factory=dict[int, _PendingCall])
    finish_reason: str | None = None
    usage: Usage = field(default_factory=Usage)
    model: str = ""

    def feed(self, chunk: dict[str, Any]) -> str:
        """Apply one chunk; return any new visible text."""
        self.model = str(chunk.get("model") or self.model)
        usage: dict[str, Any] | None = chunk.get("usage")
        if usage:
            self.usage = Usage(
                input_tokens=int(usage.get("prompt_tokens") or 0),
                output_tokens=int(usage.get("completion_tokens") or 0),
            )
        new_text = ""
        choices: list[dict[str, Any]] = chunk.get("choices") or []
        for choice in choices:
            delta: dict[str, Any] = choice.get("delta") or {}
            content: Any = delta.get("content")
            if content:
                new_text += str(content)
            calls: list[dict[str, Any]] = delta.get("tool_calls") or []
            for call in calls:
                index: Any = call.get("index", len(self.calls))
                pending = self.calls.setdefault(int(index), _PendingCall())
                if call_id := call.get("id"):
                    pending.id = str(call_id)
                fn: dict[str, Any] = call.get("function") or {}
                if name := fn.get("name"):
                    pending.name += str(name)
                if arguments := fn.get("arguments"):
                    pending.arguments.append(str(arguments))
            if finish := choice.get("finish_reason"):
                self.finish_reason = str(finish)
        if new_text:
            self.text.append(new_text)
        return new_text

    def result(self) -> ProviderResult:
        blocks: list[Block] = []
        if text := "".join(self.text):
            blocks.append(TextBlock(text=text, provider=PROVIDER))
        for index in sorted(self.calls):
            call = self.calls[index]
            raw_args = "".join(call.arguments).strip() or "{}"
            call_id = call.id or f"call_{index}"
            try:
                parsed: Any = json.loads(raw_args)
            except json.JSONDecodeError:
                parsed = None
            if isinstance(parsed, dict):
                args: dict[str, Any] = dict(parsed)  # pyright: ignore[reportUnknownArgumentType]
                blocks.append(
                    ToolUseBlock(id=call_id, name=call.name, input=args, provider=PROVIDER)
                )
            else:
                blocks.append(
                    ToolUseBlock(
                        id=call_id,
                        name=call.name,
                        input_error="tool arguments are not a JSON object",
                        provider=PROVIDER,
                    )
                )
        stop: StopReason = _FINISH.get(self.finish_reason or "", "other")
        if self.calls and stop in {"end_turn", "other"}:
            stop = "tool_use"  # some servers report "stop" alongside tool calls
        return ProviderResult(
            content=blocks, stop_reason=stop, usage=self.usage, served_model=self.model
        )


class OpenAICompatProvider:
    name = PROVIDER

    def __init__(self, client: httpx2.AsyncClient, *, api_key: str | None) -> None:
        self._client = client
        self._headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}

    @classmethod
    def create(
        cls, *, base_url: str, api_key: str | None, connect_timeout: float, read_timeout: float
    ) -> "OpenAICompatProvider":
        client = httpx2.AsyncClient(
            base_url=base_url.rstrip("/") + "/",
            timeout=httpx2.Timeout(read_timeout, connect=connect_timeout),
            follow_redirects=False,
        )
        return cls(client, api_key=api_key)

    async def list_models(self) -> list[str]:
        try:
            response = await self._client.get("models", headers=self._headers)
            response.raise_for_status()
            body: Any = response.json()
        except (httpx2.HTTPError, ValueError):
            return []
        if not isinstance(body, dict):
            return []
        data: Any = body.get("data")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
        names: list[str] = []
        for item in data if isinstance(data, list) else []:  # pyright: ignore[reportUnknownVariableType]
            if isinstance(item, dict) and (model_id := item.get("id")):  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
                names.append(str(model_id))  # pyright: ignore[reportUnknownArgumentType]
        return sorted(names)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def embed(
        self, model: str, texts: list[str], *, timeout_seconds: float | None = None
    ) -> tuple[list[list[float]], int]:
        """Embed texts via /embeddings. Returns (vectors in input order, prompt tokens)."""
        try:
            response = await self._client.post(
                "embeddings",
                json={"model": model, "input": texts},
                headers=self._headers,
                timeout=timeout_seconds
                if timeout_seconds is not None
                else httpx2.USE_CLIENT_DEFAULT,
            )
        except httpx2.TimeoutException as exc:
            raise ProviderTimeoutError("Embedding endpoint timed out") from exc
        except httpx2.HTTPError as exc:
            raise ProviderUnavailableError("Cannot reach the embedding endpoint") from exc
        if response.status_code >= 400:
            raise _status_error(response.status_code)
        try:
            body: Any = response.json()
            items: list[Any] = sorted(body["data"], key=lambda d: int(d["index"]))
            vectors = [[float(x) for x in item["embedding"]] for item in items]
            usage: Any = body.get("usage") or {}
            tokens = int(usage.get("prompt_tokens") or 0)
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise ProviderUnavailableError("Malformed embedding response") from exc
        if len(vectors) != len(texts):
            raise ProviderUnavailableError("Embedding count does not match the input")
        return vectors, tokens

    async def stream(self, request: ProviderRequest, on_text: TextSink) -> ProviderResult:
        body = build_body(request)
        acc = StreamAccumulator()
        try:
            async with self._client.stream(
                "POST", "chat/completions", json=body, headers=self._headers
            ) as response:
                if response.status_code >= 400:
                    raise _status_error(response.status_code)
                async for line in response.aiter_lines():
                    payload = _sse_data(line)
                    if payload is None:
                        continue
                    if payload == "[DONE]":
                        break
                    try:
                        chunk: Any = json.loads(payload)
                    except json.JSONDecodeError as exc:
                        raise ProviderUnavailableError("Malformed stream chunk") from exc
                    if not isinstance(chunk, dict):
                        continue
                    if chunk.get("error"):  # pyright: ignore[reportUnknownMemberType]
                        raise ProviderUnavailableError("Provider reported a stream error")
                    if text := acc.feed(chunk):  # pyright: ignore[reportUnknownArgumentType]
                        await on_text(text)
        except httpx2.TimeoutException as exc:
            raise ProviderTimeoutError("Model endpoint timed out") from exc
        except httpx2.HTTPError as exc:
            raise ProviderUnavailableError("Cannot reach the model endpoint") from exc
        return acc.result()


def _sse_data(line: str) -> str | None:
    if not line.startswith("data:"):
        return None
    return line[5:].strip()


def _status_error(status: int) -> ModelError:
    if status in {401, 403}:
        return ProviderAuthError(f"Model endpoint rejected the credentials ({status})")
    if status == 429:
        return ProviderRateLimitError("Model endpoint rate limit reached")
    if status >= 500:
        return ProviderUnavailableError(f"Model endpoint error ({status})")
    return ProviderRequestError(f"Model endpoint rejected the request ({status})")


def build_body(request: ProviderRequest) -> dict[str, Any]:
    messages: list[dict[str, Any]] = [{"role": "system", "content": request.system}]
    for message in request.messages:
        messages.extend(_messages(message))
    body: dict[str, Any] = {
        "model": request.model,
        "messages": messages,
        "max_tokens": request.max_tokens,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if request.reasoning_off:
        body["reasoning_effort"] = "none"
    if request.tools:
        body["tools"] = [
            {
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description,
                    "parameters": t.input_schema,
                },
            }
            for t in request.tools
        ]
    return body


def _messages(message: ChatMessage) -> list[dict[str, Any]]:
    texts = [b.text for b in message.content if isinstance(b, TextBlock) and b.text]
    if message.role == "assistant":
        calls = [
            {
                "id": b.id,
                "type": "function",
                "function": {"name": b.name, "arguments": json.dumps(b.input, ensure_ascii=False)},
            }
            for b in message.content
            if isinstance(b, ToolUseBlock)
        ]
        out: dict[str, Any] = {"role": "assistant", "content": "\n\n".join(texts) or None}
        if calls:
            out["tool_calls"] = calls
        return [out]
    result: list[dict[str, Any]] = [
        {"role": "tool", "tool_call_id": b.tool_use_id, "content": b.content}
        for b in message.content
        if isinstance(b, ToolResultBlock)
    ]
    if texts:
        result.append({"role": "user", "content": "\n\n".join(texts)})
    return result
