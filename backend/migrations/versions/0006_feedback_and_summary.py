from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0006_feedback_and_summary"
down_revision = "0005_conversations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint(
        "fk_query_executions_conversation_id_conversations",
        "query_executions",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_llm_calls_conversation_id_conversations",
        "llm_calls",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "fk_query_executions_conversation_id_conversations",
        "query_executions",
        "conversations",
        ["conversation_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_llm_calls_conversation_id_conversations",
        "llm_calls",
        "conversations",
        ["conversation_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.add_column(
        "conversations",
        sa.Column("summary", sa.Text(), nullable=True),
    )
    op.add_column(
        "conversations",
        sa.Column("summary_through_turn_seq", sa.BigInteger(), nullable=True),
    )

    op.create_table(
        "feedback",
        sa.Column("id", UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", UUID(as_uuid=True), nullable=False),
        sa.Column("conversation_id", UUID(as_uuid=True), nullable=False),
        sa.Column("turn_id", UUID(as_uuid=True), nullable=False),
        sa.Column("rating", sa.SmallInteger(), nullable=False),
        sa.Column("reason_code", sa.Text(), nullable=True),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("submitted_by", UUID(as_uuid=True), nullable=False),
        sa.Column(
            "submitted_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.CheckConstraint(
            "rating IN (-1, 1)",
            name=op.f("ck_feedback_feedback_rating"),
        ),
        sa.CheckConstraint(
            "reason_code IN ('wrong_number', 'wrong_interpretation',"
            " 'bad_visual', 'other') OR reason_code IS NULL",
            name=op.f("ck_feedback_feedback_reason_code"),
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["conversations.id"],
            name=op.f("fk_feedback_conversation_id_conversations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["submitted_by"],
            ["users.id"],
            name=op.f("fk_feedback_submitted_by_users"),
        ),
        sa.ForeignKeyConstraint(
            ["turn_id"],
            ["conversation_turns.id"],
            name=op.f("fk_feedback_turn_id_conversation_turns"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_feedback_workspace_id_workspaces"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_feedback")),
        sa.UniqueConstraint(
            "turn_id",
            "submitted_by",
            name=op.f("uq_feedback_turn_id_submitted_by"),
        ),
    )
    op.create_index(op.f("ix_feedback_workspace_id"), "feedback", ["workspace_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_feedback_workspace_id"), table_name="feedback")
    op.drop_table("feedback")
    op.drop_column("conversations", "summary_through_turn_seq")
    op.drop_column("conversations", "summary")
    op.drop_constraint(
        "fk_llm_calls_conversation_id_conversations",
        "llm_calls",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_query_executions_conversation_id_conversations",
        "query_executions",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "fk_llm_calls_conversation_id_conversations",
        "llm_calls",
        "conversations",
        ["conversation_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_query_executions_conversation_id_conversations",
        "query_executions",
        "conversations",
        ["conversation_id"],
        ["id"],
        ondelete="CASCADE",
    )
