from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import Mock

from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.api.app import create_app
from backend.shared.config import get_settings
from backend.shared.db import get_engine, metadata_session


def run_db[T](coro: Awaitable[T]) -> T:
    async def runner() -> T:
        get_engine.cache_clear()
        try:
            return await coro
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    return asyncio.run(runner())


async def _seed(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    connection_id: uuid.UUID,
    dataset_id: uuid.UUID,
    *,
    role: str = "member",
    dataset_grant: tuple[bool, bool] | None = (True, True),
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Conversation API', 'conversation-api', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Conversation User', 'x')"
            ),
            {"id": user_id, "email": f"{user_id}@example.com"},
        )
        await session.execute(
            text(
                "INSERT INTO workspace_members (workspace_id, user_id, role)"
                " VALUES (:ws, :u, :role)"
            ),
            {"ws": workspace_id, "u": user_id, "role": role},
        )
        await session.execute(
            text(
                "INSERT INTO connections "
                "(id, workspace_id, name, host, port, database_name, username,"
                " password_ciphertext, password_nonce, password_key_version)"
                " VALUES (:id, :ws, 'Warehouse', 'db', 5432, 'etchbi', 'reader',"
                " :ct, :nonce, 'v1')"
            ),
            {"id": connection_id, "ws": workspace_id, "ct": b"ct", "nonce": b"n"},
        )
        await session.execute(
            text(
                """
                INSERT INTO datasets (
                    id,
                    workspace_id,
                    connection_id,
                    schema_name,
                    table_name,
                    kind,
                    semantic_layer,
                    profiling,
                    starter_questions,
                    configurator_state
                ) VALUES (
                    :id,
                    :ws,
                    :conn,
                    'public',
                    'orders',
                    'table',
                    CAST(:semantic_layer AS jsonb),
                    CAST(:profiling AS jsonb),
                    CAST(:starter_questions AS jsonb),
                    'ready'
                )
                """
            ),
            {
                "id": dataset_id,
                "ws": workspace_id,
                "conn": connection_id,
                "semantic_layer": '{"grain":"daily"}',
                "profiling": '{"row_count":31}',
                "starter_questions": '["What changed last month?"]',
            },
        )
        if dataset_grant is not None:
            await session.execute(
                text(
                    """
                    INSERT INTO dataset_members (
                        dataset_id,
                        user_id,
                        workspace_id,
                        can_view,
                        can_chat
                    ) VALUES (
                        :dataset_id,
                        :user_id,
                        :workspace_id,
                        :can_view,
                        :can_chat
                    )
                    """
                ),
                {
                    "dataset_id": dataset_id,
                    "user_id": user_id,
                    "workspace_id": workspace_id,
                    "can_view": dataset_grant[0],
                    "can_chat": dataset_grant[1],
                },
            )
        await session.commit()


async def _cleanup(workspace_id: uuid.UUID, user_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM dashboard_operations WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM dashboards WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM pins WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM dataset_members WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text(
                """
                DELETE FROM conversation_turns
                WHERE conversation_id IN (
                    SELECT id FROM conversations WHERE workspace_id = :ws
                )
                """
            ),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM conversations WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM datasets WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM connections WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM workspace_members WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM users WHERE id = :id"),
            {"id": user_id},
        )
        await session.commit()


