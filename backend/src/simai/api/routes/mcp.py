"""Remote MCP servers: add (discovered through the SSRF guard), review and enable tools."""

import uuid
from typing import Any

from fastapi import APIRouter, Response, status
from pydantic import BaseModel, Field

from simai.api.deps import DbDep, RuntimeDep, SessionDep, api_error
from simai.audit import service as audit
from simai.mcp.models import McpServer, McpTool
from simai.mcp.service import CATEGORIES, McpGatewayError

router = APIRouter(prefix="/api/mcp", tags=["mcp"])

MESSAGES = {
    "invalid_url": "Not a valid server URL",
    "scheme_not_allowed": "Only https server URLs are allowed",
    "blocked_address": "This address is not reachable from SimAI (private or local network)",
    "dns_failed": "The host name could not be resolved",
    "timeout": "The server did not answer in time",
    "connect_failed": "The server could not be reached",
    "too_large": "The server's answer is too large",
    "redirect_refused": "The server redirected; use its final URL",
    "unauthorized": "The server refused the token",
    "unsupported_version": "The server speaks an unsupported MCP version",
    "bad_response": "The server did not answer like an MCP server",
    "server_error": "The server returned an error",
    "too_many_servers": "Server limit reached",
    "vault_unavailable": "Storing a token needs the master key (vault)",
    "invalid_category": "This category cannot be chosen for a remote tool",
    "unsupported": "This tool's parameters use JSON Schema features SimAI does not support",
    "removed": "The server no longer offers this tool",
    "not_found": "Not found",
}


class ServerIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    url: str = Field(min_length=8, max_length=2048)
    token: str | None = Field(default=None, max_length=4096)


class EnableIn(BaseModel):
    category: str = Field(max_length=24)


def _error(exc: McpGatewayError) -> Exception:
    code = exc.code if exc.code in MESSAGES else "connect_failed"
    return api_error(404 if code == "not_found" else 422, code, MESSAGES[code])


def tool_out(tool: McpTool) -> dict[str, Any]:
    return {
        "id": str(tool.id),
        "name": tool.remote_name,
        "local_name": tool.local_name,
        "title": tool.title,
        "description": tool.description,
        "input_schema": tool.input_schema,
        "status": tool.status,
        "category": tool.category,
        "unsupported_reason": tool.unsupported_reason,
    }


def server_out(server: McpServer, tools: list[McpTool]) -> dict[str, Any]:
    # The token never leaves the vault; only whether one is set.
    return {
        "id": str(server.id),
        "name": server.name,
        "url": server.url,
        "auth": server.auth,
        "protocol_version": server.protocol_version,
        "status": server.status,
        "last_error": server.last_error,
        "last_checked_at": server.last_checked_at.isoformat() if server.last_checked_at else None,
        "tools": [tool_out(t) for t in tools],
    }


async def _one(runtime: RuntimeDep, db: DbDep, owner_id: uuid.UUID, server_id: uuid.UUID) -> Any:
    for server, tools in await runtime.mcp.list_servers(db, owner_id):
        if server.id == server_id:
            return server_out(server, tools)
    raise api_error(404, "not_found", "Server not found")


@router.get("/servers")
async def list_servers(current: SessionDep, db: DbDep, runtime: RuntimeDep) -> dict[str, Any]:
    rows = await runtime.mcp.list_servers(db, current.user.id)
    return {
        "servers": [server_out(s, t) for s, t in rows],
        "categories": sorted(c.value for c in CATEGORIES),
    }


@router.post("/servers", status_code=status.HTTP_201_CREATED)
async def add_server(
    body: ServerIn, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> dict[str, Any]:
    try:
        server, result = await runtime.mcp.add_server(
            db, current.user.id, name=body.name, url=body.url, token=body.token or None
        )
    except McpGatewayError as exc:
        await db.rollback()
        raise _error(exc) from exc
    await audit.record(
        db,
        action="mcp.server_added",
        actor="user",
        owner_id=current.user.id,
        target=f"mcp_server:{server.id}",
        details={"tools": result.total, "auth": server.auth, "version": server.protocol_version},
    )
    await db.commit()
    return await _one(runtime, db, current.user.id, server.id)


@router.post("/servers/{server_id}/refresh")
async def refresh_server(
    server_id: uuid.UUID, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> dict[str, Any]:
    server = await runtime.mcp.get_server(db, current.user.id, server_id)
    if server is None:
        raise api_error(404, "not_found", "Server not found")
    await runtime.mcp.refresh(db, server)
    await db.commit()
    return await _one(runtime, db, current.user.id, server_id)


@router.delete("/servers/{server_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_server(
    server_id: uuid.UUID, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> Response:
    if not await runtime.mcp.remove_server(db, current.user.id, server_id):
        raise api_error(404, "not_found", "Server not found")
    await audit.record(
        db,
        action="mcp.server_removed",
        actor="user",
        owner_id=current.user.id,
        target=f"mcp_server:{server_id}",
        details={},
    )
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/tools/{tool_id}/enable")
async def enable_tool(
    tool_id: uuid.UUID, body: EnableIn, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> dict[str, Any]:
    try:
        tool = await runtime.mcp.enable(db, current.user.id, tool_id, body.category)
    except McpGatewayError as exc:
        raise _error(exc) from exc
    await audit.record(
        db,
        action="mcp.tool_enabled",
        actor="user",
        owner_id=current.user.id,
        target=tool.local_name,
        details={"category": tool.category, "definition": tool.definition_hash[:16]},
    )
    await db.commit()
    return tool_out(tool)


@router.post("/tools/{tool_id}/disable")
async def disable_tool(
    tool_id: uuid.UUID, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> dict[str, Any]:
    try:
        tool = await runtime.mcp.disable(db, current.user.id, tool_id)
    except McpGatewayError as exc:
        raise _error(exc) from exc
    await audit.record(
        db,
        action="mcp.tool_disabled",
        actor="user",
        owner_id=current.user.id,
        target=tool.local_name,
        details={},
    )
    await db.commit()
    return tool_out(tool)
