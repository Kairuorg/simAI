"""Minimal MCP client over Streamable HTTP: ``tools/list`` and ``tools/call`` only.

Modern servers (revision 2026-07-28) are stateless: every POST carries the protocol
version, client info and capabilities in ``params._meta`` plus the ``MCP-Protocol-Version``,
``Mcp-Method`` and ``Mcp-Name`` headers. Older servers (2025-03-26 … 2025-11-25) need the
``initialize`` handshake and an ``Mcp-Session-Id``. The client tries the modern form
first; a 400/404/405 whose body is not a modern MCP error means a legacy server
(the spec's backward-compatibility procedure). The era is remembered by the caller.

SimAI declares no client capabilities (no sampling, elicitation or roots), so a server
may never ask it to run a model or show a form. Every request goes through the SSRF
guard with redirects disabled.
"""

import base64
import contextlib
import itertools
import json
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any, cast

from simai.core.netguard import NetGuard, OutboundError, Response

MODERN = "2026-07-28"
LEGACY = ("2025-11-25", "2025-06-18", "2025-03-26")
MODERN_ERRORS = frozenset({-32020, -32021, -32022})
CLIENT_INFO = {"name": "SimAI", "version": "0.1"}
MAX_TOOLS = 200
MAX_PAGES = 10
MAX_INPUT_ROUNDS = 3
MAX_TEXT_CHARS = 16_000


