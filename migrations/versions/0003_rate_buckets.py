"""Token buckets for flow control (engine/flow_control.py).

Revision ID: 0003
Revises: 0002
"""

import sqlalchemy as sa
from alembic import op

import app.storage.sql.tables  # Soul's own column types (UtcDateTime)

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "rate_buckets",
        sa.Column("key", sa.String(length=250), nullable=False),
        sa.Column("tokens", sa.Float(), nullable=False),
        sa.Column("updated_at", app.storage.sql.tables.UtcDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("key"),
    )


def downgrade() -> None:
    op.drop_table("rate_buckets")
