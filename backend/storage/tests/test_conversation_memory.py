from __future__ import annotations

import uuid

import pytest

from backend.context.preferences import make_memory_entry, merge_memory
from backend.shared.db import metadata_session
from backend.storage.tests.test_conversations import (
    _cleanup_workspace,
    _seed_connection,
    _seed_dataset,
    _seed_workspace,
    run_conversations_test,
)


def test_structured_memory_round_trip_scope_and_optimistic_versioning() -> None:
    from backend.storage.conversation_memory import (
        correct_conversation_memory,
        forget_conversation_memory,
        load_structured_memory,
        save_structured_memory,
    )
    from backend.storage.conversations import create_conversation

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        try:
            conversation = await create_conversation(workspace_id, dataset_id)
            initial = await load_structured_memory(workspace_id, conversation.id)

            assert initial is not None
            assert initial.storage_version == 0
            assert initial.memory.through_turn_sequence == -1
            assert await load_structured_memory(uuid.uuid4(), conversation.id) is None

            entry = make_memory_entry(
                key="timezone",
                category="assumption",
                content="Reporting uses UTC",
                source_turn_id="turn-0",
                source_turn_sequence=0,
                dataset_id=str(dataset_id),
                semantic_layer_version="etag-1",
            )
            memory = merge_memory(
                initial.memory,
                new_entries=[entry],
                new_raw_turns=[],
            )
            saved = await save_structured_memory(
                workspace_id,
                conversation.id,
                memory,
                expected_version=initial.storage_version,
            )

            assert saved is not None and saved != "version_conflict"
            assert saved.storage_version == 1

            loaded = await load_structured_memory(workspace_id, conversation.id)
            assert loaded == saved
            assert (
                await save_structured_memory(
                    workspace_id,
                    conversation.id,
                    memory,
                    expected_version=0,
                )
                == "version_conflict"
            )

            corrected = await correct_conversation_memory(
                workspace_id,
                conversation.id,
                entry_id=entry.entry_id,
                content="Reporting uses America/New_York",
                source_turn_id="turn-1",
                source_turn_sequence=1,
                semantic_layer_version="etag-1",
            )
            assert corrected is not None and corrected != "version_conflict"
            active = [item for item in corrected.memory.entries if item.active]
            assert len(active) == 1
            assert active[0].content == "Reporting uses America/New_York"
            assert active[0].supersedes == entry.entry_id

            forgotten = await forget_conversation_memory(
                workspace_id,
                conversation.id,
                active[0].entry_id,
            )
            assert forgotten is not None and forgotten != "version_conflict"
            assert all(not item.active for item in forgotten.memory.entries)

            wrong_scope = merge_memory(
                None,
                new_entries=[
                    make_memory_entry(
                        key="timezone",
                        category="assumption",
                        content="Reporting uses UTC",
                        source_turn_id="turn-0",
                        source_turn_sequence=0,
                        dataset_id=str(uuid.uuid4()),
                        semantic_layer_version="etag-1",
                    )
                ],
                new_raw_turns=[],
            )
            with pytest.raises(
                ValueError,
                match="cannot cross Dataset scope",
            ):
                await save_structured_memory(
                    workspace_id,
                    conversation.id,
                    wrong_scope,
                    expected_version=1,
                )
        finally:
            await _cleanup_workspace(workspace_id)

    run_conversations_test(scenario())


