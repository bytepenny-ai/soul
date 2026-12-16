"""wa_chats: the WhatsApp chat agent's memory of each customer (sealed, kept 24 hours).

Revision ID: 0034
Revises: 0033
Create Date: 2026-12-07 10:00:00
"""

from alembic import op
import sqlalchemy as sa

from app.storage.sql.tables import Blob, UtcDateTime

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "wa_chats",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("tenant_id", sa.String(32), nullable=False),
        sa.Column("system", sa.String(100), nullable=False),
        sa.Column("customer", sa.String(64), nullable=False),
        sa.Column("sealed", Blob(), nullable=False),
        sa.Column("paused_until", UtcDateTime(), nullable=True),
        sa.Column("updated_at", UtcDateTime(), nullable=False),
        sa.UniqueConstraint("tenant_id", "system", "customer", name="uq_wa_chat"),
    )
    op.create_index("ix_wa_chats_updated", "wa_chats", ["updated_at"])


def downgrade() -> None:
    op.drop_index("ix_wa_chats_updated", table_name="wa_chats")
    op.drop_table("wa_chats")
