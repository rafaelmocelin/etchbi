"""Model checks: one row per run of the built-in model check (MP-6a).

Revision ID: 0070_model_checks
Revises: 0069_model_providers
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0070_model_checks"
down_revision = "0069_model_providers"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "model_checks",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("config_fingerprint", sa.Text(), nullable=False),
        sa.Column("model_id", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column(
            "result",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("total_cost", sa.Numeric(18, 6), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_model_checks"),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_model_checks_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name="fk_model_checks_created_by_users",
            ondelete="SET NULL",
        ),
        # The naming convention prefixes the table, so this is ck_model_checks_state.
        sa.CheckConstraint(
            "state IN ('queued', 'running', 'passed', 'failed', 'error', 'cancelled')",
            name="state",
        ),
    )
    op.create_index(
        "ix_model_checks_workspace_id",
        "model_checks",
        ["workspace_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_model_checks_workspace_id", table_name="model_checks")
    op.drop_table("model_checks")