async def _seed_additional_dataset(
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
                    kind,
                    semantic_layer,
                    profiling,
                    starter_questions,
                    configurator_state
                ) VALUES (
                    :id,
                    :workspace_id,
                    :connection_id,
                    'restricted',
                    'private_orders',
                    'table',
                    '{}'::jsonb,
                    '{}'::jsonb,
                    '[]'::jsonb,
                    'ready'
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


def _auth(user_id: uuid.UUID, workspace_id: uuid.UUID) -> dict[str, str]:
    return {"x-user-id": str(user_id), "x-workspace-id": str(workspace_id)}


def test_list_dataset_conversations_hides_soft_deleted_rows_for_members() -> None:
    from backend.storage.conversations import create_conversation, soft_delete

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        active_conversation = run_db(create_conversation(workspace_id, dataset_id))
        deleted_conversation = run_db(create_conversation(workspace_id, dataset_id))
        run_db(
            soft_delete(
                workspace_id,
                deleted_conversation.id,
                dataset_id=dataset_id,
            )
        )

        client = TestClient(create_app())
        response = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/conversations",
            headers=_auth(user_id, workspace_id),
        )

        assert response.status_code == 200
        assert response.json() == [
            {
                "id": str(active_conversation.id),
                "workspace_id": str(workspace_id),
                "dataset_id": str(dataset_id),
                "title": None,
                "created_at": active_conversation.created_at.isoformat().replace(
                    "+00:00",
                    "Z",
                ),
                "soft_deleted_at": None,
                "archived_at": None,
            }
        ]
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_list_dataset_conversations_includes_soft_deleted_rows_for_admins() -> None:
    from backend.storage.conversations import create_conversation, soft_delete

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id, role="admin"))

    try:
        active_conversation = run_db(create_conversation(workspace_id, dataset_id))
        deleted_conversation = run_db(create_conversation(workspace_id, dataset_id))
        run_db(
            soft_delete(
                workspace_id,
                deleted_conversation.id,
                dataset_id=dataset_id,
            )
        )

        client = TestClient(create_app())
        response = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/conversations",
            headers=_auth(user_id, workspace_id),
            params={"include_deleted": "true"},
        )

        assert response.status_code == 200
        assert [item["id"] for item in response.json()] == [
            str(deleted_conversation.id),
            str(active_conversation.id),
        ]
        assert response.json()[0]["soft_deleted_at"] is not None
        assert response.json()[1]["soft_deleted_at"] is None
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_conversation_archive_moves_history_out_of_active_list_and_reopens() -> None:
    from backend.storage.conversations import create_conversation

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))
    try:
        conversation = run_db(create_conversation(workspace_id, dataset_id))
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/conversations"
        item = f"/api/workspaces/{workspace_id}/conversations/{conversation.id}"

        archived = client.post(f"{item}/archive", headers=headers)
        assert archived.status_code == 200, archived.text
        assert archived.json()["archived_at"] is not None
        assert client.get(base, headers=headers).json() == []
        recovery = client.get(f"{base}?include_archived=true", headers=headers)
        assert [row["id"] for row in recovery.json()] == [str(conversation.id)]

        reopened = client.post(f"{item}/unarchive", headers=headers)
        assert reopened.status_code == 200, reopened.text
        assert reopened.json()["archived_at"] is None
        assert [row["id"] for row in client.get(base, headers=headers).json()] == [
            str(conversation.id)
        ]
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_list_dataset_conversations_rejects_include_deleted_for_members() -> None:
    from backend.storage.conversations import create_conversation, soft_delete

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        conversation = run_db(create_conversation(workspace_id, dataset_id))
        run_db(
            soft_delete(
                workspace_id,
                conversation.id,
                dataset_id=dataset_id,
            )
        )

        client = TestClient(create_app())
        response = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/conversations",
            headers=_auth(user_id, workspace_id),
            params={"include_deleted": "true"},
        )

        assert response.status_code == 403
        assert response.json() == {
            "detail": "Only admins may include deleted conversations"
        }
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_get_conversation_returns_full_turn_history() -> None:
    from backend.storage.conversations import (
        AssistantTurnDraft,
        UserTurnDraft,
        append_assistant_turn,
        append_user_turn,
        create_conversation,
    )

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(
        _seed(
            workspace_id,
            user_id,
            connection_id,
            dataset_id,
            dataset_grant=(True, False),
        )
    )

    try:
        conversation = run_db(create_conversation(workspace_id, dataset_id))
        run_db(
            append_user_turn(
                workspace_id,
                conversation.id,
                UserTurnDraft(content="How did revenue trend last month?"),
            )
        )
        run_db(
            append_assistant_turn(
                workspace_id,
                conversation.id,
                AssistantTurnDraft(
                    content="Revenue accelerated in the final week.",
                    sql_runs=[],
                    widget_spec=None,
                    thinking_trace=[],
                    follow_ups=[
                        {
                            "label": "Break that down by region",
                            "prefill": "Break revenue down by region.",
                        }
                    ],
                    state="complete",
                ),
            )
        )

        client = TestClient(create_app())
        response = client.get(
            f"/api/workspaces/{workspace_id}/conversations/{conversation.id}",
            headers=_auth(user_id, workspace_id),
        )

        assert response.status_code == 200
        assert response.json()["id"] == str(conversation.id)
        assert [turn["role"] for turn in response.json()["turns"]] == [
            "user",
            "assistant",
        ]
        assert response.json()["turns"][0]["content"] == (
            "How did revenue trend last month?"
        )
        assert response.json()["turns"][1]["content"] == (
            "Revenue accelerated in the final week."
        )
        assert response.json()["turns"][1]["follow_ups"] == [
            {
                "label": "Break that down by region",
                "prefill": "Break revenue down by region.",
            }
        ]
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_get_conversation_returns_each_turns_visuals_and_null_for_a_legacy_turn() -> (
    None
):
    from backend.storage.conversations import (
        AssistantTurnDraft,
        UserTurnDraft,
        append_assistant_turn,
        append_user_turn,
        create_conversation,
    )

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(
        _seed(
            workspace_id,
            user_id,
            connection_id,
            dataset_id,
            dataset_grant=(True, False),
        )
    )
    visual: dict[str, Any] = {
        "id": "answer",
        "title": "Revenue",
        "sql": "SELECT 1 AS revenue",
        "chart": {"type": "number", "y": ["revenue"]},
        "query_id": "q-1",
        "widget_spec": {"widget": "single_number", "version": 1},
    }

    try:
        conversation = run_db(create_conversation(workspace_id, dataset_id))
        for question, answer, visuals in (
            ("Before visual blocks?", "Revenue was 1.", None),
            ("After?", "Revenue was 1.\n\n[[visual:answer]]", [visual]),
        ):
            run_db(
                append_user_turn(
                    workspace_id, conversation.id, UserTurnDraft(content=question)
                )
            )
            run_db(
                append_assistant_turn(
                    workspace_id,
                    conversation.id,
                    AssistantTurnDraft(
                        content=answer,
                        sql_runs=[],
                        widget_spec=visual["widget_spec"] if visuals else None,
                        visuals=visuals,
                        thinking_trace=[],
                        state="complete",
                    ),
                )
            )

        response = TestClient(create_app()).get(
            f"/api/workspaces/{workspace_id}/conversations/{conversation.id}",
            headers=_auth(user_id, workspace_id),
        )

        assert response.status_code == 200
        turns = response.json()["turns"]
        assert [turn["visuals"] for turn in turns] == [None, None, None, [visual]]
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_get_conversation_returns_404_without_dataset_view_grant() -> None:
    from backend.storage.conversations import create_conversation

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(
        _seed(
            workspace_id,
            user_id,
            connection_id,
            dataset_id,
            dataset_grant=None,
        )
    )

    try:
        conversation = run_db(create_conversation(workspace_id, dataset_id))

        client = TestClient(create_app())
        response = client.get(
            f"/api/workspaces/{workspace_id}/conversations/{conversation.id}",
            headers=_auth(user_id, workspace_id),
        )

        assert response.status_code == 404
        assert response.json() == {"detail": "Conversation not found for workspace"}
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_get_conversation_returns_404_from_other_workspace() -> None:
    from backend.storage.conversations import create_conversation

    workspace_a = uuid.uuid4()
    user_a = uuid.uuid4()
    connection_a = uuid.uuid4()
    dataset_a = uuid.uuid4()
    workspace_b = uuid.uuid4()
    user_b = uuid.uuid4()
    connection_b = uuid.uuid4()
    dataset_b = uuid.uuid4()
    run_db(_seed(workspace_a, user_a, connection_a, dataset_a))
    run_db(_seed(workspace_b, user_b, connection_b, dataset_b))

    try:
        conversation = run_db(create_conversation(workspace_a, dataset_a))

        client = TestClient(create_app())
        response = client.get(
            f"/api/workspaces/{workspace_b}/conversations/{conversation.id}",
            headers=_auth(user_b, workspace_b),
        )

        assert response.status_code == 404
        assert response.json() == {"detail": "Conversation not found for workspace"}
    finally:
        run_db(_cleanup(workspace_a, user_a))
        run_db(_cleanup(workspace_b, user_b))


