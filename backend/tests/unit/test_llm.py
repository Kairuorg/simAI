"""Gateway pieces and provider adapters, using fake HTTP transports (no network)."""

import json
from decimal import Decimal
from typing import Any, cast

import anthropic
import httpx2
import pytest

from simai.core.classification import DataClass
from simai.llm.adapters.anthropic import AnthropicProvider, build_params, parse_message
from simai.llm.adapters.openai_compat import OpenAICompatProvider, StreamAccumulator, build_body
from simai.llm.catalog import Catalog, UnknownModelError, split_model_id
from simai.llm.errors import (
    ProviderAuthError,
    ProviderRateLimitError,
    ProviderRequestError,
    ProviderUnavailableError,
)
from simai.llm.gateway import ChatRequest, ModelGateway, estimate_input_tokens
from simai.llm.types import (
    ChatMessage,
    ChatProvider,
    OpaqueBlock,
    ProviderRequest,
    TextBlock,
    ToolResultBlock,
    ToolSpec,
    ToolUseBlock,
    Usage,
)

CATALOG = Catalog.load()


async def _ignore(_: str) -> None:
    return None


# ----- catalog -------------------------------------------------------------------------


def test_catalog_prices_and_costs() -> None:
    opus = CATALOG.get("anthropic:claude-opus-5-5")
    assert (opus.input_usd_per_mtok, opus.output_usd_per_mtok) == (
        Decimal("4.00"),
        Decimal("20.00"),
    )
    assert opus.cost(Usage(input_tokens=1_000_000, output_tokens=100_000)) == Decimal("6")
    assert opus.affordable_output_tokens(Decimal("0.02")) == 1000
    assert opus.affordable_output_tokens(Decimal("-1")) == 0
    assert CATALOG.get("openai_compat:qwen3.5:4b").is_free


def test_undeclared_models() -> None:
    unknown_local = CATALOG.get("openai_compat:some-new-model")
    assert (unknown_local.tools, unknown_local.known, unknown_local.is_free) == (False, False, True)
    with pytest.raises(UnknownModelError):
        CATALOG.get("anthropic:claude-imaginary")
    for bad in ("nocolon", "foo:bar", "anthropic:"):
        with pytest.raises(UnknownModelError):
            split_model_id(bad)


def test_input_token_estimate_is_pessimistic() -> None:
    request = ChatRequest(system="x" * 300, messages=[ChatMessage.user_text("y" * 300)])
    assert estimate_input_tokens(request) >= 200


# ----- Anthropic adapter ------------------------------------------------------------------


def _sse(*events: dict[str, Any]) -> bytes:
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()


ANTHROPIC_STREAM = _sse(
    {
        "type": "message_start",
        "message": {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": "claude-opus-5-5",
            "content": [],
            "stop_reason": None,
            "stop_sequence": None,
            "usage": {"input_tokens": 12, "output_tokens": 1, "cache_read_input_tokens": 5},
        },
    },
    {
        "type": "content_block_start",
        "index": 0,
        "content_block": {"type": "thinking", "thinking": "", "signature": ""},
    },
    {
        "type": "content_block_delta",
        "index": 0,
        "delta": {"type": "signature_delta", "signature": "sig-abc"},
    },
    {"type": "content_block_stop", "index": 0},
    {"type": "content_block_start", "index": 1, "content_block": {"type": "text", "text": ""}},
    {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "Mer"}},
    {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "haba"}},
    {"type": "content_block_stop", "index": 1},
    {
        "type": "content_block_start",
        "index": 2,
        "content_block": {"type": "tool_use", "id": "toolu_1", "name": "time_now", "input": {}},
    },
    {
        "type": "content_block_delta",
        "index": 2,
        "delta": {"type": "input_json_delta", "partial_json": '{"timezone": "UTC"}'},
    },
    {"type": "content_block_stop", "index": 2},
    {
        "type": "message_delta",
        "delta": {"stop_reason": "tool_use", "stop_sequence": None},
        "usage": {"output_tokens": 42},
    },
    {"type": "message_stop"},
)


def _anthropic(handler: Any) -> AnthropicProvider:
    client = anthropic.AsyncAnthropic(
        api_key="test-key-not-real",
        max_retries=0,
        http_client=anthropic.DefaultAsyncHttpxClient(transport=httpx2.MockTransport(handler)),
    )
    return AnthropicProvider(client)


def _request(**kw: Any) -> ProviderRequest:
    defaults: dict[str, Any] = {
        "model": "claude-opus-5-5",
        "system": "sys",
        "messages": [ChatMessage.user_text("hi")],
        "tools": [ToolSpec(name="time_now", description="d", input_schema={"type": "object"})],
        "max_tokens": 2048,
        "server_fallback": True,
    }
    return ProviderRequest(**(defaults | kw))


