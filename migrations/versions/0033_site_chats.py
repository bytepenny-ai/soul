"""site_chats: the website chat agent's conversation log (details only, kept 30 days).

Revision ID: 0033
Revises: 0032
Create Date: 2026-12-06 20:00:00
"""

from alembic import op
import sqlalchemy as sa

from app.storage.sql.tables import UtcDateTime

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "site_chats",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("tenant_id", sa.String(32), nullable=False),
        sa.Column("system", sa.String(100), nullable=False),
        sa.Column("conversation", sa.String(64), nullable=False),
        sa.Column("page", sa.String(300), nullable=False),
        sa.Column("messages", sa.Integer(), nullable=False),
        sa.Column("handed_off", sa.Boolean(), nullable=False),
        sa.Column("cost_usd", sa.Float(), nullable=False),
        sa.Column("started_at", UtcDateTime(), nullable=False),
        sa.Column("last_at", UtcDateTime(), nullable=False),
        sa.UniqueConstraint("tenant_id", "system", "conversation", name="uq_site_chat"),
    )
    op.create_index("ix_site_chats_tenant_last", "site_chats", ["tenant_id", "system", "last_at"])


def downgrade() -> None:
    op.drop_index("ix_site_chats_tenant_last", table_name="site_chats")
    op.drop_table("site_chats")
