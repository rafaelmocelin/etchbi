"""Structured dashboard operation history (PRD: dashboard AI editing workspace).

One row per structural dashboard edit — AI or manual — carrying scoped
previous/next state snapshots so undo, audit, timeline rendering, and AI
context never depend on brittle natural-language summaries.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0029_dashboard_operations"
down_revision = "0028_dashboard_pending_sections"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "dashboard_operations",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("workspace_id", UUID(as_uuid=True), nullable=False),
        sa.Column("dashboard_id", UUID(as_uuid=True), nullable=False),
        sa.Column("conversation_id", UUID(as_uuid=True), nullable=True),
        sa.Column("turn_id", UUID(as_uuid=True), nullable=True),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("op_type", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False, server_default="ai"),
        sa.Column(
            "payload",
            JSONB,
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("previous_state", JSONB, nullable=True),
        sa.Column("next_state", JSONB, nullable=True),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column("undone_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_dashboard_operations_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["dashboard_id"],
            ["dashboards.id"],
            name=op.f("fk_dashboard_operations_dashboard_id_dashboards"),
            ondelete="CASCADE",
        ),
        # op_type is deliberately unconstrained text: new op types are a
        # versioning event handled in code (forward-compatible reads), not a
        # migration. status/source are closed vocabularies.
        sa.CheckConstraint(
            "status IN ('applied', 'undone', 'failed', 'noop')",
            name=op.f("ck_dashboard_operations_dashboard_operations_status"),
        ),
        sa.CheckConstraint(
            "source IN ('ai', 'manual')",
            name=op.f("ck_dashboard_operations_dashboard_operations_source"),
        ),
    )
    # Monotonic per-dashboard sequence — the unique index is the integrity
    # backstop for concurrent writers (record_operation retries on conflict).
    op.create_index(
        "uq_dashboard_operations_dashboard_id_seq",
        "dashboard_operations",
        ["dashboard_id", "seq"],
        unique=True,
    )
    op.create_index(
        "ix_dashboard_operations_workspace_id_dashboard_id",
        "dashboard_operations",
        ["workspace_id", "dashboard_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_dashboard_operations_workspace_id_dashboard_id",
        table_name="dashboard_operations",
    )
    op.drop_index(
        "uq_dashboard_operations_dashboard_id_seq",
        table_name="dashboard_operations",
    )
    op.drop_table("dashboard_operations")