def test_delete_conversation_soft_deletes_the_row() -> None:
    from backend.storage.conversations import create_conversation

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        conversation = run_db(create_conversation(workspace_id, dataset_id))

        client = TestClient(create_app())
        delete_response = client.delete(
            f"/api/workspaces/{workspace_id}/conversations/{conversation.id}",
            headers=_auth(user_id, workspace_id),
        )
        list_response = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/conversations",
            headers=_auth(user_id, workspace_id),
        )

        assert delete_response.status_code == 204
        assert delete_response.text == ""
        assert list_response.status_code == 200
        assert list_response.json() == []
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_delete_conversation_hides_wrong_dataset_and_does_not_mutate() -> None:
    from backend.storage.conversations import create_conversation, get_conversation

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    allowed_dataset_id = uuid.uuid4()
    restricted_dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, allowed_dataset_id))
    run_db(
        _seed_additional_dataset(
            workspace_id,
            connection_id,
            restricted_dataset_id,
        )
    )

    try:
        conversation = run_db(create_conversation(workspace_id, restricted_dataset_id))

        response = TestClient(create_app()).delete(
            f"/api/workspaces/{workspace_id}/conversations/{conversation.id}",
            headers=_auth(user_id, workspace_id),
        )

        stored = run_db(get_conversation(workspace_id, conversation.id))
        assert response.status_code == 404
        assert response.json() == {"detail": "Conversation not found for workspace"}
        assert stored is not None
        assert stored.soft_deleted_at is None
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_delete_conversation_is_idempotent_and_preserves_deletion_time() -> None:
    from backend.storage.conversations import create_conversation, list_for_dataset

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        conversation = run_db(create_conversation(workspace_id, dataset_id))
        client = TestClient(create_app())
        path = f"/api/workspaces/{workspace_id}/conversations/{conversation.id}"

        first = client.delete(path, headers=_auth(user_id, workspace_id))
        first_deleted_at = run_db(
            list_for_dataset(workspace_id, dataset_id, include_deleted=True)
        )[0].soft_deleted_at
        second = client.delete(path, headers=_auth(user_id, workspace_id))
        second_deleted_at = run_db(
            list_for_dataset(workspace_id, dataset_id, include_deleted=True)
        )[0].soft_deleted_at

        assert first.status_code == 204
        assert second.status_code == 204
        assert first_deleted_at is not None
        assert second_deleted_at == first_deleted_at
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_restore_conversation_reactivates_recent_soft_delete() -> None:
    from backend.storage.conversations import create_conversation, soft_delete

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    deleted_at = datetime.now(UTC)
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        conversation = run_db(create_conversation(workspace_id, dataset_id))
        run_db(
            soft_delete(
                workspace_id,
                conversation.id,
                dataset_id=dataset_id,
                deleted_at=deleted_at,
            )
        )

        client = TestClient(create_app())
        restore_response = client.post(
            f"/api/workspaces/{workspace_id}/conversations/{conversation.id}/restore",
            headers=_auth(user_id, workspace_id),
        )
        list_response = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/conversations",
            headers=_auth(user_id, workspace_id),
        )

        assert restore_response.status_code == 200
        assert restore_response.json()["id"] == str(conversation.id)
        assert restore_response.json()["soft_deleted_at"] is None
        assert [item["id"] for item in list_response.json()] == [str(conversation.id)]
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_restore_conversation_hides_wrong_dataset_and_does_not_mutate() -> None:
    from backend.storage.conversations import (
        create_conversation,
        list_for_dataset,
        soft_delete,
    )

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    allowed_dataset_id = uuid.uuid4()
    restricted_dataset_id = uuid.uuid4()
    deleted_at = datetime.now(UTC)
    run_db(_seed(workspace_id, user_id, connection_id, allowed_dataset_id))
    run_db(
        _seed_additional_dataset(
            workspace_id,
            connection_id,
            restricted_dataset_id,
        )
    )

    try:
        conversation = run_db(create_conversation(workspace_id, restricted_dataset_id))
        run_db(
            soft_delete(
                workspace_id,
                conversation.id,
                dataset_id=restricted_dataset_id,
                deleted_at=deleted_at,
            )
        )

        response = TestClient(create_app()).post(
            f"/api/workspaces/{workspace_id}/conversations/{conversation.id}/restore",
            headers=_auth(user_id, workspace_id),
        )

        rows = run_db(
            list_for_dataset(
                workspace_id,
                restricted_dataset_id,
                include_deleted=True,
            )
        )
        assert response.status_code == 404
        assert response.json() == {"detail": "Conversation not found for workspace"}
        assert len(rows) == 1
        assert rows[0].soft_deleted_at == deleted_at
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_restore_conversation_returns_gone_after_thirty_days() -> None:
    from backend.storage.conversations import create_conversation, soft_delete

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    deleted_at = datetime.now(UTC) - timedelta(days=31)
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        conversation = run_db(create_conversation(workspace_id, dataset_id))
        run_db(
            soft_delete(
                workspace_id,
                conversation.id,
                dataset_id=dataset_id,
                deleted_at=deleted_at,
            )
        )

        client = TestClient(create_app())
        response = client.post(
            f"/api/workspaces/{workspace_id}/conversations/{conversation.id}/restore",
            headers=_auth(user_id, workspace_id),
        )

        assert response.status_code == 410
        assert response.json() == {"detail": "Conversation can no longer be restored"}
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_restore_conversation_is_idempotent() -> None:
    from backend.storage.conversations import create_conversation, soft_delete

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        conversation = run_db(create_conversation(workspace_id, dataset_id))
        run_db(
            soft_delete(
                workspace_id,
                conversation.id,
                dataset_id=dataset_id,
            )
        )
        client = TestClient(create_app())
        path = f"/api/workspaces/{workspace_id}/conversations/{conversation.id}/restore"

        first = client.post(path, headers=_auth(user_id, workspace_id))
        second = client.post(path, headers=_auth(user_id, workspace_id))

        assert first.status_code == 200
        assert second.status_code == 200
        assert first.json()["soft_deleted_at"] is None
        assert second.json()["soft_deleted_at"] is None
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_revoked_dataset_access_applies_on_the_next_lifecycle_request() -> None:
    from backend.storage.conversations import create_conversation, get_conversation

    async def revoke_access(
        workspace_id: uuid.UUID,
        user_id: uuid.UUID,
        dataset_id: uuid.UUID,
    ) -> None:
        async with metadata_session() as session:
            await session.execute(
                text(
                    "DELETE FROM dataset_members "
                    "WHERE workspace_id = :workspace_id "
                    "AND user_id = :user_id AND dataset_id = :dataset_id"
                ),
                {
                    "workspace_id": workspace_id,
                    "user_id": user_id,
                    "dataset_id": dataset_id,
                },
            )
            await session.commit()

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        conversation = run_db(create_conversation(workspace_id, dataset_id))
        client = TestClient(create_app())
        path = f"/api/workspaces/{workspace_id}/conversations/{conversation.id}"

        assert client.get(path, headers=_auth(user_id, workspace_id)).status_code == 200
        run_db(revoke_access(workspace_id, user_id, dataset_id))
        denied_get = client.get(path, headers=_auth(user_id, workspace_id))
        denied_delete = client.delete(path, headers=_auth(user_id, workspace_id))

        assert denied_get.status_code == 404
        assert denied_delete.status_code == 404
        stored = run_db(get_conversation(workspace_id, conversation.id))
        assert stored is not None
        assert stored.soft_deleted_at is None
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_anonymous_lifecycle_requests_do_not_reveal_existence(monkeypatch) -> None:
    """Non-enumeration must hold in both auth modes, not just the local one.

    ``Settings`` loads a CWD-relative ``.env``, so an unpinned version of this
    test asserts 403 when pytest runs from the repository root (the dev
    bootstrap identity is present, and the Workspace-scope check rejects the
    path) and 401 when it runs from ``backend/`` as ``make test`` and CI do.
    The contract under test is not the code itself: it is that an existing and
    a missing Conversation are indistinguishable. Pin each mode and assert it.
    """
    from backend.storage.conversations import create_conversation

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        conversation = run_db(create_conversation(workspace_id, dataset_id))

        for bootstrap_identity, expected_status in (
            # Production-like: no bootstrap identity, so the request is
            # anonymous and stops at the auth boundary.
            (None, 401),
            # Dev/local: the bootstrap identity resolves, and the request is
            # rejected because its Workspace does not match the path.
            (
                (
                    "22222222-2222-2222-2222-222222222222",
                    "11111111-1111-1111-1111-111111111111",
                ),
                403,
            ),
        ):
            bootstrap_user, bootstrap_workspace = bootstrap_identity or ("", "")
            monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", bootstrap_user)
            monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", bootstrap_workspace)
            get_settings.cache_clear()
            try:
                client = TestClient(create_app())
                responses = [
                    client.delete(
                        f"/api/workspaces/{workspace_id}"
                        f"/conversations/{conversation_id}"
                    )
                    for conversation_id in (conversation.id, uuid.uuid4())
                ]

                assert responses[0].status_code == expected_status
                assert responses[1].status_code == expected_status
                assert responses[0].json() == responses[1].json()
            finally:
                get_settings.cache_clear()
    finally:
        get_settings.cache_clear()
        run_db(_cleanup(workspace_id, user_id))


