"""deployments.groups (the teams that see and use a ready-made system) and model_usage.user_id (who a call was for,
e.g. the AI helper's user, for their My stats).

Revision ID: 0030
Revises: 0029
Create Date: 2026-12-05 12:00:00
"""

from alembic import op
import sqlalchemy as sa

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("deployments", sa.Column("groups", sa.JSON(), nullable=True))
    op.add_column("model_usage", sa.Column("user_id", sa.String(32), nullable=True))
    op.create_index("ix_model_usage_user_at", "model_usage", ["tenant_id", "user_id", "at"])


def downgrade() -> None:
    op.drop_index("ix_model_usage_user_at", table_name="model_usage")
    op.drop_column("model_usage", "user_id")
    op.drop_column("deployments", "groups")
