"""gateway_keys.workflows: a key may also run the workflows published to everyone.

Revision ID: 0028
Revises: 0027
Create Date: 2026-11-30 18:00:00
"""

from alembic import op
import sqlalchemy as sa

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("gateway_keys") as batch_op:
        batch_op.add_column(sa.Column("workflows", sa.Boolean(), nullable=False, server_default="0"))


def downgrade() -> None:
    with op.batch_alter_table("gateway_keys") as batch_op:
        batch_op.drop_column("workflows")
