"""memory: items, versions, embeddings, suppressions, settings; context snapshots

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-14
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from simai.memory.models import TSV_EXPRESSION, Vector

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TZ = sa.DateTime(timezone=True)
JSONB = postgresql.JSONB(astext_type=sa.Text())


def _owner_fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["owner_id"], ["users.id"], name=f"fk_{table}_owner_id_users", ondelete="CASCADE"
    )


def upgrade() -> None:
    # Trigram similarity for duplicate/conflict detection (trusted extension).
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")

    op.create_table(
        "memory_items",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("type", sa.String(16), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("search_text", sa.Text(), nullable=False),
        sa.Column("origin", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("sensitivity", sa.String(16), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("source", JSONB, nullable=False),
        sa.Column("tainted", sa.Boolean(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("superseded_by", sa.Uuid(), nullable=True),
        sa.Column("conflicts", JSONB, nullable=False),
        sa.Column("expires_at", TZ, nullable=True),
        sa.Column("approved_at", TZ, nullable=True),
        sa.Column("last_used_at", TZ, nullable=True),
        sa.Column("created_at", TZ, nullable=False),
        sa.Column("updated_at", TZ, nullable=False),
        sa.Column(
            "tsv",
            postgresql.TSVECTOR(),
            sa.Computed(TSV_EXPRESSION, persisted=True),
            nullable=True,
        ),
        _owner_fk("memory_items"),
        sa.PrimaryKeyConstraint("id", name="pk_memory_items"),
    )
    op.create_index("ix_memory_items_owner_id", "memory_items", ["owner_id"])
    op.create_index("ix_memory_items_status", "memory_items", ["status"])
    op.create_index("ix_memory_items_tsv", "memory_items", ["tsv"], postgresql_using="gin")
    op.execute(
        "CREATE INDEX ix_memory_items_search_text_trgm ON memory_items "
        "USING gin (search_text gin_trgm_ops)"
    )

    op.create_table(
        "memory_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("memory_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("type", sa.String(16), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("sensitivity", sa.String(16), nullable=False),
        sa.Column("changed_by", sa.String(16), nullable=False),
        sa.Column("reason", sa.String(64), nullable=False),
        sa.Column("created_at", TZ, nullable=False),
        sa.ForeignKeyConstraint(
            ["memory_id"],
            ["memory_items.id"],
            name="fk_memory_versions_memory_id_memory_items",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_memory_versions"),
    )
    op.create_index("ix_memory_versions_memory_id", "memory_versions", ["memory_id"])

    op.create_table(
        "memory_embeddings",
        sa.Column("memory_id", sa.Uuid(), nullable=False),
        sa.Column("model_id", sa.String(128), nullable=False),
        sa.Column("dims", sa.Integer(), nullable=False),
        sa.Column("embedding", Vector(), nullable=False),
        sa.Column("created_at", TZ, nullable=False),
        sa.ForeignKeyConstraint(
            ["memory_id"],
            ["memory_items.id"],
            name="fk_memory_embeddings_memory_id_memory_items",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("memory_id", "model_id", name="pk_memory_embeddings"),
    )

    op.create_table(
        "memory_suppressions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("pattern", sa.String(200), nullable=False),
        sa.Column("created_at", TZ, nullable=False),
        _owner_fk("memory_suppressions"),
        sa.PrimaryKeyConstraint("id", name="pk_memory_suppressions"),
    )
    op.create_index("ix_memory_suppressions_owner_id", "memory_suppressions", ["owner_id"])

    op.create_table(
        "memory_settings",
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("disabled_types", JSONB, nullable=False),
        sa.Column("updated_at", TZ, nullable=False),
        _owner_fk("memory_settings"),
        sa.PrimaryKeyConstraint("owner_id", name="pk_memory_settings"),
    )

    op.create_table(
        "context_snapshots",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("items", JSONB, nullable=False),
        sa.Column("data_class", sa.String(16), nullable=False),
        sa.Column("created_at", TZ, nullable=False),
        _owner_fk("context_snapshots"),
        sa.PrimaryKeyConstraint("id", name="pk_context_snapshots"),
    )
    op.create_index("ix_context_snapshots_owner_id", "context_snapshots", ["owner_id"])
    op.create_index("ix_context_snapshots_run_id", "context_snapshots", ["run_id"], unique=True)


def downgrade() -> None:
    for table in (
        "context_snapshots",
        "memory_settings",
        "memory_suppressions",
        "memory_embeddings",
        "memory_versions",
        "memory_items",
    ):
        op.drop_table(table)
