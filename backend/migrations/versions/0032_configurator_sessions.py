"""Persist resumable Configurator sessions and their public event log."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0032_configurator_sessions"
down_revision = "0031_dashboard_briefs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "configurator_sessions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("dataset_id", sa.UUID(), nullable=False),
        sa.Column(
            "status",
            sa.Text(),
            server_default=sa.text("'active'"),
            nullable=False,
        ),
        sa.Column(
            "version", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "resumable_state",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("resume_owner", sa.UUID(), nullable=True),
        sa.Column(
            "resume_lease_expires_at", sa.DateTime(timezone=True), nullable=True
        ),
        sa.Column("finalized_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('active', 'waiting', 'error', 'finalized')",
            name="configurator_session_status",
        ),
        sa.CheckConstraint("version >= 0", name="configurator_session_version"),
        sa.ForeignKeyConstraint(
            ["workspace_id"], ["workspaces.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"], ["datasets.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_configurator_sessions_workspace_id_dataset_id",
        "configurator_sessions",
        ["workspace_id", "dataset_id"],
    )
    op.create_index(
        "uq_configurator_sessions_open_dataset",
        "configurator_sessions",
        ["workspace_id", "dataset_id"],
        unique=True,
        postgresql_where=sa.text("status <> 'finalized'"),
    )

    op.create_table(
        "configurator_session_events",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("session_id", sa.UUID(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column(
            "payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column("idempotency_key", sa.Text(), nullable=True),
        sa.Column("created_by", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "event_type IN ('question', 'answer', 'decision', 'unresolved', "
            "'progress', 'error', 'finalized', 'model_call')",
            name="configurator_session_event_type",
        ),
        sa.CheckConstraint("seq >= 1", name="configurator_session_event_seq"),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["session_id"], ["configurator_sessions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("session_id", "idempotency_key"),
        sa.UniqueConstraint("session_id", "seq"),
    )
    op.create_index(
        "ix_configurator_session_events_session_id_seq",
        "configurator_session_events",
        ["session_id", "seq"],
    )

    op.add_column(
        "llm_calls",
        sa.Column("configurator_session_id", sa.UUID(), nullable=True),
    )
    op.create_foreign_key(
        "fk_llm_calls_configurator_session_id_configurator_sessions",
        "llm_calls",
        "configurator_sessions",
        ["configurator_session_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_llm_calls_configurator_session_id",
        "llm_calls",
        ["configurator_session_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_llm_calls_configurator_session_id", table_name="llm_calls")
    op.drop_constraint(
        "fk_llm_calls_configurator_session_id_configurator_sessions",
        "llm_calls",
        type_="foreignkey",
    )
    op.drop_column("llm_calls", "configurator_session_id")
    op.drop_index(
        "ix_configurator_session_events_session_id_seq",
        table_name="configurator_session_events",
    )
    op.drop_table("configurator_session_events")
    op.drop_index(
        "uq_configurator_sessions_open_dataset",
        table_name="configurator_sessions",
    )
    op.drop_index(
        "ix_configurator_sessions_workspace_id_dataset_id",
        table_name="configurator_sessions",
    )
    op.drop_table("configurator_sessions")
