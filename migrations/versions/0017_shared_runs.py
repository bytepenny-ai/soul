"""shared runs: a trigger's groups, and the groups that see a run in their My runs

Revision ID: 0017
Revises: 0016
Create Date: 2026-11-21 13:00:00
"""

from alembic import op
import sqlalchemy as sa

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("triggers", schema=None) as batch_op:
        batch_op.add_column(sa.Column("groups", sa.JSON(), nullable=True))
    op.create_table(
        "run_groups",
        sa.Column("run_id", sa.String(length=32), nullable=False),
        sa.Column("group_id", sa.String(length=64), nullable=False),
        sa.Column("tenant_id", sa.String(length=32), nullable=False),
        sa.PrimaryKeyConstraint("run_id", "group_id"),
    )
    op.create_index("ix_run_groups_group", "run_groups", ["tenant_id", "group_id", "run_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_run_groups_group", table_name="run_groups")
    op.drop_table("run_groups")
    with op.batch_alter_table("triggers", schema=None) as batch_op:
        batch_op.drop_column("groups")
