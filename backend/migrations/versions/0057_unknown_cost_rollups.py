"""Count calls with unknown provider cost in cost aggregates.

Revision ID: 0057_unknown_cost_rollups
Revises: 0056_llm_usage_unknown
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from backend.observability.ops_views import VIEWS

revision = "0057_unknown_cost_rollups"
down_revision = "0056_llm_usage_unknown"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "workspace_cost_daily",
        sa.Column(
            "unknown_cost_call_count",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
    )
    op.execute(
        "UPDATE workspace_cost_daily d SET unknown_cost_call_count = x.calls "
        "FROM (SELECT workspace_id, timezone('UTC', started_at)::date AS day, "
        "cost_category, COUNT(*)::integer AS calls FROM llm_calls "
        "WHERE usage_unknown GROUP BY workspace_id, day, cost_category) x "
        "WHERE d.workspace_id = x.workspace_id AND d.day = x.day "
        "AND d.cost_category = x.cost_category"
    )
    op.execute(sa.text(VIEWS["v_cost_daily"]))


def downgrade() -> None:
    # Remove the appended view column before dropping its source column.
    op.execute("DROP VIEW etchbi_ops.v_cost_daily")
    op.execute(
        "CREATE VIEW etchbi_ops.v_cost_daily AS "
        "SELECT l.workspace_id, w.tagging AS workspace_tagging, "
        "timezone('UTC', l.started_at)::date AS day, l.model_id, l.purpose, "
        "COUNT(*)::integer AS llm_call_count, "
        "COALESCE(SUM(l.prompt_token_count), 0)::bigint AS prompt_token_count, "
        "COALESCE(SUM(l.completion_token_count), 0)::bigint AS completion_token_count, "
        "COALESCE(SUM(l.cache_read_token_count), 0)::bigint AS cache_read_token_count, "
        "COALESCE(SUM(l.cache_write_token_count), 0)::bigint "
        "AS cache_write_token_count, "
        "COALESCE(SUM(l.prompt_token_count + l.completion_token_count + "
        "l.cache_read_token_count + l.cache_write_token_count), 0)::bigint "
        "AS total_tokens, COALESCE(SUM(l.cost_usd_estimated), 0)::numeric(18, 6) "
        "AS cost_usd_estimated FROM llm_calls l JOIN workspaces w "
        "ON w.id = l.workspace_id GROUP BY l.workspace_id, w.tagging, "
        "timezone('UTC', l.started_at)::date, l.model_id, l.purpose"
    )
    op.execute("GRANT SELECT ON etchbi_ops.v_cost_daily TO etchbi_ops_reader")
    op.drop_column("workspace_cost_daily", "unknown_cost_call_count")
