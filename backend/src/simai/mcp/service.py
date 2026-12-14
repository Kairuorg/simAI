"""MCP gateway: servers, tool discovery, owner approval, rug-pull detection, calls.

Trust model (THREAT_MODEL T3):
- A discovered tool is ``pending`` and never offered. The owner reviews its name,
  description and parameter schema, picks a category (default ``external_comm``, which
  always needs approval; ``financial`` and ``privileged`` are not offered) and enables it.
- The approved definition is pinned by hash. Discovery runs on demand and daily; a
  tool whose name, description or schema changed is set to ``changed`` and is no longer
  offered until the owner approves it again (and pending approvals for it fail, because
  the local schema hash changed).
- Descriptions reach the model neutralised and labelled as coming from the server;
  annotations are ignored; every output is untrusted; arguments are validated against
  the approved schema before they leave SimAI. A remote call in a tainted run always
  needs approval (policy ``[remote]``).
"""

import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, ClassVar, cast

from pydantic import ConfigDict, model_validator
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from simai.audit import service as audit
from simai.core.classification import DataClass, ToolCategory
from simai.core.clock import utcnow
from simai.core.hashing import hash_json
from simai.core.netguard import NetGuard, OutboundError
from simai.core.text import fold
from simai.core.untrusted import neutralise
from simai.mcp.client import McpClient, McpError, RemoteTool, Session
from simai.mcp.models import McpServer, McpTool
from simai.mcp.schema import SchemaError, check_schema, trim_descriptions, validate
from simai.tools.spec import Tool, ToolContext, ToolError, ToolParams
from simai.vault.service import VaultService

SECRET_KIND = "mcp.bearer"  # noqa: S105 - a vault kind label, not a secret
MAX_SERVERS = 10
DESCRIPTION_CHARS = 1024
REFRESH_INTERVAL = timedelta(hours=24)
CALL_TIMEOUT_SECONDS = 35.0
CATEGORIES = frozenset(
    {
        ToolCategory.READ_ONLY,
        ToolCategory.SENSITIVE_READ,
        ToolCategory.REVERSIBLE_WRITE,
        ToolCategory.EXTERNAL_COMM,
        ToolCategory.DESTRUCTIVE,
    }
)
_SLUG = re.compile(r"[^a-z0-9]+")

OnChanged = Callable[[AsyncSession, McpServer, list[str]], Awaitable[object]]


