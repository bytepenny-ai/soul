"""user_ai_params: a person's own AI settings, used by the AI steps of the workflows they start.

Revision ID: 0025
Revises: 0024
Create Date: 2026-11-29 14:00:00
"""

from alembic import op
import sqlalchemy as sa

import app.storage.sql.tables  # Soul's own column types (UtcDateTime)

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_ai_params",
        sa.Column("tenant_id", sa.String(length=32), primary_key=True),
        sa.Column("user_id", sa.String(length=64), primary_key=True),
        sa.Column("params", sa.JSON(), nullable=False),
        sa.Column("updated_at", app.storage.sql.tables.UtcDateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("user_ai_params")
