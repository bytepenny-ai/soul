"""mcp servers: outside MCP servers agents may use once approved, with their tools pinned by hash

Revision ID: 0013
Revises: 0012
Create Date: 2026-11-20 20:30:00
"""

from alembic import op
import sqlalchemy as sa

import app.storage.sql.tables  # Soul's own column types (UtcDateTime, Blob)

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "mcp_servers",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("tenant_id", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=40), nullable=False),
        sa.Column("url", sa.String(length=500), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("tools", sa.JSON(), nullable=False),
        sa.Column("secret", app.storage.sql.tables.Blob(), nullable=False),
        sa.Column("approved_by", sa.String(length=200), nullable=True),
        sa.Column("approved_at", app.storage.sql.tables.UtcDateTime(), nullable=True),
        sa.Column("checked_at", app.storage.sql.tables.UtcDateTime(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", app.storage.sql.tables.UtcDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "name", name="uq_mcp_server_name"),
    )


def downgrade() -> None:
    op.drop_table("mcp_servers")
