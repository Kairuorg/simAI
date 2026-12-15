"""second factors: TOTP, recovery codes, passkeys, challenges; session re-auth time

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TZ = sa.DateTime(timezone=True)


def _owner(primary_key: bool = False, nullable: bool = False) -> sa.Column[sa.Uuid]:
    return sa.Column(
        "owner_id",
        sa.Uuid(),
        sa.ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=primary_key,
        nullable=nullable,
    )


def upgrade() -> None:
    op.add_column("sessions", sa.Column("reauth_at", TZ, nullable=True))
    op.create_table(
        "mfa_totp",
        _owner(primary_key=True),
        sa.Column("secret_id", sa.Uuid(), nullable=False),
        sa.Column("confirmed_at", TZ, nullable=True),
        sa.Column("last_step", sa.BigInteger(), nullable=True),
        sa.Column("created_at", TZ, nullable=False),
    )
    op.create_table(
        "mfa_recovery_codes",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _owner(),
        sa.Column("code_digest", sa.String(64), nullable=False, unique=True),
        sa.Column("used_at", TZ, nullable=True),
        sa.Column("created_at", TZ, nullable=False),
    )
    op.create_index("ix_mfa_recovery_codes_owner_id", "mfa_recovery_codes", ["owner_id"])
    op.create_table(
        "webauthn_credentials",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _owner(),
        sa.Column("credential_id", sa.LargeBinary(), nullable=False, unique=True),
        sa.Column("public_key", sa.LargeBinary(), nullable=False),
        sa.Column("sign_count", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("backed_up", sa.Boolean(), nullable=False),
        sa.Column("created_at", TZ, nullable=False),
        sa.Column("last_used_at", TZ, nullable=True),
    )
    op.create_index("ix_webauthn_credentials_owner_id", "webauthn_credentials", ["owner_id"])
    op.create_table(
        "mfa_challenges",
        sa.Column("id", sa.String(64), primary_key=True),
        _owner(nullable=True),
        sa.Column("purpose", sa.String(24), nullable=False),
        sa.Column("challenge", sa.LargeBinary(), nullable=True),
        sa.Column("data", JSONB(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("expires_at", TZ, nullable=False),
        sa.Column("used_at", TZ, nullable=True),
        sa.Column("created_at", TZ, nullable=False),
    )
    op.create_index("ix_mfa_challenges_owner_id", "mfa_challenges", ["owner_id"])
    op.create_table(
        "security_settings",
        _owner(primary_key=True),
        sa.Column("passkey_for_risky_approvals", sa.Boolean(), nullable=False),
        sa.Column("updated_at", TZ, nullable=False),
    )


def downgrade() -> None:
    op.drop_table("security_settings")
    op.drop_table("mfa_challenges")
    op.drop_table("webauthn_credentials")
    op.drop_table("mfa_recovery_codes")
    op.drop_table("mfa_totp")
    op.drop_column("sessions", "reauth_at")
