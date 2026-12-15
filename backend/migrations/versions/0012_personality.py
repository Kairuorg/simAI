"""personality and character settings on the assistant profile (Companion C1)

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for column in ("personality", "character"):
        op.add_column(
            "assistant_profiles",
            sa.Column(column, JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False),
        )


def downgrade() -> None:
    op.drop_column("assistant_profiles", "character")
    op.drop_column("assistant_profiles", "personality")
