"""audit retention: indexes to search the log, and where each tenant's log starts after archiving

Revision ID: 0015
Revises: 0014
Create Date: 2026-11-20 22:00:00
"""

from alembic import op
import sqlalchemy as sa

import app.storage.sql.tables  # Soul's own column types (UtcDateTime)

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("ix_audit_tenant_action", "audit_events", ["tenant_id", "action", "seq"], unique=False)
    op.create_index("ix_audit_tenant_at", "audit_events", ["tenant_id", "at"], unique=False)
    op.create_table(
        "audit_checkpoints",
        sa.Column("tenant_id", sa.String(length=32), nullable=False),
        sa.Column("seq", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), nullable=False),
        sa.Column("hash", sa.String(length=64), nullable=False),
        sa.Column("retention_days", sa.Integer(), nullable=False),
        sa.Column("archived", sa.Integer(), nullable=False),
        sa.Column("pruned_at", app.storage.sql.tables.UtcDateTime(), nullable=True),
        sa.PrimaryKeyConstraint("tenant_id"),
    )


def downgrade() -> None:
    op.drop_table("audit_checkpoints")
    op.drop_index("ix_audit_tenant_at", table_name="audit_events")
    op.drop_index("ix_audit_tenant_action", table_name="audit_events")
