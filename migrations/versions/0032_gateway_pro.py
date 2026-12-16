"""Gateway Pro: a route's answer cache and prompt-attack blocking; usage rows served from the cache.

Revision ID: 0032
Revises: 0031
Create Date: 2026-12-06 18:00:00
"""

from alembic import op
import sqlalchemy as sa

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("model_routes", schema=None) as batch_op:
        batch_op.add_column(sa.Column("cache_minutes", sa.Integer(), nullable=False, server_default="0"))
        batch_op.add_column(sa.Column("block_prompt_attacks", sa.Boolean(), nullable=False, server_default="0"))
    with op.batch_alter_table("model_usage", schema=None) as batch_op:
        batch_op.add_column(sa.Column("cached", sa.Boolean(), nullable=False, server_default="0"))


def downgrade() -> None:
    with op.batch_alter_table("model_usage", schema=None) as batch_op:
        batch_op.drop_column("cached")
    with op.batch_alter_table("model_routes", schema=None) as batch_op:
        batch_op.drop_column("block_prompt_attacks")
        batch_op.drop_column("cache_minutes")
