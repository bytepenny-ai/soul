"""model_routes.guard_when_down: what a route does when no Soul Guard answers ("continue" unchecked, or "stop").

Revision ID: 0036
Revises: 0035
Create Date: 2026-12-07 19:00:00
"""

from alembic import op
import sqlalchemy as sa

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("model_routes", sa.Column("guard_when_down", sa.String(10), nullable=False, server_default="continue"))


def downgrade() -> None:
    op.drop_column("model_routes", "guard_when_down")
