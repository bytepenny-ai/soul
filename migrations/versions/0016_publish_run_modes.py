"""publish run modes: any time (with an optional limit per user), once per user, or once for the group

Revision ID: 0016
Revises: 0015
Create Date: 2026-11-21 12:00:00
"""

from alembic import op
import sqlalchemy as sa

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("published_workflows", schema=None) as batch_op:
        batch_op.add_column(sa.Column("run_mode", sa.String(length=20), nullable=False, server_default="any"))
        batch_op.add_column(sa.Column("limit_runs", sa.Integer(), nullable=False, server_default="0"))
        batch_op.add_column(sa.Column("limit_per", sa.String(length=10), nullable=False, server_default="day"))


def downgrade() -> None:
    with op.batch_alter_table("published_workflows", schema=None) as batch_op:
        batch_op.drop_column("limit_per")
        batch_op.drop_column("limit_runs")
        batch_op.drop_column("run_mode")
