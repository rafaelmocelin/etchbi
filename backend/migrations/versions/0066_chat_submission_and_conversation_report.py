"""Persist chat submission receipts and serialize live conversation reports.

Revision ID: 0066_chat_submission_report
Revises: 0065_group_pin_origin
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import context, op
from sqlalchemy.dialects.postgresql import UUID

revision = "0066_chat_submission_report"
down_revision = "0065_group_pin_origin"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if context.is_offline_mode():
        op.execute(
            sa.text("""
            DO $$ BEGIN
                IF EXISTS (
                    SELECT 1 FROM dashboards
                    WHERE authoring_conversation_id IS NOT NULL
                    AND soft_deleted_at IS NULL AND archived_at IS NULL
                    GROUP BY workspace_id, authoring_conversation_id
                    HAVING count(*) > 1
                ) THEN
                    RAISE EXCEPTION 'Migration 0066: duplicate live Reports. %',
                        'See the migration-0066-live-report-duplicates runbook; '
                        'no Reports were changed.';
                END IF;
            END $$;
        """)
        )
    else:
        duplicates = (
            op.get_bind()
            .execute(
                sa.text(
                    "SELECT workspace_id, authoring_conversation_id, "
                    "array_agg(id ORDER BY id) AS report_ids "
                    "FROM dashboards "
                    "WHERE authoring_conversation_id IS NOT NULL "
                    "AND soft_deleted_at IS NULL AND archived_at IS NULL "
                    "GROUP BY workspace_id, authoring_conversation_id "
                    "HAVING count(*) > 1 "
                    "ORDER BY workspace_id, authoring_conversation_id"
                )
            )
            .all()
        )
        if duplicates:
            details = "; ".join(
                f"workspace {workspace_id}, conversation {conversation_id}, "
                f"reports {', '.join(str(report_id) for report_id in report_ids)}"
                for workspace_id, conversation_id, report_ids in duplicates
            )
            raise RuntimeError(
                "Cannot apply migration 0066: multiple live Reports exist for the same "
                "authoring conversation. Review each listed Report, explicitly archive "
                "or soft-delete the one(s) that should not remain live, then rerun the "
                f"migration. No Reports were changed. Duplicates: {details}"
            )

    op.create_table(
        "message_submissions",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "conversation_id",
            UUID(as_uuid=True),
            sa.ForeignKey("conversations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("request_id", UUID(as_uuid=True), nullable=False),
        sa.Column("body_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "user_turn_id",
            UUID(as_uuid=True),
            sa.ForeignKey("conversation_turns.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "assistant_turn_id",
            UUID(as_uuid=True),
            sa.ForeignKey("conversation_turns.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.UniqueConstraint(
            "workspace_id",
            "conversation_id",
            "request_id",
            name="uq_message_submissions_request",
        ),
    )
    op.create_index(
        "uq_dashboards_live_authoring_conversation",
        "dashboards",
        ["workspace_id", "authoring_conversation_id"],
        unique=True,
        postgresql_where=sa.text(
            "authoring_conversation_id IS NOT NULL "
            "AND soft_deleted_at IS NULL AND archived_at IS NULL"
        ),
    )


def downgrade() -> None:
    op.drop_index("uq_dashboards_live_authoring_conversation", table_name="dashboards")
    op.drop_table("message_submissions")
