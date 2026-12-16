"""model_routes.meaning_strictness (how readily a reworded attack is found: relaxed, balanced, strict) and
model_routes.max_prompt_tokens (the newest message's size limit, about tokens; 0: none).

Revision ID: 0040
Revises: 0039
Create Date: 2026-12-09 19:00:00
"""

from alembic import op
import sqlalchemy as sa

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "model_routes", sa.Column("meaning_strictness", sa.String(10), nullable=False, server_default="balanced")
    )
    op.add_column("model_routes", sa.Column("max_prompt_tokens", sa.Integer(), nullable=False, server_default="0"))


def downgrade() -> None:
    op.drop_column("model_routes", "max_prompt_tokens")
    op.drop_column("model_routes", "meaning_strictness")
