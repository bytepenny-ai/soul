"""model_offers.route_name: the name of the route a new organization gets for a default offer ("": the provider key's
name, as before).

Revision ID: 0031
Revises: 0030
Create Date: 2026-12-05 18:00:00
"""

from alembic import op
import sqlalchemy as sa

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("model_offers", sa.Column("route_name", sa.String(100), nullable=False, server_default=""))


def downgrade() -> None:
    op.drop_column("model_offers", "route_name")