def test_viewer_delete_denial_reaches_privacy_safe_resolver_telemetry(
    monkeypatch,
) -> None:
    from backend.storage.conversations import create_conversation, get_conversation

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(
        _seed(
            workspace_id,
            user_id,
            connection_id,
            dataset_id,
            role="viewer",
            dataset_grant=(True, True),
        )
    )

    try:
        conversation = run_db(create_conversation(workspace_id, dataset_id))
        denial_log = Mock()
        monkeypatch.setattr(
            "backend.permissions.conversation_access.logger.info",
            denial_log,
        )

        response = TestClient(create_app()).delete(
            f"/api/workspaces/{workspace_id}/conversations/{conversation.id}",
            headers=_auth(user_id, workspace_id),
        )

        assert response.status_code == 404
        assert response.json() == {"detail": "Conversation not found for workspace"}
        stored = run_db(get_conversation(workspace_id, conversation.id))
        assert stored is not None
        assert stored.soft_deleted_at is None
        denial_log.assert_called_once_with(
            "conversation_authorization_denied",
            extra={
                "authorization_action": "delete",
                "required_dataset_access": "chat",
                "required_workspace_capability": "chat_dataset",
                "route_category": "conversation",
            },
        )
        serialized_log = str(denial_log.call_args)
        assert str(workspace_id) not in serialized_log
        assert str(user_id) not in serialized_log
        assert str(dataset_id) not in serialized_log
        assert str(conversation.id) not in serialized_log
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_admin_can_delete_and_restore_without_an_explicit_dataset_grant() -> None:
    from backend.storage.conversations import create_conversation

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(
        _seed(
            workspace_id,
            user_id,
            connection_id,
            dataset_id,
            role="admin",
            dataset_grant=None,
        )
    )

    try:
        conversation = run_db(create_conversation(workspace_id, dataset_id))
        client = TestClient(create_app())
        path = f"/api/workspaces/{workspace_id}/conversations/{conversation.id}"

        deleted = client.delete(path, headers=_auth(user_id, workspace_id))
        restored = client.post(
            f"{path}/restore",
            headers=_auth(user_id, workspace_id),
        )

        assert deleted.status_code == 204
        assert restored.status_code == 200
        assert restored.json()["soft_deleted_at"] is None
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_first_user_message_derives_title_once(monkeypatch) -> None:
    from backend.agents.tests.doubles import StubPool
    from backend.shared.config import get_settings

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    monkeypatch.setenv("ETCHBI_MODEL_FAKE", "1")
    get_settings.cache_clear()

    try:
        import backend.api.routes.chat as chat_route

        monkeypatch.setattr(
            chat_route,
            "build_customer_pool",
            lambda: StubPool(rows=[{"smoke_test_ok": 1}]),
        )

        client = TestClient(create_app())
        create_response = client.post(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/conversations",
            headers=_auth(user_id, workspace_id),
        )
        conversation_id = create_response.json()["id"]

        with client.stream(
            "POST",
            f"/api/workspaces/{workspace_id}/conversations/{conversation_id}/messages",
            headers=_auth(user_id, workspace_id),
            json={"content": "HELLO, revenue!! for THIS quarter please now"},
        ) as response:
            _ = "".join(response.iter_text())
        assert response.status_code == 200

        with client.stream(
            "POST",
            f"/api/workspaces/{workspace_id}/conversations/{conversation_id}/messages",
            headers=_auth(user_id, workspace_id),
            json={"content": "Different title should never win"},
        ) as response:
            _ = "".join(response.iter_text())
        assert response.status_code == 200

        list_response = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/conversations",
            headers=_auth(user_id, workspace_id),
        )

        assert list_response.status_code == 200
        assert list_response.json()[0]["title"] == (
            "HELLO, revenue!! for THIS quarter please now"
        )
    finally:
        get_settings.cache_clear()
        run_db(_cleanup(workspace_id, user_id))


