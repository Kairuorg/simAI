"""MCP schema subset and Streamable HTTP client against the fake server (no database)."""

import json
from typing import Any

import pytest

from simai.core.netguard import NetGuard, OutboundPolicy, Response
from simai.mcp.client import LEGACY, MODERN, McpClient, McpError, Session, _parse_body, _render
from simai.mcp.schema import SchemaError, check_schema, trim_descriptions, validate
from tests.support.mcp_stub import INJECTION, FakeMcp

# ----- schema ---------------------------------------------------------------------------

PRICE = {
    "type": "object",
    "properties": {
        "code": {"type": "string", "minLength": 1, "maxLength": 5},
        "qty": {"type": "integer", "minimum": 1, "maximum": 10},
        "tags": {"type": "array", "items": {"$ref": "#/$defs/tag"}, "maxItems": 2},
        "mode": {"oneOf": [{"const": "a"}, {"const": "b"}]},
        "note": {"anyOf": [{"type": "string"}, {"type": "null"}]},
    },
    "required": ["code"],
    "additionalProperties": False,
    "$defs": {"tag": {"type": "string", "enum": ["x", "y"]}},
}


def test_schema_accepts_supported_subset() -> None:
    assert check_schema(PRICE) is PRICE
    validate(PRICE, {"code": "A1", "qty": 2, "tags": ["x"], "mode": "a", "note": None})


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ({}, "$.code: required"),
        ({"code": ""}, "$.code: too short"),
        ({"code": "ABCDEFG"}, "$.code: too long"),
        ({"code": "A", "qty": 0}, "$.qty: below the minimum"),
        ({"code": "A", "qty": True}, "$.qty: expected integer"),
        ({"code": "A", "tags": ["z"]}, "$.tags[0]: not one of the allowed values"),
        ({"code": "A", "tags": ["x", "y", "x"]}, "$.tags: too many items"),
        ({"code": "A", "mode": "c"}, "$.mode: must match exactly one allowed form"),
        ({"code": "A", "note": 3}, "$.note: matches none of the allowed forms"),
        ({"code": "A", "secret": "x"}, "$.secret: unexpected property"),
    ],
)
def test_schema_rejects_invalid_arguments(value: dict[str, Any], message: str) -> None:
    with pytest.raises(SchemaError, match=message.replace("$", r"\$").replace("[", r"\[")):
        validate(PRICE, value)


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "string"},
        {"type": "object", "properties": {"x": {"type": "string", "x-mcp-header": "X"}}},
        {"type": "object", "patternProperties": {"^a": {}}},
        {"type": "object", "properties": {"x": {"$ref": "https://evil.example/s.json"}}},
        {"type": "object", "properties": {"x": {"if": {}, "then": {}}}},
        {"type": "object", "properties": {"x": {"type": "date"}}},
        {"type": "object", "anyOf": []},
        "not a schema",
    ],
)
def test_unsupported_schemas_are_refused(schema: Any) -> None:
    with pytest.raises(SchemaError):
        check_schema(schema)


def test_deep_and_huge_schemas_are_refused() -> None:
    node: dict[str, Any] = {"type": "string"}
    for _ in range(12):
        node = {"type": "object", "properties": {"a": node}}
    with pytest.raises(SchemaError, match="nested too deeply"):
        check_schema(node)
    huge = {"type": "object", "properties": {f"p{i}": {"type": "string"} for i in range(2000)}}
    with pytest.raises(SchemaError, match="too large"):
        check_schema(huge)


def test_pattern_is_not_evaluated() -> None:
    # A catastrophic-backtracking regex would hang a validator that evaluates it.
    schema = {"type": "object", "properties": {"s": {"type": "string", "pattern": "^(a+)+$"}}}
    validate(check_schema(schema), {"s": "a" * 40 + "!"})


def test_trim_descriptions() -> None:
    schema = {"type": "object", "description": "d" * 900, "properties": {"a": {"title": "t" * 400}}}
    out = trim_descriptions(schema)
    assert len(out["description"]) == 300 and len(out["properties"]["a"]["title"]) == 300
    assert len(schema["description"]) == 900  # copy, not in place


# ----- client ---------------------------------------------------------------------------


def _client(fake: FakeMcp, token: str | None = None, session: Session | None = None) -> McpClient:
    guard = NetGuard(OutboundPolicy(), resolver=fake.resolve, transport=fake.transport())
    return McpClient(guard, fake.url, token=token, session=session)


@pytest.mark.parametrize("sse", [False, True])
async def test_modern_server(sse: bool) -> None:
    fake = FakeMcp(sse=sse)
    client = _client(fake)
    tools = await client.list_tools()
    assert [t.name for t in tools] == ["lookup_price", "send_message", "search_notes", "fancy"]
    assert client.session.version == MODERN
    result = await client.call_tool("lookup_price", {"code": "A1"})
    assert result.text == "A1: 42.50 TRY" and not result.is_error
    headers = fake.requests[-1]["headers"]
    assert headers["mcp-protocol-version"] == MODERN
    assert headers["mcp-method"] == "tools/call" and headers["mcp-name"] == "lookup_price"
    meta = fake.requests[-1]["body"]["params"]["_meta"]
    assert meta["io.modelcontextprotocol/clientCapabilities"] == {}  # no sampling/elicitation
    assert all(r["body"].get("method") != "initialize" for r in fake.requests)


