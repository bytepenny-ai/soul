"""a model offer's price for cached input tokens; existing offers get a tenth of their input price

Revision ID: 0021
Revises: 0020
Create Date: 2026-11-23 12:00:00
"""

from alembic import op
import sqlalchemy as sa

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("model_offers", schema=None) as batch_op:
        batch_op.add_column(sa.Column("price_cached", sa.Float(), nullable=False, server_default="0"))
    op.execute("UPDATE model_offers SET price_cached = price_in / 10")


def downgrade() -> None:
    with op.batch_alter_table("model_offers", schema=None) as batch_op:
        batch_op.drop_column("price_cached")
