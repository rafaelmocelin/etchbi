from __future__ import annotations

import os
import uuid

import sqlalchemy as sa
from alembic import op
from backend.observability.ops_views import OPS_SCHEMA, create_all_sql, drop_all_sql

revision = "0018_operations_dataset"
down_revision = "0017_dashboard_share_links"
branch_labels = None
depends_on = None

DEFAULT_BOOTSTRAP_WORKSPACE_ID = uuid.UUID("11111111-1111-1111-1111-111111111111")
DEFAULT_OPS_READER_PASSWORD = "etchbi-ops-reader-dev-password"

# This migration predates llm_calls.usage_unknown (0056). Keep its cost view
# at the original column set; 0057 upgrades the view after adding that field.
_COST_DAILY_V1_SQL = f"""
CREATE OR REPLACE VIEW {OPS_SCHEMA}.v_cost_daily AS
SELECT
    l.workspace_id,
    w.tagging AS workspace_tagging,
    CAST(timezone('UTC', l.started_at) AS date) AS day,
    l.model_id,
    l.purpose,
    COUNT(*)::integer AS llm_call_count,
    COALESCE(SUM(l.prompt_token_count), 0)::bigint AS prompt_token_count,
    COALESCE(SUM(l.completion_token_count), 0)::bigint AS completion_token_count,
    COALESCE(SUM(l.cache_read_token_count), 0)::bigint AS cache_read_token_count,
    COALESCE(SUM(l.cache_write_token_count), 0)::bigint AS cache_write_token_count,
    COALESCE(SUM(
        l.prompt_token_count + l.completion_token_count
        + l.cache_read_token_count + l.cache_write_token_count
    ), 0)::bigint AS total_tokens,
    COALESCE(SUM(l.cost_usd_estimated), 0)::numeric(18, 6)
        AS cost_usd_estimated
FROM llm_calls l
JOIN workspaces w ON w.id = l.workspace_id
GROUP BY l.workspace_id, w.tagging,
    CAST(timezone('UTC', l.started_at) AS date), l.model_id, l.purpose
""".strip()


def upgrade() -> None:
    bootstrap_workspace_id = _bootstrap_workspace_id()

    op.add_column(
        "datasets",
        sa.Column(
            "admin_only",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.execute(sa.text(f"CREATE SCHEMA IF NOT EXISTS {OPS_SCHEMA}"))
    for statement in create_all_sql():
        if statement.startswith(f"CREATE OR REPLACE VIEW {OPS_SCHEMA}.v_cost_daily"):
            statement = _COST_DAILY_V1_SQL
        op.execute(sa.text(statement))

    password = _ops_reader_password().replace("'", "''")
    op.execute(
        sa.text(
            f"""
            DO $$
            BEGIN
                IF NOT EXISTS (
                    SELECT 1 FROM pg_roles WHERE rolname = 'etchbi_ops_reader'
                ) THEN
                    EXECUTE
                        'CREATE ROLE etchbi_ops_reader LOGIN PASSWORD ''{password}''';
                ELSE
                    EXECUTE
                        'ALTER ROLE etchbi_ops_reader WITH LOGIN PASSWORD '
                        '''{password}''';
                END IF;
            END
            $$;
            """
        )
    )
    op.execute(sa.text("GRANT USAGE ON SCHEMA etchbi_ops TO etchbi_ops_reader"))
    op.execute(
        sa.text("GRANT SELECT ON ALL TABLES IN SCHEMA etchbi_ops TO etchbi_ops_reader")
    )
    op.execute(
        sa.text(
            f"""
            UPDATE workspaces
            SET tagging = 'internal'
            WHERE id = '{bootstrap_workspace_id}'::uuid
            """
        )
    )


def downgrade() -> None:
    for statement in drop_all_sql():
        op.execute(sa.text(statement))
    op.execute(sa.text(f"DROP SCHEMA IF EXISTS {OPS_SCHEMA}"))
    op.execute(sa.text("DROP ROLE IF EXISTS etchbi_ops_reader"))
    op.drop_column("datasets", "admin_only")


def _bootstrap_workspace_id() -> uuid.UUID:
    raw = os.getenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID")
    if not raw:
        return DEFAULT_BOOTSTRAP_WORKSPACE_ID
    return uuid.UUID(raw)


def _ops_reader_password() -> str:
    return os.getenv("ETCHBI_OPS_READER_PASSWORD", DEFAULT_OPS_READER_PASSWORD)
