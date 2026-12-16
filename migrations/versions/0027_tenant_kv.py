"""tenant_kv: each tenant's private key-value store (small, not-fixed data, with limits).

Revision ID: 0027
Revises: 0026
Create Date: 2026-11-30 14:00:00
"""

from alembic import op
import sqlalchemy as sa

import app.storage.sql.tables  # Soul's own column types (UtcDateTime)

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tenant_kv",
        sa.Column("tenant_id", sa.String(length=32), primary_key=True),
        sa.Column("namespace", sa.String(length=64), primary_key=True),
        sa.Column("key", sa.String(length=200), primary_key=True),
        sa.Column("value", sa.JSON(), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("updated_at", app.storage.sql.tables.UtcDateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("tenant_kv")
