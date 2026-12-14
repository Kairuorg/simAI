"""integrations: OAuth integrations, pending authorizations, workflow runs

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-14
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TZ = sa.DateTime(timezone=True)
JSONB = postgresql.JSONB(astext_type=sa.Text())


def _owner_fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["owner_id"], ["users.id"], name=f"fk_{table}_owner_id_users", ondelete="CASCADE"
    )


def upgrade() -> None:
    op.create_table(
        "integrations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("account_label", sa.String(320), nullable=False),
        sa.Column("scopes", JSONB, nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("secret_id", sa.Uuid(), nullable=True),
        sa.Column("access_expires_at", TZ, nullable=True),
        sa.Column("last_health_at", TZ, nullable=True),
        sa.Column("last_error", sa.String(200), nullable=True),
        sa.Column("created_at", TZ, nullable=False),
        sa.Column("updated_at", TZ, nullable=False),
        _owner_fk("integrations"),
        sa.ForeignKeyConstraint(
            ["secret_id"],
            ["secrets.id"],
            name="fk_integrations_secret_id_secrets",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_integrations"),
        sa.UniqueConstraint("owner_id", "provider", name="uq_integrations_owner_id_provider"),
    )

    op.create_table(
        "oauth_states",
        sa.Column("state_hash", sa.String(64), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("code_verifier", sa.String(128), nullable=False),
        sa.Column("created_at", TZ, nullable=False),
        sa.Column("expires_at", TZ, nullable=False),
        _owner_fk("oauth_states"),
        sa.PrimaryKeyConstraint("state_hash", name="pk_oauth_states"),
    )
    op.create_index("ix_oauth_states_owner_id", "oauth_states", ["owner_id"])

    op.create_table(
        "workflow_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("workflow", sa.String(48), nullable=False),
        sa.Column("dedupe_key", sa.String(200), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=True),
        sa.Column("data", JSONB, nullable=False),
        sa.Column("result", JSONB, nullable=False),
        sa.Column("created_at", TZ, nullable=False),
        sa.Column("finished_at", TZ, nullable=True),
        _owner_fk("workflow_runs"),
        sa.PrimaryKeyConstraint("id", name="pk_workflow_runs"),
        sa.UniqueConstraint("owner_id", "dedupe_key", name="uq_workflow_runs_owner_id_dedupe_key"),
    )
    op.create_index(
        "ix_workflow_runs_owner_id_created_at", "workflow_runs", ["owner_id", "created_at"]
    )
    op.create_index("ix_workflow_runs_run_id", "workflow_runs", ["run_id"])


def downgrade() -> None:
    op.drop_index("ix_workflow_runs_run_id", table_name="workflow_runs")
    op.drop_index("ix_workflow_runs_owner_id_created_at", table_name="workflow_runs")
    op.drop_table("workflow_runs")
    op.drop_index("ix_oauth_states_owner_id", table_name="oauth_states")
    op.drop_table("oauth_states")
    op.drop_table("integrations")
