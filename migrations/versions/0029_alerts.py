"""alerts and alert_settings: notices for a tenant's admins (a run failed, a budget nearly used).

Revision ID: 0029
Revises: 0028
Create Date: 2026-12-04 20:30:00
"""

from alembic import op
import sqlalchemy as sa

from app.storage.sql.tables import UtcDateTime

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "alerts",
        sa.Column("seq", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), primary_key=True, autoincrement=True),
        sa.Column("tenant_id", sa.String(32), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("dedupe_key", sa.String(250), nullable=False),
        sa.Column("subject", sa.String(200), nullable=False),
        sa.Column("run_id", sa.String(32)),
        sa.Column("read", sa.Boolean(), nullable=False),
        sa.Column("at", UtcDateTime(), nullable=False),
        sa.UniqueConstraint("tenant_id", "dedupe_key", name="uq_alert_dedupe"),
    )
    op.create_index("ix_alerts_tenant", "alerts", ["tenant_id", "seq"])
    op.create_table(
        "alert_settings",
        sa.Column("tenant_id", sa.String(32), primary_key=True),
        sa.Column("run_failed", sa.Boolean(), nullable=False),
        sa.Column("budget", sa.Boolean(), nullable=False),
        sa.Column("budget_percent", sa.Integer(), nullable=False),
        sa.Column("email", sa.Boolean(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("alert_settings")
    op.drop_index("ix_alerts_tenant", table_name="alerts")
    op.drop_table("alerts")
