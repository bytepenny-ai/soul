"""a gateway key belongs to the user who made it (owner_id, owner_name): it is listed with them, and goes when they do.

Revision ID: 0023
Revises: 0022
Create Date: 2026-11-24 10:00:00
"""

from alembic import op
import sqlalchemy as sa

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("gateway_keys", schema=None) as batch_op:
        batch_op.add_column(sa.Column("owner_id", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("owner_name", sa.String(length=200), nullable=True))
        batch_op.create_index("ix_gateway_keys_owner", ["tenant_id", "owner_id"])


def downgrade() -> None:
    with op.batch_alter_table("gateway_keys", schema=None) as batch_op:
        batch_op.drop_index("ix_gateway_keys_owner")
        batch_op.drop_column("owner_name")
        batch_op.drop_column("owner_id")
