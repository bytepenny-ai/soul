"""model_routes.unchecked_prompts: a prompt Soul Guard couldn't fully check ("send" it, or "skip" this route).

Revision ID: 0038
Revises: 0037
Create Date: 2026-12-09 12:00:00
"""

from alembic import op
import sqlalchemy as sa

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("model_routes", sa.Column("unchecked_prompts", sa.String(10), nullable=False, server_default="send"))


def downgrade() -> None:
    op.drop_column("model_routes", "unchecked_prompts")