async def _seed_user(user_id: uuid.UUID) -> None:
    from sqlalchemy import text

    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO users (id, email, display_name, hashed_password)
                VALUES (:id, :email, 'Memory User', 'hashed')
                """
            ),
            {"id": user_id, "email": f"{user_id}@example.com"},
        )
        await session.commit()


def test_write_explicit_memory_quoted_refuse_supersede_and_forget() -> None:
    from backend.context.preferences import MemoryRefused
    from backend.storage.conversation_memory import (
        forget_conversation_memory,
        write_explicit_memory,
    )
    from backend.storage.conversations import create_conversation

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        actor_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)
        await _seed_user(actor_id)

        try:
            conversation = await create_conversation(workspace_id, dataset_id)
            with pytest.raises(MemoryRefused, match="Quoted") as refused:
                await write_explicit_memory(
                    workspace_id,
                    conversation.id,
                    dataset_id=dataset_id,
                    key="time-grain",
                    category="preference",
                    content="use completed weeks",
                    scope_kind="conversation",
                    user_content='The docs say "use completed weeks".',
                    source_turn_id=str(uuid.uuid4()),
                    source_turn_sequence=1,
                    semantic_layer_version="etag-1",
                    actor_id=actor_id,
                )
            assert refused.value.retryable is False

            first = await write_explicit_memory(
                workspace_id,
                conversation.id,
                dataset_id=dataset_id,
                key="time-grain",
                category="preference",
                content="use completed weeks for this report",
                scope_kind="conversation",
                user_content="For this report, use completed weeks.",
                source_turn_id=str(uuid.uuid4()),
                source_turn_sequence=1,
                semantic_layer_version="etag-1",
                actor_id=actor_id,
                supersedes_entry_id="",
            )
            active = [item for item in first.memory.entries if item.active]
            assert len(active) == 1
            assert active[0].key == "time-grain"
            assert active[0].source_user_text == "For this report, use completed weeks."

            correction = await write_explicit_memory(
                workspace_id,
                conversation.id,
                dataset_id=dataset_id,
                key="time-grain",
                category="preference",
                content="Use calendar weeks for this report's time grain "
                "(not completed weeks).",
                scope_kind="conversation",
                user_content="Use calendar weeks instead.",
                source_turn_id=str(uuid.uuid4()),
                source_turn_sequence=2,
                semantic_layer_version="etag-1",
                actor_id=actor_id,
                supersedes_entry_id=active[0].entry_id,
            )
            corrected = [item for item in correction.memory.entries if item.active]
            assert len(corrected) == 1
            assert corrected[0].supersedes == active[0].entry_id
            assert corrected[0].source_user_text == "Use calendar weeks instead."

            forgotten = await forget_conversation_memory(
                workspace_id,
                conversation.id,
                corrected[0].entry_id,
                actor_id=actor_id,
            )
            assert forgotten is not None and forgotten != "version_conflict"
            assert all(not item.active for item in forgotten.memory.entries)
        finally:
            await _cleanup_workspace(workspace_id)

    run_conversations_test(scenario())


def test_user_dataset_memory_follows_the_actor_across_conversations() -> None:
    from backend.storage.conversation_memory import (
        forget_conversation_memory,
        load_structured_memory,
        write_explicit_memory,
    )
    from backend.storage.conversations import create_conversation, set_archived

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        actor_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)
        await _seed_user(actor_id)

        try:
            origin = await create_conversation(workspace_id, dataset_id)
            other = await create_conversation(workspace_id, dataset_id)
            saved = await write_explicit_memory(
                workspace_id,
                origin.id,
                dataset_id=dataset_id,
                key="exclude-tests",
                category="preference",
                content="always exclude test accounts",
                scope_kind="user_dataset",
                user_content="Always exclude test accounts.",
                source_turn_id=str(uuid.uuid4()),
                source_turn_sequence=1,
                semantic_layer_version="etag-1",
                actor_id=actor_id,
            )
            active = [item for item in saved.memory.entries if item.active]
            assert len(active) == 1
            assert active[0].scope_kind == "user_dataset"
            assert active[0].conversation_id == str(origin.id)

            without_actor = await load_structured_memory(workspace_id, other.id)
            assert without_actor is not None
            assert without_actor.memory.entries == []

            loaded = await load_structured_memory(
                workspace_id, other.id, actor_id=actor_id
            )
            assert loaded is not None
            found = [
                item
                for item in loaded.memory.entries
                if item.entry_id == active[0].entry_id
            ]
            assert found and found[0].active
            assert found[0].conversation_id == str(origin.id)

            await set_archived(
                workspace_id, origin.id, dataset_id=dataset_id, archived=True
            )
            archived_context = await load_structured_memory(
                workspace_id, other.id, actor_id=actor_id
            )
            assert archived_context is not None
            assert not any(
                item.entry_id == active[0].entry_id
                for item in archived_context.memory.entries
            )
            own_context = await load_structured_memory(
                workspace_id, origin.id, actor_id=actor_id
            )
            assert own_context is not None
            assert any(
                item.entry_id == active[0].entry_id
                for item in own_context.memory.entries
            )
            await set_archived(
                workspace_id, origin.id, dataset_id=dataset_id, archived=False
            )
            reopened_context = await load_structured_memory(
                workspace_id, other.id, actor_id=actor_id
            )
            assert reopened_context is not None
            assert any(
                item.entry_id == active[0].entry_id
                for item in reopened_context.memory.entries
            )

            forgotten = await forget_conversation_memory(
                workspace_id,
                other.id,
                active[0].entry_id,
                actor_id=actor_id,
            )
            assert forgotten is not None and forgotten != "version_conflict"
            origin_after = await load_structured_memory(
                workspace_id, origin.id, actor_id=actor_id
            )
            assert origin_after is not None
            origin_entry = next(
                item
                for item in origin_after.memory.entries
                if item.entry_id == active[0].entry_id
            )
            assert origin_entry.deleted_at is not None
            assert not origin_entry.active
        finally:
            await _cleanup_workspace(workspace_id)

    run_conversations_test(scenario())