async def test_anthropic_stream_contract() -> None:
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(
            200, headers={"content-type": "text/event-stream"}, content=ANTHROPIC_STREAM
        )

    texts: list[str] = []

    async def sink(text: str) -> None:
        texts.append(text)

    result = await _anthropic(handler).stream(_request(), sink)

    assert texts == ["Mer", "haba"]
    assert result.stop_reason == "tool_use"
    assert result.usage == Usage(input_tokens=12, output_tokens=42, cache_read_tokens=5)
    thinking, text, tool = result.content
    assert isinstance(thinking, OpaqueBlock) and thinking.raw["signature"] == "sig-abc"
    assert isinstance(text, TextBlock) and text.text == "Merhaba"
    assert isinstance(tool, ToolUseBlock) and tool.input == {"timezone": "UTC"}

    (request,) = seen
    body = json.loads(request.content)
    assert body["model"] == "claude-opus-5-5"
    assert body["fallbacks"] == "default"
    assert body["cache_control"] == {"type": "ephemeral"}
    assert body["stream"] is True
    assert body["tools"][0]["name"] == "time_now"
    assert "server-side-fallback-2026-07-01" in request.headers["anthropic-beta"]
    auth = request.headers.get("x-api-key") or request.headers.get("authorization", "")
    assert auth.endswith("test-key-not-real")


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (401, ProviderAuthError),
        (403, ProviderAuthError),
        (429, ProviderRateLimitError),
        (400, ProviderRequestError),
        (500, ProviderUnavailableError),
        (529, ProviderUnavailableError),
    ],
)
async def test_anthropic_error_mapping(status: int, error: type[Exception]) -> None:
    def handler(_: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            status, json={"type": "error", "error": {"type": "x", "message": "m"}}
        )

    with pytest.raises(error):
        await _anthropic(handler).stream(_request(), _ignore)


async def test_anthropic_connection_error_is_unavailable() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("refused", request=request)

    with pytest.raises(ProviderUnavailableError):
        await _anthropic(handler).stream(_request(), _ignore)


def test_anthropic_params_replay_only_own_opaque_blocks() -> None:
    assistant = ChatMessage(
        role="assistant",
        content=[
            OpaqueBlock(
                provider="anthropic", raw={"type": "thinking", "thinking": "", "signature": "s"}
            ),
            OpaqueBlock(provider="other", raw={"type": "weird"}),
            TextBlock(text="ok"),
            ToolUseBlock(id="t1", name="time_now", input={}),
        ],
    )
    results = ChatMessage(
        role="user", content=[ToolResultBlock(tool_use_id="t1", content="{}", is_error=True)]
    )
    params = build_params(
        _request(messages=[ChatMessage.user_text("hi"), assistant, results], server_fallback=False)
    )
    assert [b["type"] for b in params["messages"][1]["content"]] == ["thinking", "text", "tool_use"]
    assert params["messages"][2]["content"][0] == {
        "type": "tool_result",
        "tool_use_id": "t1",
        "content": "{}",
        "is_error": True,
    }
    assert "fallbacks" not in params and "betas" not in params


def test_anthropic_parse_handles_refusal_and_bad_tool_input() -> None:
    result = parse_message(
        {
            "content": [{"type": "tool_use", "id": "t", "name": "x", "input": "oops"}],
            "stop_reason": "refusal",
            "usage": {},
        }
    )
    assert result.stop_reason == "refusal"
    (block,) = result.content
    assert isinstance(block, ToolUseBlock) and block.input_error is not None


# ----- OpenAI-compatible adapter -------------------------------------------------------------


def _chunks(*chunks: dict[str, Any]) -> bytes:
    lines = [f"data: {json.dumps(c)}\n\n" for c in chunks] + ["data: [DONE]\n\n"]
    return "".join(lines).encode()


OPENAI_STREAM = _chunks(
    {
        "model": "qwen3.5:4b",
        "choices": [{"index": 0, "delta": {"role": "assistant", "content": "Bak"}}],
    },
    {"choices": [{"index": 0, "delta": {"content": "ıyorum"}}]},
    {
        "choices": [
            {
                "index": 0,
                "delta": {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "call_a",
                            "function": {"name": "notes_list", "arguments": '{"que'},
                        }
                    ]
                },
            }
        ]
    },
    {
        "choices": [
            {
                "index": 0,
                "delta": {"tool_calls": [{"index": 0, "function": {"arguments": 'ry": "süt"}'}}]},
            }
        ]
    },
    {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]},
    {"choices": [], "usage": {"prompt_tokens": 30, "completion_tokens": 7}},
)


def _openai(handler: Any) -> OpenAICompatProvider:
    client = httpx2.AsyncClient(
        base_url="http://llm.test/v1/", transport=httpx2.MockTransport(handler)
    )
    return OpenAICompatProvider(client, api_key=None)


