from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from backend.shared.db import get_engine, metadata_session
from backend.storage.kept_answer_groups import (
    KeptAnswerGroupItemDraft,
    archive_kept_answer_group,
    create_kept_answer_group,
    delete_kept_answer_group,
    get_kept_answer_group,
    list_kept_answer_groups,
    restore_kept_answer_group,
)
from backend.storage.pins import PinDraft, create_pin, get_pin


def run(awaitable: Awaitable[object]) -> object:
    async def runner() -> object:
        get_engine.cache_clear()
        try:
            return await awaitable
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    return asyncio.run(runner())


async def _seed(
    workspace_id: uuid.UUID, connection_id: uuid.UUID, dataset_id: uuid.UUID
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging) "
                "VALUES (:id, 'Kept groups', :slug, 'internal')"
            ),
            {"id": workspace_id, "slug": f"kept-groups-{workspace_id.hex}"},
        )
        await session.execute(
            text(
                "INSERT INTO connections (id, workspace_id, name, host, port, "
                "database_name, username, password_ciphertext, password_nonce, "
                "password_key_version) VALUES (:id, :workspace_id, 'Warehouse', "
                "'warehouse.internal', 5432, 'analytics', 'readonly', "
                ":ciphertext, :nonce, 'v1')"
            ),
            {
                "id": connection_id,
                "workspace_id": workspace_id,
                "ciphertext": b"ciphertext",
                "nonce": b"nonce",
            },
        )
        await session.execute(
            text(
                "INSERT INTO datasets (id, workspace_id, connection_id, schema_name, "
                "table_name, kind) VALUES (:id, :workspace_id, :connection_id, "
                "'sales', 'orders', 'table')"
            ),
            {
                "id": dataset_id,
                "workspace_id": workspace_id,
                "connection_id": connection_id,
            },
        )
        await session.commit()


async def _cleanup(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :id"), {"id": workspace_id}
        )
        await session.commit()


async def _seed_turn(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    conversation_id: uuid.UUID,
    turn_id: uuid.UUID,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO conversations (id, workspace_id, dataset_id, title) "
                "VALUES (:id, :workspace_id, :dataset_id, 'Source conversation')"
            ),
            {
                "id": conversation_id,
                "workspace_id": workspace_id,
                "dataset_id": dataset_id,
            },
        )
        await session.execute(
            text(
                "INSERT INTO conversation_turns (id, conversation_id, sequence, "
                "role, content, state) VALUES (:id, :conversation_id, 1, "
                "'assistant', 'The full narrative stays here.', 'complete')"
            ),
            {"id": turn_id, "conversation_id": conversation_id},
        )
        await session.commit()


async def _pin(workspace_id: uuid.UUID, dataset_id: uuid.UUID, visual_id: str):
    return await create_pin(
        workspace_id,
        PinDraft(
            dataset_id=dataset_id,
            conversation_id=None,
            turn_id=None,
            visual_id=visual_id,
            title=f"{visual_id} title",
            original_question="What happened?",
            sql="SELECT 1 AS value",
            widget_spec={"widget": "number", "version": 1},
            prose="A saved explanation.",
            widget_catalog_version="v1",
            skill_version="v1",
            time_reference_mode="as_written",
            created_by=None,
        ),
    )


def test_group_round_trips_order_and_lifecycle_without_mutating_children() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        conversation_id = uuid.uuid4()
        turn_id = uuid.uuid4()
        await _seed(workspace_id, connection_id, dataset_id)
        await _seed_turn(workspace_id, dataset_id, conversation_id, turn_id)
        try:
            first_pin = await _pin(workspace_id, dataset_id, "visual-first")
            second_pin = await _pin(workspace_id, dataset_id, "visual-second")
            assert first_pin.current_version_id and second_pin.current_version_id
            group = await create_kept_answer_group(
                workspace_id=workspace_id,
                dataset_id=dataset_id,
                conversation_id=conversation_id,
                turn_id=turn_id,
                title="Complete answer",
                original_question="What happened?",
                original_markdown="The full narrative stays here.",
                source_provenance={"scope": "2026-08", "semantic_layer": "sl-v1"},
                created_by=None,
                items=[
                    KeptAnswerGroupItemDraft(
                        "visual-second", 1, second_pin.id, second_pin.current_version_id
                    ),
                    KeptAnswerGroupItemDraft(
                        "visual-first", 0, first_pin.id, first_pin.current_version_id
                    ),
                ],
            )
            assert [item.visual_id for item in group.items] == [
                "visual-first",
                "visual-second",
            ]
            assert group.items[0].saved_pin_version_id == first_pin.current_version_id
            assert group.original_markdown == "The full narrative stays here."
            assert group.source_provenance["scope"] == "2026-08"

            with pytest.raises(IntegrityError):
                await create_kept_answer_group(
                    workspace_id=workspace_id,
                    dataset_id=dataset_id,
                    conversation_id=conversation_id,
                    turn_id=turn_id,
                    title="Duplicate live group",
                    original_question="What happened?",
                    original_markdown="Another copy",
                    source_provenance={},
                    created_by=None,
                    items=[
                        KeptAnswerGroupItemDraft(
                            "another-visual",
                            0,
                            first_pin.id,
                            first_pin.current_version_id,
                        )
                    ],
                )

            # The saved source snapshot remains useful after conversation cleanup.
            async with metadata_session() as session:
                await session.execute(
                    text("DELETE FROM conversation_turns WHERE id = :id"),
                    {"id": turn_id},
                )
                await session.commit()
            after_turn_delete = await get_kept_answer_group(workspace_id, group.id)
            assert after_turn_delete is not None
            assert after_turn_delete.conversation_id == conversation_id
            assert after_turn_delete.turn_id is None
            assert len(after_turn_delete.items) == 2

            async with metadata_session() as session:
                await session.execute(
                    text("DELETE FROM conversations WHERE id = :id"),
                    {"id": conversation_id},
                )
                await session.commit()
            after_source_delete = await get_kept_answer_group(workspace_id, group.id)
            assert after_source_delete is not None
            assert after_source_delete.conversation_id is None
            assert after_source_delete.turn_id is None
            assert after_source_delete.original_markdown == group.original_markdown
            assert after_source_delete.source_provenance == group.source_provenance

            archived = await archive_kept_answer_group(workspace_id, group.id)
            assert archived is not None and archived.archived_at is not None
            assert await list_kept_answer_groups(workspace_id) == []
            assert (
                len(await list_kept_answer_groups(workspace_id, include_archived=True))
                == 1
            )

            assert await delete_kept_answer_group(workspace_id, group.id)
            assert await get_kept_answer_group(workspace_id, group.id) is None
            assert (
                await restore_kept_answer_group(
                    workspace_id,
                    group.id,
                    now=datetime.now(UTC) + timedelta(seconds=1),
                )
                == "restored"
            )
            restored = await get_kept_answer_group(workspace_id, group.id)
            assert restored is not None
            assert restored.archived_at is None
            # Group lifecycle never archives or deletes the individual Pins.
            assert await get_pin(workspace_id, first_pin.id) is not None
            assert await get_pin(workspace_id, second_pin.id) is not None
        finally:
            await _cleanup(workspace_id)

    run(scenario())


