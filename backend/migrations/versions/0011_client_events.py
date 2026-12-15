"""client_events: account-wide companion stream; errors-seen marker on the profile

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TZ = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "client_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("type", sa.String(48), nullable=False),
        sa.Column("data", JSONB, nullable=False),
        sa.Column("occurred_at", TZ, nullable=False),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], name="fk_client_events_owner_id_users", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_client_events"),
    )
    op.create_index("ix_client_events_owner_id_id", "client_events", ["owner_id", "id"])
    op.create_index("ix_client_events_occurred_at", "client_events", ["occurred_at"])
    op.add_column("assistant_profiles", sa.Column("companion_errors_seen_at", TZ, nullable=True))


def downgrade() -> None:
    op.drop_column("assistant_profiles", "companion_errors_seen_at")
    op.drop_index("ix_client_events_occurred_at", table_name="client_events")
    op.drop_index("ix_client_events_owner_id_id", table_name="client_events")
    op.drop_table("client_events")
