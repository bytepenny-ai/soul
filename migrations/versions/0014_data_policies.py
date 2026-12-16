"""data policies: routes that keep data local or skip personal data; local-only keys and workflows

Revision ID: 0014
Revises: 0013
Create Date: 2026-11-20 21:00:00
"""

from alembic import op
import sqlalchemy as sa

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("model_routes", schema=None) as batch_op:
        batch_op.add_column(sa.Column("keeps_data_local", sa.Boolean(), nullable=False, server_default="0"))
        batch_op.add_column(sa.Column("skip_personal_data", sa.Boolean(), nullable=False, server_default="0"))
    with op.batch_alter_table("gateway_keys", schema=None) as batch_op:
        batch_op.add_column(sa.Column("local_only", sa.Boolean(), nullable=False, server_default="0"))
    with op.batch_alter_table("workflow_budgets", schema=None) as batch_op:
        batch_op.add_column(sa.Column("local_only", sa.Boolean(), nullable=False, server_default="0"))


def downgrade() -> None:
    with op.batch_alter_table("workflow_budgets", schema=None) as batch_op:
        batch_op.drop_column("local_only")
    with op.batch_alter_table("gateway_keys", schema=None) as batch_op:
        batch_op.drop_column("local_only")
    with op.batch_alter_table("model_routes", schema=None) as batch_op:
        batch_op.drop_column("skip_personal_data")
        batch_op.drop_column("keeps_data_local")
