from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable

from sqlalchemy import text

from backend.shared.db import get_engine, metadata_session


def run_feedback_test[T](awaitable: Awaitable[T]) -> T:
    async def runner() -> T:
        get_engine.cache_clear()
        try:
            return await awaitable
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    return asyncio.run(runner())


async def _seed_workspace(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Feedback', 'feedback', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.commit()


async def _seed_user(user_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO users (id, email, display_name, hashed_password)
                VALUES (:id, :email, 'Feedback User', 'hashed')
                """
            ),
            {
                "id": user_id,
                "email": f"{user_id}@example.com",
            },
        )
        await session.commit()


async def _seed_connection(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO connections (
                    id,
                    workspace_id,
                    name,
                    host,
                    port,
                    database_name,
                    username,
                    password_ciphertext,
                    password_nonce,
                    password_key_version
                ) VALUES (
                    :id,
                    :workspace_id,
                    'Warehouse',
                    'warehouse.internal',
                    5432,
                    'analytics',
                    'readonly',
                    :password_ciphertext,
                    :password_nonce,
                    'v1'
                )
                """
            ),
            {
                "id": connection_id,
                "workspace_id": workspace_id,
                "password_ciphertext": b"ciphertext",
                "password_nonce": b"nonce",
            },
        )
        await session.commit()


async def _seed_dataset(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    dataset_id: uuid.UUID,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO datasets (
                    id,
                    workspace_id,
                    connection_id,
                    schema_name,
                    table_name,
                    kind
                ) VALUES (
                    :id,
                    :workspace_id,
                    :connection_id,
                    'sales',
                    'orders',
                    'table'
                )
                """
            ),
            {
                "id": dataset_id,
                "workspace_id": workspace_id,
                "connection_id": connection_id,
            },
        )
        await session.commit()


async def _cleanup_workspace(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                DELETE FROM conversation_turns
                WHERE conversation_id IN (
                    SELECT id FROM conversations WHERE workspace_id = :workspace_id
                )
                """
            ),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM conversations WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM datasets WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM connections WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.commit()


async def _cleanup_user(user_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM users WHERE id = :user_id"),
            {"user_id": user_id},
        )
        await session.commit()


def test_submit_feedback_upserts_per_turn_and_user() -> None:
    from backend.storage.conversations import (
        AssistantTurnDraft,
        append_assistant_turn,
        create_conversation,
    )
    from backend.storage.feedback import (
        FeedbackDraft,
        get_for_turn_and_user,
        list_for_turn,
        submit_feedback,
    )

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        user_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_user(user_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        try:
            conversation = await create_conversation(workspace_id, dataset_id)
            turn = await append_assistant_turn(
                workspace_id,
                conversation.id,
                AssistantTurnDraft(
                    content="Revenue is up 18% week over week.",
                    sql_runs=[],
                    widget_spec=None,
                    thinking_trace=[],
                    state="complete",
                ),
            )

            created = await submit_feedback(
                workspace_id,
                turn.id,
                FeedbackDraft(
                    submitted_by=user_id,
                    rating=-1,
                    reason_code="wrong_number",
                    comment="This does not match the dashboard.",
                ),
            )
            updated = await submit_feedback(
                workspace_id,
                turn.id,
                FeedbackDraft(
                    submitted_by=user_id,
                    rating=1,
                    reason_code=None,
                    comment="I rechecked it and the number is correct.",
                ),
            )

            mine = await get_for_turn_and_user(workspace_id, turn.id, user_id)
            rows = await list_for_turn(workspace_id, turn.id)

            assert created.turn_id == turn.id
            assert created.conversation_id == conversation.id
            assert updated.id == created.id
            assert mine == updated
            assert rows == [updated]
            assert updated.rating == 1
            assert updated.reason_code is None
            assert updated.comment == "I rechecked it and the number is correct."
        finally:
            await _cleanup_workspace(workspace_id)
            await _cleanup_user(user_id)

    run_feedback_test(scenario())
