"""Add model-call transport timing, reasoning telemetry, and tool metadata.

Revision ID: 0058_llm_call_timing
Revises: 0057_unknown_cost_rollups
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0058_llm_call_timing"
down_revision = "0057_unknown_cost_rollups"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "llm_calls",
        sa.Column("reasoning_effort", sa.String(length=32), nullable=True),
    )
    op.add_column(
        "llm_calls",
        sa.Column("first_byte_ms", sa.Integer(), nullable=True),
    )
    op.add_column(
        "llm_calls",
        sa.Column("first_reasoning_ms", sa.Integer(), nullable=True),
    )
    op.add_column(
        "llm_calls",
        sa.Column("first_content_ms", sa.Integer(), nullable=True),
    )
    op.add_column(
        "llm_calls",
        sa.Column("stream_end_ms", sa.Integer(), nullable=True),
    )
    op.add_column(
        "llm_calls",
        sa.Column("reasoning_token_count", sa.Integer(), nullable=True),
    )
    op.add_column(
        "llm_calls",
        sa.Column("transport_attempts", sa.Integer(), nullable=True),
    )
    op.add_column(
        "llm_calls",
        sa.Column(
            "tool_metadata",
            JSONB,
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )


def downgrade() -> None:
    op.drop_column("llm_calls", "tool_metadata")
    op.drop_column("llm_calls", "transport_attempts")
    op.drop_column("llm_calls", "reasoning_token_count")
    op.drop_column("llm_calls", "stream_end_ms")
    op.drop_column("llm_calls", "first_content_ms")
    op.drop_column("llm_calls", "first_reasoning_ms")
    op.drop_column("llm_calls", "first_byte_ms")
    op.drop_column("llm_calls", "reasoning_effort")
