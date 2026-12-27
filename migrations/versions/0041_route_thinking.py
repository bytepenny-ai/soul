"""model_routes.thinking: let the model think before it answers (off, also for routes made before).

Revision ID: 0041
Revises: 0040
Create Date: 2026-12-27 18:00:00
"""

from alembic import op
import sqlalchemy as sa

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("model_routes", sa.Column("thinking", sa.Boolean(), nullable=False, server_default="0"))


def downgrade() -> None:
    op.drop_column("model_routes", "thinking")
