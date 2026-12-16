"""deployments: use-case templates a tenant deployed, with their answers and what they created.

Revision ID: 0026
Revises: 0025
Create Date: 2026-11-30 12:00:00
"""

from alembic import op
import sqlalchemy as sa

import app.storage.sql.tables  # Soul's own column types (UtcDateTime)

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "deployments",
        sa.Column("id", sa.String(length=32), primary_key=True),
        sa.Column("tenant_id", sa.String(length=32), nullable=False),
        sa.Column("template", sa.String(length=64), nullable=False),
        sa.Column("settings", sa.JSON(), nullable=False),
        sa.Column("resources", sa.JSON(), nullable=False),
        sa.Column("created_by", sa.String(length=200), nullable=False),
        sa.Column("created_at", app.storage.sql.tables.UtcDateTime(), nullable=False),
        sa.Column("updated_at", app.storage.sql.tables.UtcDateTime(), nullable=False),
    )
    op.create_index("ix_deployments_tenant_id", "deployments", ["tenant_id"])


def downgrade() -> None:
    op.drop_index("ix_deployments_tenant_id", table_name="deployments")
    op.drop_table("deployments")
