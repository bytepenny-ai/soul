"""a model offer's cost: what the provider charges, next to the price charged (the platform's margin is the difference).
Existing offers were made as cost + 20%, so their cost starts at price / 1.2.

Revision ID: 0022
Revises: 0021
Create Date: 2026-11-23 14:00:00
"""

from alembic import op
import sqlalchemy as sa

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("model_offers", schema=None) as batch_op:
        for name in ("cost_in", "cost_out", "cost_cached"):
            batch_op.add_column(sa.Column(name, sa.Float(), nullable=False, server_default="0"))
    op.execute(
        "UPDATE model_offers SET cost_in = price_in / 1.2, cost_out = price_out / 1.2, cost_cached = price_cached / 1.2"
    )


def downgrade() -> None:
    with op.batch_alter_table("model_offers", schema=None) as batch_op:
        for name in ("cost_cached", "cost_out", "cost_in"):
            batch_op.drop_column(name)
