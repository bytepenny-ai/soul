"""tenants.kv_max_*: a tenant's own key-value store limits, set by Soul Cloud's system admins (null: the platform's).

Revision ID: 0035
Revises: 0034
Create Date: 2026-12-07 12:00:00
"""

from alembic import op
import sqlalchemy as sa

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None

COLUMNS = ("kv_max_keys", "kv_max_bytes", "kv_max_value_bytes")


def upgrade() -> None:
    for name in COLUMNS:
        op.add_column("tenants", sa.Column(name, sa.Integer(), nullable=True))


def downgrade() -> None:
    for name in COLUMNS:
        op.drop_column("tenants", name)
