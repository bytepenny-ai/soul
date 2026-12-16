"""Connection status: pending (waiting for an OAuth sign-in), active, or reconnect.

Revision ID: 0004
Revises: 0003
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("connections") as batch:
        batch.add_column(sa.Column("status", sa.String(length=20), nullable=False, server_default="active"))


def downgrade() -> None:
    with op.batch_alter_table("connections") as batch:
        batch.drop_column("status")
