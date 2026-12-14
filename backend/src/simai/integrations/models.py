"""Integration persistence. Owned exclusively by the integrations module.

Tokens are never stored here: ``secret_id`` points to an encrypted vault secret.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from simai.core.clock import utcnow
from simai.core.db import Base
from simai.core.ids import uuid7


class Integration(Base):
    __tablename__ = "integrations"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    provider: Mapped[str] = mapped_column(String(32))
    # Shown to the owner only (e.g. the Google account e-mail); never written to the audit log.
    account_label: Mapped[str] = mapped_column(String(320))
    scopes: Mapped[list[Any]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(16))  # active | needs_reauth
    # FK by table name: the vault module owns ``secrets``.
    secret_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("secrets.id", ondelete="SET NULL")
    )
    access_expires_at: Mapped[datetime | None]
    last_health_at: Mapped[datetime | None]
    last_error: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)

    __table_args__ = (
        UniqueConstraint("owner_id", "provider", name="uq_integrations_owner_id_provider"),
    )


class OAuthState(Base):
    """A pending browser authorization: single use, short-lived, bound to its owner."""

    __tablename__ = "oauth_states"

    # SHA-256 of the state value; the value itself only travels through the browser.
    state_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    provider: Mapped[str] = mapped_column(String(32))
    # PKCE verifier: useless without the authorization code, deleted on use or expiry.
    code_verifier: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    expires_at: Mapped[datetime]
