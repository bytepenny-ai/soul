"""model_routes.settings: a route's own AI settings (temperature, reply length...); empty: the model's defaults. They
replace each person's settings, so user_ai_params goes.

Revision ID: 0042
Revises: 0041
Create Date: 2026-12-27 21:00:00
"""

from alembic import op
import sqlalchemy as sa

import app.storage.sql.tables  # Soul's own column types (UtcDateTime)

revision = "0042"
down_revision = "0041"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("model_routes", sa.Column("settings", sa.JSON(), nullable=True))
    op.drop_table("user_ai_params")


def downgrade() -> None:
    op.create_table(
        "user_ai_params",
        sa.Column("tenant_id", sa.String(32), primary_key=True),
        sa.Column("user_id", sa.String(64), primary_key=True),
        sa.Column("params", sa.JSON(), nullable=False),
        sa.Column("updated_at", app.storage.sql.tables.UtcDateTime(), nullable=False),
    )
    op.drop_column("model_routes", "settings")
