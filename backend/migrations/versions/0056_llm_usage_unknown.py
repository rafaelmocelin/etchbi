"""Label model calls whose provider usage was unavailable.

Revision ID: 0056_llm_usage_unknown
Revises: 0055_typed_memory_only
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0056_llm_usage_unknown"
down_revision = "0055_typed_memory_only"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "llm_calls",
        sa.Column(
            "usage_unknown",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    # Historical cancellations were not recorded, but existing failed calls
    # with no provider usage have the same uncertainty.
    op.execute(
        "UPDATE llm_calls SET usage_unknown = true "
        "WHERE error_code IS NOT NULL AND cost_usd_reported IS NULL "
        "AND prompt_token_count = 0 AND completion_token_count = 0 "
        "AND cache_read_token_count = 0 AND cache_write_token_count = 0"
    )


def downgrade() -> None:
    op.drop_column("llm_calls", "usage_unknown")
