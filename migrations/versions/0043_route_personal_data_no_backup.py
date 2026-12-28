"""model_routes.personal_data_no_backup: a route that skips personal data, with no backup to take the prompt: "hide" the
data and send it, or "refuse".

Revision ID: 0043
Revises: 0042
Create Date: 2026-12-28 10:00:00
"""

from alembic import op
import sqlalchemy as sa

revision = "0043"
down_revision = "0042"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "model_routes", sa.Column("personal_data_no_backup", sa.String(10), nullable=False, server_default="hide")
    )


def downgrade() -> None:
    op.drop_column("model_routes", "personal_data_no_backup")
