"""budgets: a monthly budget per route, a budget per workflow (monthly and per run), and which workflow and run
each model call was made for

Revision ID: 0012
Revises: 0011
Create Date: 2026-11-20 19:30:00
"""

from alembic import op
import sqlalchemy as sa

from app.storage.sql.tables import UtcDateTime

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("model_routes", schema=None) as batch_op:
        batch_op.add_column(sa.Column("monthly_budget_usd", sa.Float(), nullable=False, server_default="0"))
    with op.batch_alter_table("model_usage", schema=None) as batch_op:
        batch_op.add_column(sa.Column("workflow", sa.String(length=200), nullable=True))
        batch_op.add_column(sa.Column("run_id", sa.String(length=32), nullable=True))
        batch_op.create_index("ix_model_usage_workflow_at", ["tenant_id", "workflow", "at"], unique=False)
        batch_op.create_index("ix_model_usage_run", ["run_id"], unique=False)
    op.create_table(
        "workflow_budgets",
        sa.Column("tenant_id", sa.String(length=32), nullable=False),
        sa.Column("workflow_name", sa.String(length=200), nullable=False),
        sa.Column("monthly_usd", sa.Float(), nullable=False),
        sa.Column("per_run_usd", sa.Float(), nullable=False),
        sa.Column("updated_at", UtcDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("tenant_id", "workflow_name"),
    )


def downgrade() -> None:
    op.drop_table("workflow_budgets")
    with op.batch_alter_table("model_usage", schema=None) as batch_op:
        batch_op.drop_index("ix_model_usage_run")
        batch_op.drop_index("ix_model_usage_workflow_at")
        batch_op.drop_column("run_id")
        batch_op.drop_column("workflow")
    with op.batch_alter_table("model_routes", schema=None) as batch_op:
        batch_op.drop_column("monthly_budget_usd")
