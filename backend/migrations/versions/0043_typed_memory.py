"""Typed scoped memory: entries, cursors, and derivation invalidation.

Revision ID: 0043_typed_memory
Revises: 0042_llm_call_runtime_metadata
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0043_typed_memory"
down_revision = "0042_llm_call_runtime_metadata"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "memory_entries",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("logical_id", sa.Text(), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("dataset_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("report_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("actor_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("scope_kind", sa.Text(), nullable=False),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column(
            "content_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("source_kind", sa.Text(), nullable=False),
        sa.Column("trust_level", sa.Text(), nullable=False),
        sa.Column("source_turn_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("source_turn_sequence", sa.BigInteger(), nullable=True),
        sa.Column("semantic_layer_version", sa.Text(), nullable=True),
        sa.Column("artifact_kind", sa.Text(), nullable=True),
        sa.Column("artifact_id", sa.Text(), nullable=True),
        sa.Column("result_fingerprint", sa.Text(), nullable=True),
        sa.Column("artifact_label", sa.Text(), nullable=True),
        sa.Column("supersedes_logical_id", sa.Text(), nullable=True),
        sa.Column("superseded_by_logical_id", sa.Text(), nullable=True),
        sa.Column(
            "valid_from",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_memory_entries_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["datasets.id"],
            name=op.f("fk_memory_entries_dataset_id_datasets"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["conversations.id"],
            name=op.f("fk_memory_entries_conversation_id_conversations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["report_id"],
            ["dashboards.id"],
            name=op.f("fk_memory_entries_report_id_dashboards"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
            name=op.f("fk_memory_entries_actor_id_users"),
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "scope_kind IN ('conversation', 'report', 'user_dataset')",
            name=op.f("ck_memory_entries_scope_kind"),
        ),
        sa.CheckConstraint(
            "category IN ('fact', 'decision', 'preference', 'assumption', "
            "'finding', 'artifact', 'open_question')",
            name=op.f("ck_memory_entries_category"),
        ),
        sa.CheckConstraint(
            "source_kind IN ('user_explicit', 'analysis_contract', "
            "'dashboard_brief', 'validated_artifact', 'assistant_inferred', "
            "'admin')",
            name=op.f("ck_memory_entries_source_kind"),
        ),
        sa.CheckConstraint(
            "trust_level IN ('confirmed', 'inferred', 'untrusted')",
            name=op.f("ck_memory_entries_trust_level"),
        ),
        sa.UniqueConstraint(
            "workspace_id",
            "logical_id",
            name=op.f("uq_memory_entries_workspace_id_logical_id"),
        ),
    )
    op.execute(
        """
        ALTER TABLE memory_entries
        ADD COLUMN search_tsv tsvector
        GENERATED ALWAYS AS (
            to_tsvector(
                'simple',
                coalesce(key, '') || ' ' || coalesce(content_json::text, '')
            )
        ) STORED
        """
    )
    op.create_index(
        "ix_memory_entries_scope_active",
        "memory_entries",
        ["workspace_id", "dataset_id", "scope_kind", "conversation_id", "report_id"],
        postgresql_where=sa.text(
            "deleted_at IS NULL AND superseded_by_logical_id IS NULL"
        ),
    )
    op.create_index(
        "ix_memory_entries_artifact",
        "memory_entries",
        ["workspace_id", "dataset_id", "artifact_id", "result_fingerprint"],
        postgresql_where=sa.text("artifact_id IS NOT NULL"),
    )
    op.create_index(
        "ix_memory_entries_source_turn",
        "memory_entries",
        ["source_turn_id"],
        postgresql_where=sa.text("source_turn_id IS NOT NULL"),
    )
    op.create_index(
        "ix_memory_entries_search_tsv",
        "memory_entries",
        ["search_tsv"],
        postgresql_using="gin",
    )

    op.create_table(
        "memory_cursors",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("dataset_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("scope_kind", sa.Text(), nullable=False),
        sa.Column("scope_key", sa.Text(), nullable=False),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("report_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("actor_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "last_processed_turn_sequence",
            sa.BigInteger(),
            nullable=False,
            server_default=sa.text("-1"),
        ),
        sa.Column(
            "optimistic_version",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_memory_cursors_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["datasets.id"],
            name=op.f("fk_memory_cursors_dataset_id_datasets"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["conversations.id"],
            name=op.f("fk_memory_cursors_conversation_id_conversations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["report_id"],
            ["dashboards.id"],
            name=op.f("fk_memory_cursors_report_id_dashboards"),
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "scope_kind IN ('conversation', 'report', 'user_dataset')",
            name=op.f("ck_memory_cursors_scope_kind"),
        ),
        sa.UniqueConstraint(
            "workspace_id",
            "dataset_id",
            "scope_key",
            name=op.f("uq_memory_cursors_workspace_dataset_scope_key"),
        ),
    )

    op.create_table(
        "memory_derivations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_kind", sa.Text(), nullable=False),
        sa.Column("source_id", sa.Text(), nullable=False),
        sa.Column("derived_kind", sa.Text(), nullable=False),
        sa.Column("derived_id", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column("invalidated_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_memory_derivations_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint(
            "workspace_id",
            "source_kind",
            "source_id",
            "derived_kind",
            "derived_id",
            name=op.f("uq_memory_derivations_source_derived"),
        ),
    )
    op.create_index(
        "ix_memory_derivations_source",
        "memory_derivations",
        ["workspace_id", "source_kind", "source_id"],
        postgresql_where=sa.text("invalidated_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_table("memory_derivations")
    op.drop_table("memory_cursors")
    op.drop_table("memory_entries")
