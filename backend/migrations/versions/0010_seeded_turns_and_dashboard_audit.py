from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0010_seeded_turns_audit"
down_revision = "0009_dashboards"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "conversation_turns",
        sa.Column("seeded_from_pin_id", UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "conversation_turns",
        sa.Column("seeded_mode", sa.Text(), nullable=True),
    )
    op.create_foreign_key(
        op.f("fk_conversation_turns_seeded_from_pin_id_pins"),
        "conversation_turns",
        "pins",
        ["seeded_from_pin_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_check_constraint(
        op.f("ck_conversation_turns_conversation_turn_seeded_mode"),
        "conversation_turns",
        "seeded_mode IS NULL OR seeded_mode IN ('open', 'regenerate')",
    )
    op.create_index(
        op.f("ix_conversation_turns_seeded_from_pin_id"),
        "conversation_turns",
        ["seeded_from_pin_id"],
        postgresql_where=sa.text("seeded_from_pin_id IS NOT NULL"),
    )

    op.create_table(
        "dashboard_audit",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("workspace_id", UUID(as_uuid=True), nullable=False),
        sa.Column("dashboard_id", UUID(as_uuid=True), nullable=False),
        sa.Column("event", sa.Text(), nullable=False),
        sa.Column(
            "payload",
            JSONB,
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column("created_by", UUID(as_uuid=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_dashboard_audit_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["dashboard_id"],
            ["dashboards.id"],
            name=op.f("fk_dashboard_audit_dashboard_id_dashboards"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_dashboard_audit_created_by_users"),
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "event IN ("
            "'tile_added', 'tile_regenerated', 'tile_removed', 'plan_completed'"
            ")",
            name=op.f("ck_dashboard_audit_dashboard_audit_event"),
        ),
    )
    op.create_index(
        "ix_dashboard_audit_workspace_id_dashboard_id",
        "dashboard_audit",
        ["workspace_id", "dashboard_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_dashboard_audit_workspace_id_dashboard_id",
        table_name="dashboard_audit",
    )
    op.drop_table("dashboard_audit")
    op.drop_index(
        op.f("ix_conversation_turns_seeded_from_pin_id"),
        table_name="conversation_turns",
    )
    op.drop_constraint(
        op.f("ck_conversation_turns_conversation_turn_seeded_mode"),
        "conversation_turns",
        type_="check",
    )
    op.drop_constraint(
        op.f("fk_conversation_turns_seeded_from_pin_id_pins"),
        "conversation_turns",
        type_="foreignkey",
    )
    op.drop_column("conversation_turns", "seeded_mode")
    op.drop_column("conversation_turns", "seeded_from_pin_id")