def test_create_conversation_returns_403_for_view_only_dataset_grant() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(
        _seed(
            workspace_id,
            user_id,
            connection_id,
            dataset_id,
            dataset_grant=(True, False),
        )
    )

    try:
        client = TestClient(create_app())
        response = client.post(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/conversations",
            headers=_auth(user_id, workspace_id),
        )

        assert response.status_code == 403
        assert response.json() == {
            "code": "PermissionDenied",
            "detail": "Missing dataset access: chat",
        }
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_create_conversation_allows_admin_without_dataset_grant() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(
        _seed(
            workspace_id,
            user_id,
            connection_id,
            dataset_id,
            role="admin",
            dataset_grant=None,
        )
    )

    try:
        client = TestClient(create_app())
        response = client.post(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/conversations",
            headers=_auth(user_id, workspace_id),
        )

        assert response.status_code == 201
        assert response.json()["dataset_id"] == str(dataset_id)
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_punctuation_only_first_message_does_not_allow_later_title_overwrite(
    monkeypatch,
) -> None:
    from backend.agents.tests.doubles import StubPool
    from backend.shared.config import get_settings

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    monkeypatch.setenv("ETCHBI_MODEL_FAKE", "1")
    get_settings.cache_clear()

    try:
        import backend.api.routes.chat as chat_route

        monkeypatch.setattr(
            chat_route,
            "build_customer_pool",
            lambda: StubPool(rows=[{"smoke_test_ok": 1}]),
        )

        client = TestClient(create_app())
        create_response = client.post(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/conversations",
            headers=_auth(user_id, workspace_id),
        )
        conversation_id = create_response.json()["id"]

        with client.stream(
            "POST",
            f"/api/workspaces/{workspace_id}/conversations/{conversation_id}/messages",
            headers=_auth(user_id, workspace_id),
            json={"content": "!!! ... ???"},
        ) as response:
            _ = "".join(response.iter_text())
        assert response.status_code == 200

        with client.stream(
            "POST",
            f"/api/workspaces/{workspace_id}/conversations/{conversation_id}/messages",
            headers=_auth(user_id, workspace_id),
            json={"content": "This should not become the title"},
        ) as response:
            _ = "".join(response.iter_text())
        assert response.status_code == 200

        list_response = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/conversations",
            headers=_auth(user_id, workspace_id),
        )

        assert list_response.status_code == 200
        assert list_response.json()[0]["title"] is None
    finally:
        get_settings.cache_clear()
        run_db(_cleanup(workspace_id, user_id))


