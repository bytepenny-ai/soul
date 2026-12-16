"""model_routes.attacks_by_meaning: with block_prompt_attacks, also refuse reworded attacks found by meaning (Soul Guard).

Revision ID: 0037
Revises: 0036
Create Date: 2026-12-08 12:00:00
"""

from alembic import op
import sqlalchemy as sa

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("model_routes", sa.Column("attacks_by_meaning", sa.Boolean(), nullable=False, server_default="0"))


def downgrade() -> None:
    op.drop_column("model_routes", "attacks_by_meaning")