def test_database_rejects_direct_child_pin_delete_and_group_purge_succeeds() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed(workspace_id, connection_id, dataset_id)
        try:
            pin = await _pin(workspace_id, dataset_id, "protected-visual")
            assert pin.current_version_id
            group = await create_kept_answer_group(
                workspace_id=workspace_id,
                dataset_id=dataset_id,
                conversation_id=None,
                turn_id=None,
                title="Complete answer",
                original_question="Question",
                original_markdown="Narrative that must stay with its visual.",
                source_provenance={},
                created_by=None,
                items=[
                    KeptAnswerGroupItemDraft(
                        "protected-visual", 0, pin.id, pin.current_version_id
                    )
                ],
            )

            with pytest.raises(IntegrityError):
                async with metadata_session() as session:
                    await session.execute(
                        text("DELETE FROM pins WHERE id = :id"), {"id": pin.id}
                    )
                    await session.commit()

            # A failed deferred FK check rolls back the DELETE; group completeness
            # and the child Pin both remain intact.
            persisted_group = await get_kept_answer_group(workspace_id, group.id)
            assert persisted_group is not None
            assert persisted_group.original_markdown == (
                "Narrative that must stay with its visual."
            )
            assert [item.pin_id for item in persisted_group.items] == [pin.id]
            assert await get_pin(workspace_id, pin.id) is not None

            # Explicit group removal deletes its membership but keeps the Pin.
            assert await delete_kept_answer_group(workspace_id, group.id)
            assert await get_kept_answer_group(workspace_id, group.id) is None
            assert await get_pin(workspace_id, pin.id) is not None
        finally:
            await _cleanup(workspace_id)

    run(scenario())


def test_dataset_delete_cascades_complete_kept_answer_graph() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed(workspace_id, connection_id, dataset_id)
        try:
            pin = await _pin(workspace_id, dataset_id, "dataset-visual")
            assert pin.current_version_id
            group = await create_kept_answer_group(
                workspace_id=workspace_id,
                dataset_id=dataset_id,
                conversation_id=None,
                turn_id=None,
                title="Dataset answer",
                original_question="Question",
                original_markdown="Narrative",
                source_provenance={},
                created_by=None,
                items=[
                    KeptAnswerGroupItemDraft(
                        "dataset-visual", 0, pin.id, pin.current_version_id
                    )
                ],
            )

            async with metadata_session() as session:
                await session.execute(
                    text("DELETE FROM datasets WHERE id = :id"), {"id": dataset_id}
                )
                await session.commit()

            async with metadata_session() as session:
                counts = (
                    await session.execute(
                        text(
                            "SELECT "
                            "(SELECT count(*) FROM kept_answer_groups "
                            "WHERE id = :group_id), "
                            "(SELECT count(*) FROM kept_answer_group_items "
                            "WHERE group_id = :group_id), "
                            "(SELECT count(*) FROM pins WHERE id = :pin_id), "
                            "(SELECT count(*) FROM kept_answer_versions "
                            "WHERE id = :version_id)"
                        ),
                        {
                            "group_id": group.id,
                            "pin_id": pin.id,
                            "version_id": pin.current_version_id,
                        },
                    )
                ).one()
            assert tuple(counts) == (0, 0, 0, 0)
        finally:
            await _cleanup(workspace_id)

    run(scenario())


def test_group_rejects_a_recipe_version_owned_by_another_pin() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed(workspace_id, connection_id, dataset_id)
        try:
            first_pin = await _pin(workspace_id, dataset_id, "first")
            second_pin = await _pin(workspace_id, dataset_id, "second")
            assert first_pin.current_version_id and second_pin.current_version_id
            with pytest.raises(ValueError, match="must belong to its item's Pin"):
                await create_kept_answer_group(
                    workspace_id=workspace_id,
                    dataset_id=dataset_id,
                    conversation_id=None,
                    turn_id=None,
                    title="Invalid group",
                    original_question="Question",
                    original_markdown="Answer",
                    source_provenance={},
                    created_by=None,
                    items=[
                        KeptAnswerGroupItemDraft(
                            "first", 0, first_pin.id, second_pin.current_version_id
                        )
                    ],
                )
        finally:
            await _cleanup(workspace_id)

    run(scenario())