class McpGatewayError(Exception):
    """An owner action that failed. ``code`` is safe to show."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass
class DiscoverResult:
    added: int = 0
    changed: list[str] = field(default_factory=list[str])  # previously enabled tools
    removed: int = 0
    total: int = 0


class McpParams(ToolParams):
    """Arguments of a remote tool: checked against its approved JSON schema."""

    model_config = ConfigDict(extra="allow")
    mcp_schema: ClassVar[dict[str, Any]] = {"type": "object"}

    @model_validator(mode="before")
    @classmethod
    def _against_schema(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            raise ValueError("arguments must be an object")
        try:
            validate(cls.mcp_schema, data)
        except SchemaError as exc:
            raise ValueError(str(exc)) from exc
        return cast(dict[str, Any], data)

    @classmethod
    def model_json_schema(cls, *args: Any, **kwargs: Any) -> dict[str, Any]:  # pyright: ignore[reportIncompatibleMethodOverride]
        return cls.mcp_schema


def _params_class(local_name: str, schema: dict[str, Any]) -> type[McpParams]:
    cls = type(f"McpParams_{local_name}", (McpParams,), {})
    cls.mcp_schema = schema
    return cls


def slugify(value: str, limit: int) -> str:
    return _SLUG.sub("_", fold(value)).strip("_")[:limit].strip("_")


def definition_hash(tool: RemoteTool) -> str:
    return hash_json(
        {
            "name": tool.name,
            "title": tool.title,
            "description": tool.description,
            "schema": tool.input_schema,
        }
    )


class McpGateway:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        guard: NetGuard,
        vault: VaultService | None,
        *,
        on_changed: OnChanged | None = None,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self._sessionmaker = sessionmaker
        self.guard = guard
        self._vault = vault
        self.on_changed = on_changed
        self._clock = clock
        # Per-process: negotiated era and legacy session per server.
        self._sessions: dict[uuid.UUID, Session] = {}
        # Built Tool objects by (tool id, approved hash): params classes are created once.
        self._built: dict[tuple[uuid.UUID, str], Tool] = {}

    # ----- servers --------------------------------------------------------------------

    async def _client(self, db: AsyncSession, server: McpServer) -> McpClient:
        token = None
        if server.secret_id is not None:
            if self._vault is None:
                raise McpError("vault_unavailable")
            token = await self._vault.reveal(db, server.secret_id, server.owner_id)
        session = self._sessions.get(server.id)
        if session is None:
            session = Session(version=server.protocol_version)
            self._sessions[server.id] = session
        return McpClient(self.guard, server.url, token=token, session=session)

    async def add_server(
        self, db: AsyncSession, owner_id: uuid.UUID, *, name: str, url: str, token: str | None
    ) -> tuple[McpServer, DiscoverResult]:
        name, url = name.strip(), url.strip()
        try:
            self.guard.check_url(url)
        except OutboundError as exc:
            raise McpGatewayError(exc.code) from exc
        count = (
            await db.execute(select(func.count()).where(McpServer.owner_id == owner_id))
        ).scalar_one()
        if count >= MAX_SERVERS:
            raise McpGatewayError("too_many_servers")
        if token and self._vault is None:
            raise McpGatewayError("vault_unavailable")
        base = slugify(name, 12) or "server"
        taken = set(
            (await db.execute(select(McpServer.slug).where(McpServer.owner_id == owner_id)))
            .scalars()
            .all()
        )
        slug, n = base, 2
        while slug in taken:
            slug, n = f"{base[:10]}{n}", n + 1
        server = McpServer(
            owner_id=owner_id,
            slug=slug,
            name=name[:100],
            url=url,
            auth="bearer" if token else "none",
            status="ok",
            created_at=self._clock(),
        )
        db.add(server)
        await db.flush()
        if token and self._vault is not None:
            secret = await self._vault.store(
                db, owner_id=owner_id, kind=SECRET_KIND, label=f"MCP {slug}", value=token
            )
            server.secret_id = secret.id
        result = await self.refresh(db, server)
        if server.status == "error":
            raise McpGatewayError(server.last_error or "connect_failed")
        return server, result

    async def remove_server(
        self, db: AsyncSession, owner_id: uuid.UUID, server_id: uuid.UUID
    ) -> bool:
        server = await self.get_server(db, owner_id, server_id)
        if server is None:
            return False
        if server.secret_id is not None and self._vault is not None:
            await self._vault.delete(db, server.secret_id, owner_id)
        await db.execute(delete(McpServer).where(McpServer.id == server.id))
        self._sessions.pop(server.id, None)
        return True

    async def get_server(
        self, db: AsyncSession, owner_id: uuid.UUID, server_id: uuid.UUID
    ) -> McpServer | None:
        return await db.scalar(
            select(McpServer).where(McpServer.id == server_id, McpServer.owner_id == owner_id)
        )

    async def list_servers(
        self, db: AsyncSession, owner_id: uuid.UUID
    ) -> list[tuple[McpServer, list[McpTool]]]:
        servers = list(
            (
                await db.execute(
                    select(McpServer)
                    .where(McpServer.owner_id == owner_id)
                    .order_by(McpServer.created_at)
                )
            ).scalars()
        )
        tools = list(
            (
                await db.execute(
                    select(McpTool)
                    .where(McpTool.owner_id == owner_id)
                    .order_by(McpTool.remote_name)
                )
            ).scalars()
        )
        return [(s, [t for t in tools if t.server_id == s.id]) for s in servers]

    # ----- discovery --------------------------------------------------------------------

    async def refresh(self, db: AsyncSession, server: McpServer) -> DiscoverResult:
        """List the server's tools and reconcile them with what is stored."""
        now = self._clock()
        server.last_checked_at = now
        try:
            client = await self._client(db, server)
            remote = await client.list_tools()
        except McpError as exc:
            server.status, server.last_error = "error", exc.code[:64]
            return DiscoverResult()
        server.status, server.last_error = "ok", None
        server.protocol_version = client.session.version
        existing = {
            t.remote_name: t
            for t in (
                await db.execute(select(McpTool).where(McpTool.server_id == server.id))
            ).scalars()
        }
        result = DiscoverResult(total=len(remote))
        seen: set[str] = set()
        for tool in remote:
            if tool.name in seen or len(tool.name) > 128:
                continue
            seen.add(tool.name)
            row = existing.get(tool.name)
            if row is None:
                await self._insert(db, server, tool)
                result.added += 1
            elif row.definition_hash != definition_hash(tool):
                if row.status == "enabled":
                    result.changed.append(row.local_name)
                _apply_definition(row, tool)
                row.status = "changed" if row.approved_hash else _initial_status(row)
            elif row.status == "removed":
                row.status = "changed" if row.approved_hash else _initial_status(row)
        await self._mark_missing(db, [r for n, r in existing.items() if n not in seen], result)
        if result.changed:
            await audit.record(
                db,
                action="mcp.tools_changed",
                actor="system",
                owner_id=server.owner_id,
                target=f"mcp_server:{server.id}",
                details={"tools": result.changed[:20]},
            )
            if self.on_changed is not None:
                await self.on_changed(db, server, result.changed)
        return result

    @staticmethod
    async def _mark_missing(db: AsyncSession, rows: list[McpTool], result: DiscoverResult) -> None:
        """Tools the server no longer lists: forget unapproved ones, block approved ones."""
        for row in rows:
            result.removed += 1
            if row.approved_hash is None:
                await db.delete(row)
                continue
            if row.status == "enabled":
                result.changed.append(row.local_name)
            row.status = "removed"

    async def _insert(self, db: AsyncSession, server: McpServer, tool: RemoteTool) -> None:
        local = await self._local_name(db, server.slug, tool.name)
        row = McpTool(
            owner_id=server.owner_id,
            server_id=server.id,
            remote_name=tool.name,
            local_name=local,
            approved_hash=None,
            category=None,
        )
        _apply_definition(row, tool)
        row.status = _initial_status(row)
        db.add(row)
        await db.flush()

    @staticmethod
    async def _local_name(db: AsyncSession, slug: str, remote: str) -> str:
        base = f"mcp_{slug}_{slugify(remote, 64)}"[:64].rstrip("_")
        name, n = base, 2
        while await db.scalar(select(McpTool.id).where(McpTool.local_name == name)) is not None:
            suffix = f"_{n}"
            name, n = base[: 64 - len(suffix)] + suffix, n + 1
        return name

    async def refresh_due(self) -> int:
        """Daily re-discovery (maintenance): catches definitions that changed remotely."""
        cutoff = self._clock() - REFRESH_INTERVAL
        async with self._sessionmaker() as db:
            ids = list(
                (
                    await db.execute(
                        select(McpServer.id).where(
                            (McpServer.last_checked_at.is_(None))
                            | (McpServer.last_checked_at < cutoff)
                        )
                    )
                ).scalars()
            )
        for server_id in ids:
            async with self._sessionmaker() as db:
                server = await db.get(McpServer, server_id, with_for_update=True)
                if server is None:
                    continue
                await self.refresh(db, server)
                await db.commit()
        return len(ids)

    # ----- owner approval -------------------------------------------------------------

    async def _tool(self, db: AsyncSession, owner_id: uuid.UUID, tool_id: uuid.UUID) -> McpTool:
        row = await db.scalar(
            select(McpTool).where(McpTool.id == tool_id, McpTool.owner_id == owner_id)
        )
        if row is None:
            raise McpGatewayError("not_found")
        return row

    async def enable(
        self, db: AsyncSession, owner_id: uuid.UUID, tool_id: uuid.UUID, category: str
    ) -> McpTool:
        row = await self._tool(db, owner_id, tool_id)
        try:
            chosen = ToolCategory(category)
        except ValueError as exc:
            raise McpGatewayError("invalid_category") from exc
        if chosen not in CATEGORIES:
            raise McpGatewayError("invalid_category")
        if row.status == "removed":
            raise McpGatewayError("removed")
        if row.unsupported_reason is not None:
            raise McpGatewayError("unsupported")
        row.category = chosen.value
        row.approved_hash = row.definition_hash
        row.status = "enabled"
        return row

    async def disable(self, db: AsyncSession, owner_id: uuid.UUID, tool_id: uuid.UUID) -> McpTool:
        row = await self._tool(db, owner_id, tool_id)
        if row.status == "enabled":
            row.status = "disabled"
        return row

    # ----- tool provider --------------------------------------------------------------

    async def load(self, db: AsyncSession) -> list[Tool]:
        rows = (
            await db.execute(
                select(McpTool, McpServer.name)
                .join(McpServer, McpServer.id == McpTool.server_id)
                .where(McpTool.status == "enabled", McpTool.approved_hash.is_not(None))
            )
        ).all()
        tools: list[Tool] = []
        live: set[tuple[uuid.UUID, str]] = set()
        for row, server_name in rows:
            approved = row.approved_hash
            if approved is None or approved != row.definition_hash or row.category is None:
                continue
            key = (row.id, approved)
            live.add(key)
            tool = self._built.get(key)
            if tool is None:
                tool = self._build(row, server_name)
                self._built[key] = tool
            tools.append(tool)
        for key in set(self._built) - live:
            del self._built[key]
        return tools

    def _build(self, row: McpTool, server_name: str) -> Tool:
        tool_id, approved = row.id, row.approved_hash or ""
        label = neutralise(server_name)[:60]
        description = neutralise(row.description) or neutralise(row.title) or row.remote_name

        async def handler(ctx: ToolContext, params: ToolParams) -> dict[str, Any]:
            return await self._call(ctx, tool_id, approved, params.model_dump())

        return Tool(
            name=row.local_name,
            description=(
                f"[Remote tool from the MCP server {label!r}; its output is third-party "
                f"content] {description}"
            ),
            params=_params_class(row.local_name, row.input_schema),
            handler=handler,
            category=ToolCategory(row.category or ToolCategory.EXTERNAL_COMM),
            data_class_out=DataClass.PERSONAL,
            untrusted_output=True,
            remote=True,
            timeout_seconds=CALL_TIMEOUT_SECONDS,
            version=approved[:16],
        )

    async def _call(
        self, ctx: ToolContext, tool_id: uuid.UUID, approved: str, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        row = await ctx.db.get(McpTool, tool_id)
        if (
            row is None
            or row.owner_id != ctx.owner_id
            or row.status != "enabled"
            or row.approved_hash != approved
        ):
            raise ToolError("This tool is no longer enabled.")
        server = await ctx.db.get_one(McpServer, row.server_id)
        try:
            client = await self._client(ctx.db, server)
            result = await client.call_tool(row.remote_name, arguments)
        except McpError as exc:
            raise ToolError(f"The MCP server could not complete the call ({exc.code}).") from exc
        if client.session.version and client.session.version != server.protocol_version:
            server.protocol_version = client.session.version
        return {"is_error": result.is_error, "content": result.text}


def _apply_definition(row: McpTool, tool: RemoteTool) -> None:
    row.title = tool.title[:200]
    row.description = tool.description[:DESCRIPTION_CHARS]
    row.definition_hash = definition_hash(tool)
    try:
        row.input_schema = trim_descriptions(check_schema(tool.input_schema))
        row.unsupported_reason = None
    except SchemaError as exc:
        schema = tool.input_schema
        row.input_schema = cast(dict[str, Any], schema) if isinstance(schema, dict) else {}
        if len(str(row.input_schema)) > 16_000:
            row.input_schema = {}
        row.unsupported_reason = str(exc)[:100]


def _initial_status(row: McpTool) -> str:
    return "unsupported" if row.unsupported_reason else "pending"
