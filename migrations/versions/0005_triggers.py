"""Triggers: schedules, webhooks and polls that start workflows (domain/triggers.py).

Revision ID: 0005
Revises: 0004
"""

import sqlalchemy as sa
from alembic import op

import app.storage.sql.tables  # Soul's own column types (UtcDateTime)

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "triggers",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("tenant_id", sa.String(length=32), nullable=False),
        sa.Column("workflow_name", sa.String(length=200), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("config", sa.JSON(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("next_run_at", app.storage.sql.tables.UtcDateTime(), nullable=True),
        sa.Column("state", sa.JSON(), nullable=False),
        sa.Column("secret_hash", sa.String(length=64), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", app.storage.sql.tables.UtcDateTime(), nullable=False),
        sa.Column("updated_at", app.storage.sql.tables.UtcDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_triggers_due", "triggers", ["enabled", "next_run_at"])
    op.create_index("ix_triggers_tenant", "triggers", ["tenant_id"])


def downgrade() -> None:
    op.drop_table("triggers")
