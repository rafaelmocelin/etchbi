"""Metadata-first LLM telemetry for the shared Opper runtime.

Revision ID: 0042_llm_call_runtime_metadata
Revises: 0041_turn_origin
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0042_llm_call_runtime_metadata"
down_revision = "0041_turn_origin"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("llm_calls", sa.Column("function_name", sa.Text(), nullable=True))
    op.add_column("llm_calls", sa.Column("parent_span_id", sa.Text(), nullable=True))
    op.add_column(
        "llm_calls", sa.Column("provider_trace_uuid", sa.Text(), nullable=True)
    )
    op.add_column("llm_calls", sa.Column("resolved_model", sa.Text(), nullable=True))
    op.add_column(
        "llm_calls",
        sa.Column("cost_usd_reported", sa.Numeric(18, 6), nullable=True),
    )
    op.add_column(
        "llm_calls",
        sa.Column(
            "guard_findings",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )
    op.add_column("llm_calls", sa.Column("output_hash", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("llm_calls", "output_hash")
    op.drop_column("llm_calls", "guard_findings")
    op.drop_column("llm_calls", "cost_usd_reported")
    op.drop_column("llm_calls", "resolved_model")
    op.drop_column("llm_calls", "provider_trace_uuid")
    op.drop_column("llm_calls", "parent_span_id")
    op.drop_column("llm_calls", "function_name")
