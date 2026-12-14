"""Remote MCP servers and their tools. Owned exclusively by the mcp module."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from simai.core.clock import utcnow
from simai.core.db import Base
from simai.core.ids import uuid7


class McpServer(Base):
    __tablename__ = "mcp_servers"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    slug: Mapped[str] = mapped_column(String(16))  # part of local tool names
    name: Mapped[str] = mapped_column(String(100))
    url: Mapped[str] = mapped_column(String(2048))
    auth: Mapped[str] = mapped_column(String(8))  # none | bearer
    secret_id: Mapped[uuid.UUID | None]  # bearer token in the vault
    protocol_version: Mapped[str | None] = mapped_column(String(16))  # negotiated era
    status: Mapped[str] = mapped_column(String(16), default="ok")  # ok | error
    last_error: Mapped[str | None] = mapped_column(String(64))
    last_checked_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    __table_args__ = (UniqueConstraint("owner_id", "slug", name="uq_mcp_servers_owner_id_slug"),)


class McpTool(Base):
    """A remote tool. Offered to the model only while ``status == "enabled"`` and the
    definition still hashes to what the owner approved (rug-pull protection)."""

    __tablename__ = "mcp_tools"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    server_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("mcp_servers.id", ondelete="CASCADE"), index=True
    )
    remote_name: Mapped[str] = mapped_column(String(128))
    local_name: Mapped[str] = mapped_column(String(64), unique=True)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(String(1024))
    input_schema: Mapped[dict[str, Any]] = mapped_column(JSONB)
    definition_hash: Mapped[str] = mapped_column(String(64))
    approved_hash: Mapped[str | None] = mapped_column(String(64))
    # pending | enabled | disabled | changed | unsupported | removed
    status: Mapped[str] = mapped_column(String(16))
    category: Mapped[str | None] = mapped_column(String(24))
    unsupported_reason: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)

    __table_args__ = (
        UniqueConstraint("server_id", "remote_name", name="uq_mcp_tools_server_id_remote_name"),
    )
