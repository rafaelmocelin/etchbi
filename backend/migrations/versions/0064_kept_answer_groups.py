"""Persist complete Kept Answers as ordered groups of versioned Pins.

Revision ID: 0064_kept_answer_groups
Revises: 0063_turn_operation_ids
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0064_kept_answer_groups"
down_revision = "0063_turn_operation_ids"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_unique_constraint(
        "uq_datasets_workspace_id_id", "datasets", ["workspace_id", "id"]
    )
    op.create_unique_constraint(
        "uq_pins_workspace_id_id_dataset_id",
        "pins",
        ["workspace_id", "id", "dataset_id"],
    )
    op.create_unique_constraint(
        "uq_kept_answer_versions_workspace_pin_id",
        "kept_answer_versions",
        ["workspace_id", "pin_id", "id"],
    )
    op.create_table(
        "kept_answer_groups",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("dataset_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("turn_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("original_question", sa.Text(), nullable=False),
        sa.Column("original_markdown", sa.Text(), nullable=False),
        sa.Column(
            "source_provenance",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("soft_deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["workspace_id", "dataset_id"],
            ["datasets.workspace_id", "datasets.id"],
            name="fk_kept_answer_groups_workspace_dataset",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["conversations.id"],
            name="fk_kept_answer_groups_conversation",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["turn_id"],
            ["conversation_turns.id"],
            name="fk_kept_answer_groups_turn",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name="fk_kept_answer_groups_created_by",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "workspace_id",
            "id",
            "dataset_id",
            name="uq_kept_answer_groups_workspace_id_id_dataset_id",
        ),
    )
    op.create_index(
        "uq_kept_answer_groups_live_turn",
        "kept_answer_groups",
        ["workspace_id", "turn_id"],
        unique=True,
        postgresql_where=sa.text(
            "turn_id IS NOT NULL AND archived_at IS NULL AND soft_deleted_at IS NULL"
        ),
    )
    op.create_table(
        "kept_answer_group_items",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("group_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("dataset_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("visual_id", sa.String(length=64), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("pin_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "saved_pin_version_id", postgresql.UUID(as_uuid=True), nullable=False
        ),
        sa.CheckConstraint(
            "ordinal >= 0",
            name="ck_kept_answer_group_items_kept_answer_group_item_ordinal",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "group_id", "dataset_id"],
            [
                "kept_answer_groups.workspace_id",
                "kept_answer_groups.id",
                "kept_answer_groups.dataset_id",
            ],
            name="fk_kept_answer_group_items_group",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "pin_id", "dataset_id"],
            ["pins.workspace_id", "pins.id", "pins.dataset_id"],
            name="fk_kept_answer_group_items_pin",
            ondelete="NO ACTION",
            deferrable=True,
            initially="DEFERRED",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "pin_id", "saved_pin_version_id"],
            [
                "kept_answer_versions.workspace_id",
                "kept_answer_versions.pin_id",
                "kept_answer_versions.id",
            ],
            name="fk_kept_answer_group_items_version",
            ondelete="NO ACTION",
            deferrable=True,
            initially="DEFERRED",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "group_id", "ordinal", name="uq_kept_answer_group_items_group_ordinal"
        ),
        sa.UniqueConstraint(
            "group_id", "visual_id", name="uq_kept_answer_group_items_group_visual"
        ),
    )
    op.create_index(
        "ix_kept_answer_group_items_workspace_group_ordinal",
        "kept_answer_group_items",
        ["workspace_id", "group_id", "ordinal"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_kept_answer_group_items_workspace_group_ordinal",
        table_name="kept_answer_group_items",
    )
    op.drop_table("kept_answer_group_items")
    op.drop_index("uq_kept_answer_groups_live_turn", table_name="kept_answer_groups")
    op.drop_table("kept_answer_groups")
    op.drop_constraint(
        "uq_kept_answer_versions_workspace_pin_id",
        "kept_answer_versions",
        type_="unique",
    )
    op.drop_constraint("uq_pins_workspace_id_id_dataset_id", "pins", type_="unique")
    op.drop_constraint("uq_datasets_workspace_id_id", "datasets", type_="unique")