def test_stream_message_returns_404_for_view_only_dataset_grant() -> None:
    from backend.storage.conversations import create_conversation

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(
        _seed(
            workspace_id,
            user_id,
            connection_id,
            dataset_id,
            dataset_grant=(True, False),
        )
    )

    try:
        conversation = run_db(create_conversation(workspace_id, dataset_id))
        client = TestClient(create_app())

        response = client.post(
            f"/api/workspaces/{workspace_id}/conversations/{conversation.id}/messages",
            headers=_auth(user_id, workspace_id),
            json={"content": "What changed?"},
        )

        assert response.status_code == 404
        assert response.json() == {"detail": "Conversation not found for workspace"}
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_applied_context_lists_and_corrects_and_forgets_memory() -> None:
    from backend.context.preferences import make_memory_entry, merge_memory
    from backend.storage.conversation_memory import save_structured_memory
    from backend.storage.conversations import create_conversation

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        conversation = run_db(create_conversation(workspace_id, dataset_id))
        entry = make_memory_entry(
            key="timezone",
            category="assumption",
            content="Reporting uses UTC",
            source_turn_id="turn-0",
            source_turn_sequence=0,
            dataset_id=str(dataset_id),
            semantic_layer_version="etag-1",
        )
        memory = merge_memory(None, new_entries=[entry], new_raw_turns=[])
        run_db(
            save_structured_memory(
                workspace_id,
                conversation.id,
                memory,
                expected_version=0,
            )
        )

        client = TestClient(create_app())
        listed = client.get(
            f"/api/workspaces/{workspace_id}/conversations/{conversation.id}/memory",
            headers=_auth(user_id, workspace_id),
        )
        applied = client.get(
            f"/api/workspaces/{workspace_id}/conversations/{conversation.id}/applied-context",
            headers=_auth(user_id, workspace_id),
        )
        assert listed.status_code == 200
        assert applied.status_code == 200
        assert listed.json()["entries"][0]["content"] == "Reporting uses UTC"
        assert applied.json()["selected"][0]["content"] == "Reporting uses UTC"

        corrected = client.post(
            f"/api/workspaces/{workspace_id}/conversations/{conversation.id}/memory/"
            f"{entry.entry_id}/correct",
            headers=_auth(user_id, workspace_id),
            json={"content": "Reporting uses America/New_York"},
        )
        assert corrected.status_code == 200
        assert corrected.json()["content"] == "Reporting uses America/New_York"
        new_id = corrected.json()["entry_id"]

        forgotten = client.post(
            f"/api/workspaces/{workspace_id}/conversations/{conversation.id}/memory/"
            f"{new_id}/forget",
            headers=_auth(user_id, workspace_id),
        )
        assert forgotten.status_code == 204
        after = client.get(
            f"/api/workspaces/{workspace_id}/conversations/{conversation.id}/memory",
            headers=_auth(user_id, workspace_id),
        )
        assert after.status_code == 200
        assert after.json()["entries"] == []
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_keep_turn_creates_private_report_and_is_idempotent() -> None:
    from backend.storage.conversations import (
        AssistantTurnDraft,
        UserTurnDraft,
        append_assistant_turn,
        append_user_turn,
        create_conversation,
    )

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id, role="admin"))
    try:
        conversation = run_db(create_conversation(workspace_id, dataset_id))
        run_db(
            append_user_turn(
                workspace_id,
                conversation.id,
                UserTurnDraft(content="How many orders?"),
            )
        )
        rows = [{"orders": 42}]
        turn = run_db(
            append_assistant_turn(
                workspace_id,
                conversation.id,
                AssistantTurnDraft(
                    content="There were 42 orders.",
                    sql_runs=[
                        {
                            "sql": "SELECT COUNT(*) AS orders FROM orders",
                            "designated": True,
                            "result_sample": rows,
                        }
                    ],
                    widget_spec={
                        "widget": "single_number",
                        "version": 1,
                        "eyebrow": "Metric",
                        "label": "Orders",
                        "value": "42",
                        "value_key": "orders",
                    },
                    thinking_trace=[],
                    state="complete",
                    semantic_layer_version="semantic-v1",
                    context_policy_version="quality-v1",
                ),
            )
        )

        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        missing = client.get(
            f"/api/workspaces/{workspace_id}/conversations/{conversation.id}/canvas",
            headers=headers,
        )
        assert missing.status_code == 404
        path = (
            f"/api/workspaces/{workspace_id}/conversations/{conversation.id}"
            f"/turns/{turn.id}/keep"
        )
        first = client.post(path, headers=headers)
        assert first.status_code == 201, first.text
        body = first.json()
        # Keep saves the Answer on its own: no report, tile or operation.
        assert body["created_report"] is False
        assert body["report_id"] is None
        assert body["tile_id"] is None
        assert body["operation_id"] is None
        assert body["run_continuation"] is False
        assert body["title"]
        second = client.post(path, headers=headers)
        assert second.status_code == 201, second.text
        assert second.json()["pin_id"] == body["pin_id"]
        assert second.json()["created_report"] is False
        assert second.json()["run_continuation"] is False

        detail = client.get(
            f"/api/workspaces/{workspace_id}/conversations/{conversation.id}",
            headers=headers,
        )
        assert detail.status_code == 200
        assistant = next(
            item for item in detail.json()["turns"] if item["role"] == "assistant"
        )
        assert assistant["keep_eligible"] is True

        # Still no report: Keep never creates one.
        canvas = client.get(
            f"/api/workspaces/{workspace_id}/conversations/{conversation.id}/canvas",
            headers=headers,
        )
        assert canvas.status_code == 404
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_conversation_detail_returns_scoped_undo_receipt_beyond_recent_turns() -> None:
    from backend.storage.conversations import (
        AssistantTurnDraft,
        append_assistant_turn,
        create_conversation,
    )
    from backend.storage.dashboards import (
        DashboardDraft,
        create_dashboard,
        set_authoring_conversation,
    )

    workspace_id, user_id, connection_id, dataset_id = (uuid.uuid4() for _ in range(4))
    other_workspace_id, other_user_id, other_connection_id, other_dataset_id = (
        uuid.uuid4() for _ in range(4)
    )
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id, role="admin"))
    run_db(
        _seed(
            other_workspace_id,
            other_user_id,
            other_connection_id,
            other_dataset_id,
            role="admin",
        )
    )
    try:
        conversation = run_db(create_conversation(workspace_id, dataset_id))
        dashboard = run_db(
            create_dashboard(
                workspace_id,
                DashboardDraft(dataset_id, "Receipt report", user_id),
            )
        )
        run_db(set_authoring_conversation(workspace_id, dashboard.id, conversation.id))

        operation_id = uuid.uuid4()
        stale_id = uuid.uuid4()
        foreign_operation_id = uuid.uuid4()
        first = run_db(
            append_assistant_turn(
                workspace_id,
                conversation.id,
                AssistantTurnDraft(
                    content="Report edited.",
                    sql_runs=[],
                    widget_spec=None,
                    thinking_trace=[],
                    state="complete",
                    operation_ids=[operation_id, stale_id, foreign_operation_id],
                ),
            )
        )
        for index in range(6):
            run_db(
                append_assistant_turn(
                    workspace_id,
                    conversation.id,
                    AssistantTurnDraft(
                        content=f"Ordinary answer {index}.",
                        sql_runs=[],
                        widget_spec=None,
                        thinking_trace=[],
                        state="complete",
                    ),
                )
            )

        other_conversation = run_db(create_conversation(workspace_id, dataset_id))
        other_dashboard = run_db(
            create_dashboard(
                workspace_id,
                DashboardDraft(dataset_id, "Other report", user_id),
            )
        )
        run_db(
            set_authoring_conversation(
                workspace_id, other_dashboard.id, other_conversation.id
            )
        )
        foreign_conversation = run_db(
            create_conversation(other_workspace_id, other_dataset_id)
        )
        foreign_dashboard = run_db(
            create_dashboard(
                other_workspace_id,
                DashboardDraft(other_dataset_id, "Foreign report", other_user_id),
            )
        )
        run_db(
            set_authoring_conversation(
                other_workspace_id, foreign_dashboard.id, foreign_conversation.id
            )
        )

        async def add_undone_operations() -> None:
            async with metadata_session() as session:
                await session.execute(
                    text(
                        "INSERT INTO dashboard_operations "
                        "(id, workspace_id, dashboard_id, conversation_id, seq, "
                        "op_type, status, source, summary) "
                        "VALUES (:id, :ws, :dashboard, :conversation, 1, "
                        "'report_edited', 'undone', 'ai', 'Edited report')"
                    ),
                    {
                        "id": operation_id,
                        "ws": workspace_id,
                        "dashboard": dashboard.id,
                        "conversation": conversation.id,
                    },
                )
                await session.execute(
                    text(
                        "INSERT INTO dashboard_operations "
                        "(id, workspace_id, dashboard_id, conversation_id, seq, "
                        "op_type, status, source, summary) "
                        "VALUES (:id, :ws, :dashboard, :conversation, 1, "
                        "'report_edited', 'undone', 'ai', 'Edited report')"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "ws": workspace_id,
                        "dashboard": other_dashboard.id,
                        "conversation": other_conversation.id,
                    },
                )
                await session.execute(
                    text(
                        "INSERT INTO dashboard_operations "
                        "(id, workspace_id, dashboard_id, conversation_id, seq, "
                        "op_type, status, source, summary) "
                        "VALUES (:id, :ws, :dashboard, :conversation, 1, "
                        "'report_edited', 'undone', 'ai', 'Edited report')"
                    ),
                    {
                        "id": foreign_operation_id,
                        "ws": other_workspace_id,
                        "dashboard": foreign_dashboard.id,
                        "conversation": foreign_conversation.id,
                    },
                )
                await session.commit()

        run_db(add_undone_operations())
        response = TestClient(create_app()).get(
            f"/api/workspaces/{workspace_id}/conversations/{conversation.id}",
            headers=_auth(user_id, workspace_id),
        )
        assert response.status_code == 200, response.text
        body = response.json()
        turn = next(item for item in body["turns"] if item["id"] == str(first.id))
        assert turn["operation_ids"] == [str(operation_id)]
        assert body["undone_operation_ids"] == [str(operation_id)]
        assert all(
            item["operation_ids"] == []
            for item in body["turns"]
            if item["id"] != str(first.id)
        )
    finally:
        run_db(_cleanup(workspace_id, user_id))
        run_db(_cleanup(other_workspace_id, other_user_id))


