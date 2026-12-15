"""audit retention: checkpoints and a narrow purge path through the append-only trigger

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Rows younger than this can never be deleted, whatever the application asks.
FLOOR_DAYS = 30


def upgrade() -> None:
    op.create_table(
        "audit_checkpoints",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        # The last purged entry: its id and hash (the first kept entry's prev_hash).
        sa.Column("through_id", sa.BigInteger(), nullable=False),
        sa.Column("through_hash", sa.String(64), nullable=False),
        sa.Column("purged", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION audit_log_append_only() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            -- The only allowed change: deleting old entries up to the latest checkpoint,
            -- in a transaction that set simai.audit_purge (the retention job).
            IF TG_OP = 'DELETE'
               AND current_setting('simai.audit_purge', true) = 'on'
               AND OLD.id <= (SELECT max(through_id) FROM audit_checkpoints)
               AND OLD.ts < now() - interval '{FLOOR_DAYS} days' THEN
                RETURN OLD;
            END IF;
            RAISE EXCEPTION 'audit_log is append-only (% rejected)', TG_OP;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION audit_checkpoints_guard() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP <> 'INSERT' THEN
                RAISE EXCEPTION 'audit_checkpoints is append-only (% rejected)', TG_OP;
            END IF;
            IF NEW.through_id <= COALESCE((SELECT max(through_id) FROM audit_checkpoints), 0) THEN
                RAISE EXCEPTION 'audit checkpoints only move forward';
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER audit_checkpoints_append_only BEFORE INSERT OR UPDATE OR DELETE "
        "ON audit_checkpoints FOR EACH ROW EXECUTE FUNCTION audit_checkpoints_guard()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS audit_checkpoints_append_only ON audit_checkpoints")
    op.execute("DROP FUNCTION IF EXISTS audit_checkpoints_guard()")
    op.drop_table("audit_checkpoints")
    op.execute(
        """
        CREATE OR REPLACE FUNCTION audit_log_append_only() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'audit_log is append-only (% rejected)', TG_OP;
        END
        $$
        """
    )