@pytest.mark.parametrize("sse", [False, True])
async def test_legacy_server_falls_back_to_initialize(sse: bool) -> None:
    fake = FakeMcp(mode="legacy", sse=sse)
    session = Session()
    client = _client(fake, session=session)
    tools = await client.list_tools()
    assert len(tools) == 4 and session.version == LEGACY[0] and session.session_id
    methods = [r["body"].get("method") for r in fake.requests]
    assert methods == ["tools/list", "initialize", "notifications/initialized", "tools/list"]
    # The remembered era skips the modern probe next time.
    await _client(fake, session=session).call_tool("lookup_price", {"code": "B2"})
    assert fake.requests[-1]["body"]["method"] == "tools/call"
    assert fake.requests[-1]["headers"]["mcp-session-id"] == session.session_id
    assert len(fake.requests) == 5


async def test_legacy_session_expiry_reinitialises_once() -> None:
    fake = FakeMcp(mode="legacy")
    session = Session()
    await _client(fake, session=session).list_tools()
    fake.sessions.clear()  # server restarted
    result = await _client(fake, session=session).call_tool("lookup_price", {"code": "C"})
    assert result.text.startswith("C:")
    assert [r["body"].get("method") for r in fake.requests][-4:] == [
        "tools/call",
        "initialize",
        "notifications/initialized",
        "tools/call",
    ]


async def test_bearer_token() -> None:
    fake = FakeMcp(token="synthetic-token")
    with pytest.raises(McpError, match="unauthorized"):
        await _client(fake).list_tools()
    with pytest.raises(McpError, match="unauthorized"):
        await _client(fake, token="wrong").list_tools()
    assert len(await _client(fake, token="synthetic-token").list_tools()) == 4


async def test_input_required_is_refused() -> None:
    fake = FakeMcp(input_required=True)
    with pytest.raises(McpError, match="input_required"):
        await _client(fake).call_tool("lookup_price", {"code": "A"})
    assert fake.calls == []


async def test_unsupported_version_without_legacy_is_an_error() -> None:
    fake = FakeMcp()

    def handle(
        path: str, headers: dict[str, str], body: bytes
    ) -> tuple[int, dict[str, str], bytes]:
        request_id = json.loads(body)["id"]
        error = {
            "code": -32022,
            "message": "Unsupported protocol version",
            "data": {"supported": ["2027-01-01"], "requested": MODERN},
        }
        payload = {"jsonrpc": "2.0", "id": request_id, "error": error}
        return 400, {"content-type": "application/json"}, json.dumps(payload).encode()

    fake.handle = handle  # type: ignore[method-assign]
    with pytest.raises(McpError, match="unsupported_version"):
        await _client(fake).list_tools()


async def test_redirects_and_private_addresses_are_refused() -> None:
    fake = FakeMcp()
    fake.handle = lambda path, headers, body: (307, {"location": "http://10.0.0.1/"}, b"")  # type: ignore[method-assign]
    with pytest.raises(McpError, match="redirect_refused"):
        await _client(fake).list_tools()

    async def private(host: str, port: int) -> list[str]:
        return ["10.1.2.3"]

    guard = NetGuard(OutboundPolicy(), resolver=private, transport=FakeMcp().transport())
    with pytest.raises(McpError, match="blocked_address"):
        await McpClient(guard, "https://mcp.example.test/mcp").list_tools()


def test_sse_parsing_skips_other_messages() -> None:
    body = (
        b'data: {"jsonrpc":"2.0","method":"notifications/progress","params":{}}\n\n'
        b'data: {"jsonrpc":"2.0","id":9,"result":{"other":true}}\n\n'
        b"data: not json\n\n"
        b'data: {"jsonrpc":"2.0",\ndata: "id":3,"result":{"ok":true}}\n\n'
    )
    response = Response("https://x", 200, {"content-type": "text/event-stream"}, body)
    assert _parse_body(response, 3) == {"jsonrpc": "2.0", "id": 3, "result": {"ok": True}}
    assert _parse_body(response, 4) is None


def test_render_drops_media_and_limits_size() -> None:
    result = {
        "content": [
            {"type": "text", "text": INJECTION},
            {"type": "image", "data": "AAAA", "mimeType": "image/png"},
            {"type": "resource_link", "name": "doc", "uri": "https://example.test/doc"},
            {"type": "text", "text": "x" * 20_000},
        ]
    }
    text = _render(result)
    assert "[image omitted]" in text and "AAAA" not in text
    assert "[resource] doc https://example.test/doc" in text
    assert len(text) == 16_000
    assert _render({"content": [], "structuredContent": {"a": 1}}) == '{"a": 1}'
