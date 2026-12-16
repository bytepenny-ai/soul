"""model_routes.blocked_reply: a prompt the route blocks gets an "error" (403), or a "reply": a fixed note asking to
rephrase it, as the AI's answer.

Revision ID: 0039
Revises: 0038
Create Date: 2026-12-09 16:00:00
"""

from alembic import op
import sqlalchemy as sa

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("model_routes", sa.Column("blocked_reply", sa.String(10), nullable=False, server_default="error"))


def downgrade() -> None:
    op.drop_column("model_routes", "blocked_reply")