async def test_openai_compat_stream_contract() -> None:
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(
            200, headers={"content-type": "text/event-stream"}, content=OPENAI_STREAM
        )

    texts: list[str] = []

    async def sink(text: str) -> None:
        texts.append(text)

    result = await _openai(handler).stream(
        _request(model="qwen3.5:4b", server_fallback=False), sink
    )
    assert texts == ["Bak", "ıyorum"]
    assert result.stop_reason == "tool_use"
    assert result.usage == Usage(input_tokens=30, output_tokens=7)
    text, tool = result.content
    assert isinstance(text, TextBlock) and text.text == "Bakıyorum"
    assert isinstance(tool, ToolUseBlock) and (tool.id, tool.input) == ("call_a", {"query": "süt"})

    body = json.loads(seen[0].content)
    assert seen[0].url.path == "/v1/chat/completions"
    assert body["stream"] is True and body["stream_options"] == {"include_usage": True}
    assert body["messages"][0] == {"role": "system", "content": "sys"}
    assert body["tools"][0]["function"]["name"] == "time_now"
    assert "authorization" not in seen[0].headers


@pytest.mark.parametrize(
    ("status", "error"),
    [(401, ProviderAuthError), (404, ProviderRequestError), (503, ProviderUnavailableError)],
)
async def test_openai_compat_errors(status: int, error: type[Exception]) -> None:
    with pytest.raises(error):
        await _openai(lambda _: httpx2.Response(status, json={})).stream(_request(), _ignore)


async def test_openai_compat_list_models() -> None:
    provider = _openai(
        lambda _: httpx2.Response(200, json={"data": [{"id": "b"}, {"id": "a"}, {"x": 1}]})
    )
    assert await provider.list_models() == ["a", "b"]
    broken = _openai(lambda _: httpx2.Response(500))
    assert await broken.list_models() == []


def test_openai_compat_accumulator_edge_cases() -> None:
    acc = StreamAccumulator()
    acc.feed(
        {
            "choices": [
                {
                    "delta": {
                        "tool_calls": [
                            {"index": 0, "function": {"name": "x", "arguments": "not json"}}
                        ]
                    },
                    "finish_reason": "stop",
                }
            ]
        }
    )
    result = acc.result()
    (tool,) = result.content
    assert result.stop_reason == "tool_use"  # "stop" with tool calls is still a tool turn
    assert isinstance(tool, ToolUseBlock) and tool.input_error is not None and tool.id == "call_0"


def test_openai_compat_message_conversion() -> None:
    body = build_body(
        _request(
            messages=[
                ChatMessage.user_text("hi"),
                ChatMessage(
                    role="assistant",
                    content=[
                        TextBlock(text="calling"),
                        ToolUseBlock(id="c1", name="time_now", input={"a": 1}),
                    ],
                ),
                ChatMessage(
                    role="user", content=[ToolResultBlock(tool_use_id="c1", content="12:00")]
                ),
            ]
        )
    )
    roles = [m["role"] for m in body["messages"]]
    assert roles == ["system", "user", "assistant", "tool"]
    assert body["messages"][2]["tool_calls"][0]["function"]["arguments"] == '{"a": 1}'
    assert body["messages"][3] == {"role": "tool", "tool_call_id": "c1", "content": "12:00"}


def test_reasoning_off_is_sent_only_to_models_that_support_it() -> None:
    gateway = ModelGateway(
        CATALOG,
        {"anthropic": cast(ChatProvider, object()), "openai_compat": cast(ChatProvider, object())},
        {"anthropic": DataClass.PERSONAL, "openai_compat": DataClass.RESTRICTED},
    )
    request = ChatRequest(system="s", messages=[ChatMessage.user_text("hi")], max_tokens=2048)
    off = request.model_copy(update={"reasoning": "off"})

    def prepared(req: ChatRequest, model_id: str) -> ProviderRequest:
        reason, _, provider_request = gateway._prepare(req, model_id, None)  # pyright: ignore[reportPrivateUsage]
        assert reason is None and provider_request is not None
        return provider_request

    qwen = prepared(off, "openai_compat:qwen3.5:4b")
    assert qwen.reasoning_off is True and qwen.max_tokens == 2048
    assert build_body(qwen)["reasoning_effort"] == "none"
    # Default runs, and endpoints not known to accept the extension, get nothing extra.
    assert "reasoning_effort" not in build_body(prepared(request, "openai_compat:qwen3.5:4b"))
    assert "reasoning_effort" not in build_body(prepared(off, "openai_compat:llama3.2:1b"))
    assert prepared(off, "anthropic:claude-opus-5-5").reasoning_off is False


def test_small_answers_are_not_skipped_as_over_budget() -> None:
    """A request asking for fewer than MIN_OUTPUT_TOKENS needs only what it asked for."""
    gateway = ModelGateway(
        CATALOG, {"anthropic": cast(ChatProvider, object())}, {"anthropic": DataClass.PERSONAL}
    )
    small = ChatRequest(system="s", messages=[ChatMessage.user_text("hi")], max_tokens=512)
    reason, _, prepared = gateway._prepare(small, "anthropic:claude-opus-5-5", Decimal("0.50"))  # pyright: ignore[reportPrivateUsage]
    assert reason is None and prepared is not None and prepared.max_tokens == 512
    # With almost nothing left, even a small answer is skipped.
    reason, _, _ = gateway._prepare(small, "anthropic:claude-opus-5-5", Decimal("0.0001"))  # pyright: ignore[reportPrivateUsage]
    assert reason == "budget"