def test_keep_one_visual_of_an_answer_and_the_decisions_per_visual() -> None:
    from backend.storage.conversations import (
        AssistantTurnDraft,
        UserTurnDraft,
        append_assistant_turn,
        append_user_turn,
        create_conversation,
    )

    def kpi(label: str, key: str, value: int) -> dict[str, object]:
        return {
            "widget": "single_number",
            "version": 1,
            "eyebrow": "Metric",
            "label": label,
            "value": str(value),
            "value_key": key,
        }

    def run(
        query_id: str, sql: str, rows: list[dict[str, object]]
    ) -> dict[str, object]:
        return {
            "query_id": query_id,
            "sql": sql,
            "designated": True,
            "row_count": len(rows),
            "result_sample": rows,
        }

    def visual(visual_id: str, title: str, key: str, value: int, sql: str):
        return {
            "id": visual_id,
            "title": title,
            "sql": sql,
            "chart": {},
            "query_id": f"q-{visual_id}",
            "widget_spec": kpi(title, key, value),
        }

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id, role="admin"))
    try:
        conversation = run_db(create_conversation(workspace_id, dataset_id))
        run_db(
            append_user_turn(
                workspace_id, conversation.id, UserTurnDraft(content="How are orders?")
            )
        )
        turn = run_db(
            append_assistant_turn(
                workspace_id,
                conversation.id,
                AssistantTurnDraft(
                    content=(
                        "42 orders.\n\n[[visual:answer]]\n\nNorth led.\n\n"
                        "[[visual:north]]\n\nNo returns.\n\n[[visual:returns]]"
                    ),
                    sql_runs=[
                        run("q-answer", "SELECT 42 AS orders", [{"orders": 42}]),
                        run("q-north", "SELECT 7 AS north", [{"north": 7}]),
                        run("q-returns", "SELECT 0 AS returns WHERE false", []),
                    ],
                    widget_spec=kpi("Orders", "orders", 42),
                    visuals=[
                        visual("answer", "Orders", "orders", 42, "SELECT 42 AS orders"),
                        visual("north", "North", "north", 7, "SELECT 7 AS north"),
                        visual(
                            "returns",
                            "Returns",
                            "returns",
                            0,
                            "SELECT 0 AS returns WHERE false",
                        ),
                    ],
                    thinking_trace=[],
                    state="complete",
                    semantic_layer_version="semantic-v1",
                    context_policy_version="quality-v1",
                ),
            )
        )
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        path = (
            f"/api/workspaces/{workspace_id}/conversations/{conversation.id}"
            f"/turns/{turn.id}/keep"
        )

        detail = client.get(
            f"/api/workspaces/{workspace_id}/conversations/{conversation.id}",
            headers=headers,
        )
        assistant = next(
            item for item in detail.json()["turns"] if item["role"] == "assistant"
        )
        decisions = assistant["visual_keep"]
        assert decisions["answer"] == {"eligible": True, "reason": None}
        assert decisions["north"]["eligible"] is True
        assert decisions["returns"]["eligible"] is False
        assert "no rows" in decisions["returns"]["reason"]
        assert assistant["keep_eligible"] is True

        north = client.post(path, headers=headers, json={"visual_id": "north"})
        assert north.status_code == 201, north.text
        again = client.post(path, headers=headers, json={"visual_id": "north"})
        assert again.json()["pin_id"] == north.json()["pin_id"]
        assert north.json()["title"] == "North"
        answer = client.post(path, headers=headers)
        assert answer.status_code == 201, answer.text
        assert answer.json()["pin_id"] != north.json()["pin_id"]

        refused = client.post(path, headers=headers, json={"visual_id": "returns"})
        assert refused.status_code == 422
        assert refused.json()["detail"] == decisions["returns"]["reason"]
        gone = client.post(path, headers=headers, json={"visual_id": "gone"})
        assert gone.status_code == 422
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_keep_turn_freezes_a_visible_percent_kpi_with_a_pts_pill() -> None:
    """Conversations Keep must freeze the live 0.36% conversion KPI, not 422."""
    from backend.storage.conversations import (
        AssistantTurnDraft,
        UserTurnDraft,
        append_assistant_turn,
        append_user_turn,
        create_conversation,
    )

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id, role="admin"))
    try:
        conversation = run_db(create_conversation(workspace_id, dataset_id))
        run_db(
            append_user_turn(
                workspace_id,
                conversation.id,
                UserTurnDraft(content="what's the latest conversion rate?"),
            )
        )
        rows = [{"rate": 0.0036, "prior_rate": 0.0026}]
        turn = run_db(
            append_assistant_turn(
                workspace_id,
                conversation.id,
                AssistantTurnDraft(
                    content="Latest conversion is 0.36%.",
                    sql_runs=[
                        {
                            "sql": "SELECT rate, prior_rate FROM t",
                            "designated": True,
                            "result_sample": rows,
                        }
                    ],
                    widget_spec={
                        "widget": "single_number",
                        "version": 1,
                        "eyebrow": "Conversion",
                        "label": "Click-to-FTD conversion rate",
                        "value": "0.36%",
                        "value_key": "rate",
                        "format": "percent",
                        "comparison": {
                            "direction": "up",
                            "delta": "+0.10 pts (+35.7%)",
                            "label": "vs prior 7 days",
                            "baseline_key": "prior_rate",
                        },
                    },
                    thinking_trace=[],
                    state="complete",
                    semantic_layer_version="semantic-v1",
                    context_policy_version="quality-v1",
                ),
            )
        )

        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        listed = client.get(
            f"/api/workspaces/{workspace_id}/conversations/{conversation.id}",
            headers=headers,
        )
        assert listed.status_code == 200
        assistant = next(
            item for item in listed.json()["turns"] if item["role"] == "assistant"
        )
        assert assistant["keep_eligible"] is True

        kept = client.post(
            f"/api/workspaces/{workspace_id}/conversations/{conversation.id}"
            f"/turns/{turn.id}/keep",
            headers=headers,
        )
        assert kept.status_code == 201, kept.text
        body = kept.json()
        assert body["created_report"] is False
        assert body["pin_id"]
    finally:
        run_db(_cleanup(workspace_id, user_id))
