"""Label model calls whose price was not in the pricing table.

Revision ID: 0068_llm_call_cost_unknown
Revises: 0067_merge_answer_breakdown
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0068_llm_call_cost_unknown"
down_revision = "0067_merge_answer_breakdown"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "llm_calls",
        sa.Column(
            "cost_unknown",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )


def downgrade() -> None:
    op.drop_column("llm_calls", "cost_unknown")
