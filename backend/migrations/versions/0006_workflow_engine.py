"""workflow engine: step state, history and approval expiry on workflow_runs

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-14
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TZ = sa.DateTime(timezone=True)
JSONB = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    op.alter_column(
        "workflow_runs", "status", type_=sa.String(20), existing_type=sa.String(16)
    )
    op.add_column(
        "workflow_runs", sa.Column("version", sa.Integer(), server_default="1", nullable=False)
    )
    op.add_column(
        "workflow_runs", sa.Column("step", sa.Integer(), server_default="0", nullable=False)
    )
    op.add_column(
        "workflow_runs",
        sa.Column("history", JSONB, server_default=sa.text("'[]'::jsonb"), nullable=False),
    )
    op.add_column("workflow_runs", sa.Column("expires_at", TZ, nullable=True))
    # Phase 5 briefings: delivered → completed; a summary still being written waits for
    # its model run (step 1 of the briefing definition).
    op.execute("UPDATE workflow_runs SET status = 'completed', step = 3 WHERE status = 'delivered'")
    op.execute(
        "UPDATE workflow_runs SET status = 'awaiting_model', step = 1 "
        "WHERE status = 'summarizing'"
    )
    op.create_index(
        "ix_workflow_runs_status_expires_at", "workflow_runs", ["status", "expires_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_workflow_runs_status_expires_at", table_name="workflow_runs")
    op.execute("UPDATE workflow_runs SET status = 'delivered' WHERE status = 'completed'")
    op.execute(
        "UPDATE workflow_runs SET status = 'summarizing' "
        "WHERE status NOT IN ('delivered', 'summarizing')"
    )
    op.drop_column("workflow_runs", "expires_at")
    op.drop_column("workflow_runs", "history")
    op.drop_column("workflow_runs", "step")
    op.drop_column("workflow_runs", "version")
    op.alter_column(
        "workflow_runs", "status", type_=sa.String(16), existing_type=sa.String(20)
    )
