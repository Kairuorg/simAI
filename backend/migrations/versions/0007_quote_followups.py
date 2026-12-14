"""quote follow-ups: unanswered sent quotes and their drafts (drafts stay in SimAI)

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TZ = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "quote_followups",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("message_id", sa.String(64), nullable=False),
        sa.Column("thread_id", sa.String(64), nullable=False),
        sa.Column("recipient", sa.String(320), nullable=False),
        sa.Column("subject", sa.String(300), nullable=False),
        sa.Column("sent_at", TZ, nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("draft_subject", sa.String(300), nullable=True),
        sa.Column("draft_body", sa.String(4000), nullable=True),
        sa.Column("draft_source", sa.String(16), nullable=True),
        sa.Column("workflow_run_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", TZ, nullable=False),
        sa.Column("updated_at", TZ, nullable=False),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], name="fk_quote_followups_owner_id_users", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_quote_followups"),
        sa.UniqueConstraint(
            "owner_id", "message_id", name="uq_quote_followups_owner_id_message_id"
        ),
    )
    op.create_index(
        "ix_quote_followups_owner_id_status", "quote_followups", ["owner_id", "status"]
    )


def downgrade() -> None:
    op.drop_index("ix_quote_followups_owner_id_status", table_name="quote_followups")
    op.drop_table("quote_followups")
