"""Backfill legacy conversation memory and retire its JSONB authority.

Revision ID: 0055_typed_memory_only
Revises: 0054_report_archive
"""

from __future__ import annotations

import uuid

import sqlalchemy as sa
from alembic import op
from backend.context.preferences import StructuredMemory
from backend.models.schema import memory_cursors_table, memory_entries_table
from backend.storage.conversation_memory import (
    _entry_to_row,
    _stamp_conversation_scope,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert

revision = "0055_typed_memory_only"
down_revision = "0054_report_archive"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_context().as_sql:
        # SQL-only migration output cannot run the validated Python backfill.
        # Refuse to discard legacy values if an operator applies that output.
        op.execute(
            sa.text(
                "DO $$ BEGIN IF EXISTS ("
                "SELECT 1 FROM conversations c WHERE c.structured_memory IS NOT NULL "
                "AND c.structured_memory <> 'null'::jsonb "
                "AND NOT EXISTS (SELECT 1 FROM memory_cursors m WHERE "
                "m.workspace_id = c.workspace_id AND m.dataset_id = c.dataset_id "
                "AND m.scope_key = 'conversation:' || c.id::text)"
                ") THEN RAISE EXCEPTION 'Run the online typed memory migration "
                "before dropping legacy memory'; "
                "END IF; END $$"
            )
        )
    else:
        _backfill_online()

    op.drop_column("conversations", "structured_memory")
    op.drop_column("conversations", "memory_through_turn_seq")
    op.drop_column("conversations", "memory_version")


def _backfill_online() -> None:
    connection = op.get_bind()
    # The backfill and column removal must observe the same conversation state.
    # Older writers stored JSONB `null` for empty memory; it is distinct from
    # SQL NULL, but carries no entries or cursor to migrate.
    connection.execute(sa.text("LOCK TABLE conversations IN ACCESS EXCLUSIVE MODE"))
    rows = connection.execute(
        sa.text(
            "SELECT id, workspace_id, dataset_id, structured_memory, memory_version "
            "FROM conversations WHERE structured_memory IS NOT NULL "
            "AND structured_memory <> 'null'::jsonb"
        )
    ).mappings()
    for row in rows:
        conversation_id = row["id"]
        workspace_id = row["workspace_id"]
        dataset_id = row["dataset_id"]
        scope_key = f"conversation:{conversation_id}"
        existing = connection.scalar(
            sa.select(memory_cursors_table.c.id).where(
                memory_cursors_table.c.workspace_id == workspace_id,
                memory_cursors_table.c.dataset_id == dataset_id,
                memory_cursors_table.c.scope_key == scope_key,
            )
        )
        if existing is not None:
            continue

        # Fail the migration before dropping anything if an old payload cannot
        # be represented by the typed store or crosses a Dataset boundary.
        memory = StructuredMemory.model_validate(row["structured_memory"])
        if any(entry.dataset_id != str(dataset_id) for entry in memory.entries):
            raise ValueError(f"Conversation {conversation_id} has cross-Dataset memory")
        memory = _stamp_conversation_scope(
            memory,
            workspace_id=workspace_id,
            conversation_id=conversation_id,
        )
        for entry in memory.entries:
            values = _entry_to_row(workspace_id, dataset_id, conversation_id, entry)
            connection.execute(
                pg_insert(memory_entries_table)
                .values(**values)
                .on_conflict_do_nothing(index_elements=["id"])
            )
        connection.execute(
            sa.insert(memory_cursors_table).values(
                id=uuid.uuid4(),
                workspace_id=workspace_id,
                dataset_id=dataset_id,
                scope_kind="conversation",
                scope_key=scope_key,
                conversation_id=conversation_id,
                last_processed_turn_sequence=memory.through_turn_sequence,
                optimistic_version=max(int(row["memory_version"] or 0), 1),
            )
        )


def downgrade() -> None:
    # The historical JSONB shape is preserved in the pre-migration backup.
    # Typed rows remain authoritative even after this structural downgrade.
    op.add_column(
        "conversations", sa.Column("structured_memory", JSONB(), nullable=True)
    )
    op.add_column(
        "conversations",
        sa.Column("memory_through_turn_seq", sa.BigInteger(), nullable=True),
    )
    op.add_column(
        "conversations", sa.Column("memory_version", sa.Integer(), nullable=True)
    )