class McpError(Exception):
    """A failed MCP exchange. ``code`` is safe to store and show."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


@dataclass(frozen=True, slots=True)
class RemoteTool:
    name: str
    title: str
    description: str
    input_schema: Any


@dataclass(frozen=True, slots=True)
class CallResult:
    text: str
    is_error: bool


@dataclass
class Session:
    """What a server needs on every request: its era and (legacy) session."""

    version: str | None = None  # None: not known yet
    session_id: str | None = None
    ids: Iterator[int] = field(default_factory=lambda: itertools.count(1))

    @property
    def legacy(self) -> bool:
        return self.version is not None and self.version != MODERN


@dataclass(frozen=True, slots=True)
class _Reply:
    status: int
    headers: Mapping[str, str]
    message: dict[str, Any] | None  # the JSON-RPC response for our id, if any


def _parse_body(response: Response, request_id: int | None) -> dict[str, Any] | None:
    """The JSON-RPC response with ``request_id`` from a JSON or SSE body."""
    if not response.content:
        return None
    if response.media_type == "text/event-stream":
        candidates: list[Any] = []
        data: list[str] = []
        text = response.content.decode("utf-8", errors="replace")
        for line in [*text.splitlines(), ""]:
            if line.startswith("data:"):
                data.append(line[5:].removeprefix(" "))
            elif not line and data:
                with contextlib.suppress(ValueError):
                    candidates.append(json.loads("\n".join(data)))
                data = []
    else:
        try:
            candidates = [json.loads(response.content)]
        except ValueError:
            return None
    for item in candidates:
        if isinstance(item, dict) and "method" not in item:
            message = cast(dict[str, Any], item)
            if request_id is None or message.get("id") == request_id:
                return message
    return None


def _error_code(message: dict[str, Any] | None) -> int | None:
    error = message.get("error") if message else None
    if isinstance(error, dict):
        code = cast(dict[str, Any], error).get("code")
        return code if isinstance(code, int) else None
    return None


class McpClient:
    def __init__(
        self,
        guard: NetGuard,
        url: str,
        *,
        token: str | None = None,
        session: Session | None = None,
    ) -> None:
        self._guard = guard
        self._url = url
        self._token = token
        self.session = session or Session()

    # ----- transport ----------------------------------------------------------------

    async def _post(
        self, payload: dict[str, Any], headers: dict[str, str], request_id: int | None
    ) -> _Reply:
        base = {
            "content-type": "application/json",
            "accept": "application/json, text/event-stream",
        }
        if self._token:
            base["authorization"] = f"Bearer {self._token}"
        try:
            response = await self._guard.fetch(
                "POST",
                self._url,
                headers={**base, **headers},
                content=json.dumps(payload).encode(),
                follow_redirects=False,
            )
        except OutboundError as exc:
            raise McpError(exc.code) from exc
        if 300 <= response.status < 400:
            raise McpError("redirect_refused")
        if response.status in {401, 403}:
            raise McpError("unauthorized")
        return _Reply(response.status, response.headers, _parse_body(response, request_id))

    # ----- requests -------------------------------------------------------------------

    async def request(self, method: str, params: dict[str, Any], name: str | None = None) -> Any:
        """One JSON-RPC request; returns its ``result``. Negotiates the era on first use."""
        if self.session.legacy:
            return await self._legacy_request(method, params, retry=True)
        reply = await self._modern(method, params, name, MODERN)
        code = _error_code(reply.message)
        if code == -32022:
            supported = _supported(reply.message)
            if MODERN not in supported and any(v in LEGACY for v in supported):
                return await self._go_legacy(method, params)
            raise McpError("unsupported_version", ",".join(supported)[:60])
        unknown_era = self.session.version != MODERN
        if unknown_era and reply.status in {400, 404, 405} and code not in MODERN_ERRORS:
            return await self._go_legacy(method, params)
        self.session.version = MODERN
        return _result(reply)

    async def _modern(
        self, method: str, params: dict[str, Any], name: str | None, version: str
    ) -> _Reply:
        request_id = next(self.session.ids)
        meta = {
            "io.modelcontextprotocol/protocolVersion": version,
            "io.modelcontextprotocol/clientCapabilities": {},
            "io.modelcontextprotocol/clientInfo": CLIENT_INFO,
        }
        headers = {"mcp-protocol-version": version, "mcp-method": method}
        if name is not None:
            headers["mcp-name"] = _header_value(name)
        payload = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
            "params": {**params, "_meta": meta},
        }
        return await self._post(payload, headers, request_id)

    async def _go_legacy(self, method: str, params: dict[str, Any]) -> Any:
        await self._initialize()
        return await self._legacy_request(method, params, retry=False)

    async def _initialize(self) -> None:
        request_id = next(self.session.ids)
        payload = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": "initialize",
            "params": {
                "protocolVersion": LEGACY[0],
                "capabilities": {},
                "clientInfo": CLIENT_INFO,
            },
        }
        reply = await self._post(payload, {}, request_id)
        result = _result(reply)
        info = cast(dict[str, Any], result) if isinstance(result, dict) else {}
        version: Any = info.get("protocolVersion")
        if version not in LEGACY:
            raise McpError("unsupported_version", str(version)[:40])
        self.session.version = str(version)
        self.session.session_id = reply.headers.get("mcp-session-id") or None
        await self._post(
            {"jsonrpc": "2.0", "method": "notifications/initialized"}, self._legacy_headers(), None
        )

    def _legacy_headers(self) -> dict[str, str]:
        headers = {"mcp-protocol-version": self.session.version or LEGACY[0]}
        if self.session.session_id:
            headers["mcp-session-id"] = self.session.session_id
        return headers

    async def _legacy_request(self, method: str, params: dict[str, Any], *, retry: bool) -> Any:
        request_id = next(self.session.ids)
        payload = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
        reply = await self._post(payload, self._legacy_headers(), request_id)
        if reply.status == 404 and self.session.session_id and retry:
            # Session expired: start a new one once.
            self.session.session_id = None
            await self._initialize()
            return await self._legacy_request(method, params, retry=False)
        return _result(reply)

    # ----- tools ----------------------------------------------------------------------

    async def list_tools(self) -> list[RemoteTool]:
        tools: list[RemoteTool] = []
        cursor: str | None = None
        for _ in range(MAX_PAGES):
            result = await self.request("tools/list", {"cursor": cursor} if cursor else {})
            if not isinstance(result, dict):
                raise McpError("bad_response", "tools/list")
            page = cast(dict[str, Any], result)
            for raw in cast(list[Any], page.get("tools") or []):
                if not isinstance(raw, dict):
                    continue
                item = cast(dict[str, Any], raw)
                name = item.get("name")
                if not isinstance(name, str) or not name:
                    continue
                tools.append(
                    RemoteTool(
                        name=name,
                        title=str(item.get("title") or ""),
                        description=str(item.get("description") or ""),
                        input_schema=item.get("inputSchema"),
                    )
                )
                if len(tools) >= MAX_TOOLS:
                    return tools
            next_cursor = page.get("nextCursor")
            if not isinstance(next_cursor, str) or not next_cursor:
                return tools
            cursor = next_cursor
        return tools

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> CallResult:
        params: dict[str, Any] = {"name": name, "arguments": arguments}
        for _ in range(MAX_INPUT_ROUNDS):
            result = await self.request("tools/call", params, name=name)
            if not isinstance(result, dict):
                raise McpError("bad_response", "tools/call")
            body = cast(dict[str, Any], result)
            kind = body.get("resultType", "complete")
            if kind == "complete":
                return CallResult(_render(body), bool(body.get("isError")))
            if kind != "input_required":
                raise McpError("bad_response", f"resultType {str(kind)[:30]}")
            if body.get("inputRequests"):
                # SimAI declared no sampling/elicitation/roots: it never answers these.
                raise McpError("input_required")
            params = {**params, "requestState": body.get("requestState")}
        raise McpError("input_required")


def _supported(message: dict[str, Any] | None) -> list[str]:
    error = cast(dict[str, Any], (message or {}).get("error") or {})
    data = error.get("data")
    supported = cast(dict[str, Any], data).get("supported") if isinstance(data, dict) else None
    return [str(v) for v in cast(list[Any], supported)] if isinstance(supported, list) else []


def _result(reply: _Reply) -> Any:
    message = reply.message
    if message is None:
        raise McpError("bad_response", f"HTTP {reply.status}")
    if "error" in message:
        error = cast(dict[str, Any], message.get("error") or {})
        raise McpError("server_error", str(error.get("code", ""))[:12])
    if reply.status >= 400:
        raise McpError("bad_response", f"HTTP {reply.status}")
    return message.get("result")


def _header_value(value: str) -> str:
    """Plain ASCII as-is; anything else in the spec's base64 form."""
    if value.isascii() and value.isprintable() and not value.startswith("=?"):
        return value
    return f"=?base64?{base64.b64encode(value.encode()).decode()}?="


def _render(result: dict[str, Any]) -> str:
    """Tool result → text for the model. Images and audio are dropped (not supported)."""
    parts: list[str] = []
    for raw in cast(list[Any], result.get("content") or []):
        if not isinstance(raw, dict):
            continue
        block = cast(dict[str, Any], raw)
        kind = block.get("type")
        if kind == "text":
            parts.append(str(block.get("text", "")))
        elif kind == "resource_link":
            parts.append(f"[resource] {block.get('name', '')} {block.get('uri', '')}".strip())
        elif kind == "resource":
            resource = cast(dict[str, Any], block.get("resource") or {})
            if isinstance(resource.get("text"), str):
                parts.append(str(resource["text"]))
        elif kind in {"image", "audio"}:
            parts.append(f"[{kind} omitted]")
    if not parts and "structuredContent" in result:
        parts.append(json.dumps(result["structuredContent"], ensure_ascii=False))
    text = "\n".join(p for p in parts if p)
    return text[:MAX_TEXT_CHARS]
