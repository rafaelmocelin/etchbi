from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable

from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.api.app import create_app
from backend.shared.db import get_engine, metadata_session


def _feedback_core(body: dict[str, object]) -> dict[str, object]:
    return {key: value for key, value in body.items() if key != "linked"}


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
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Feedback API', 'feedback-api', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Feedback User', 'x')"
            ),
            {"id": user_id, "email": f"{user_id}@example.com"},
        )
        await session.execute(
            text(
                "INSERT INTO workspace_members (workspace_id, user_id, role)"
                " VALUES (:workspace_id, :user_id, :role)"
            ),
            {
                "workspace_id": workspace_id,
                "user_id": user_id,
                "role": role,
            },
        )
        await session.execute(
            text(
                "INSERT INTO connections "
                "(id, workspace_id, name, host, port, database_name, username,"
                " password_ciphertext, password_nonce, password_key_version)"
                " VALUES (:id, :workspace_id, 'Warehouse', 'db', 5432, 'analytics',"
                " 'readonly', :ciphertext, :nonce, 'v1')"
            ),
            {
                "id": connection_id,
                "workspace_id": workspace_id,
                "ciphertext": b"ct",
                "nonce": b"n",
            },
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
                    :workspace_id,
                    :connection_id,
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
                "workspace_id": workspace_id,
                "connection_id": connection_id,
                "semantic_layer": '{"grain":"daily"}',
                "profiling": '{"row_count":31}',
                "starter_questions": '["What changed last month?"]',
            },
        )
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
                    true,
                    true
                )
                """
            ),
            {
                "dataset_id": dataset_id,
                "user_id": user_id,
                "workspace_id": workspace_id,
            },
        )
        await session.commit()


async def _seed_user(
    user_id: uuid.UUID,
    *,
    email: str | None = None,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Feedback User', 'x')"
            ),
            {"id": user_id, "email": email or f"{user_id}@example.com"},
        )
        await session.commit()


async def _seed_workspace_member(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    role: str = "member",
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspace_members (workspace_id, user_id, role)"
                " VALUES (:workspace_id, :user_id, :role)"
            ),
            {"workspace_id": workspace_id, "user_id": user_id, "role": role},
        )
        await session.commit()


async def _seed_dataset_grant(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    user_id: uuid.UUID,
) -> None:
    async with metadata_session() as session:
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
                    true,
                    true
                )
                """
            ),
            {
                "dataset_id": dataset_id,
                "user_id": user_id,
                "workspace_id": workspace_id,
            },
        )
        await session.commit()


def _cleanup_ids(
    *,
    workspace_ids: list[uuid.UUID],
    user_ids: list[uuid.UUID],
) -> None:
    async def _run() -> None:
        get_engine.cache_clear()
        try:
            async with metadata_session() as session:
                for wid in workspace_ids:
                    await session.execute(
                        text(
                            """
                            DELETE FROM conversation_turns
                            WHERE conversation_id IN (
                                SELECT id
                                FROM conversations
                                WHERE workspace_id = :workspace_id
                            )
                            """
                        ),
                        {"workspace_id": wid},
                    )
                    await session.execute(
                        text(
                            "DELETE FROM conversations"
                            " WHERE workspace_id = :workspace_id"
                        ),
                        {"workspace_id": wid},
                    )
                    await session.execute(
                        text(
                            "DELETE FROM datasets"
                            " WHERE workspace_id = :workspace_id"
                        ),
                        {"workspace_id": wid},
                    )
                    await session.execute(
                        text(
                            "DELETE FROM connections"
                            " WHERE workspace_id = :workspace_id"
                        ),
                        {"workspace_id": wid},
                    )
                    await session.execute(
                        text(
                            "DELETE FROM workspace_members"
                            " WHERE workspace_id = :workspace_id"
                        ),
                        {"workspace_id": wid},
                    )
                    await session.execute(
                        text(
                            "DELETE FROM workspaces WHERE id = :workspace_id"
                        ),
                        {"workspace_id": wid},
                    )
                for uid in user_ids:
                    await session.execute(
                        text("DELETE FROM users WHERE id = :user_id"),
                        {"user_id": uid},
                    )
                await session.commit()
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    asyncio.run(_run())


async def _cleanup(workspace_id: uuid.UUID, user_id: uuid.UUID) -> None:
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
            text(
                "DELETE FROM workspace_members WHERE workspace_id = :workspace_id"
            ),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM users WHERE id = :user_id"),
            {"user_id": user_id},
        )
        await session.commit()


def _auth(user_id: uuid.UUID, workspace_id: uuid.UUID) -> dict[str, str]:
    return {"x-user-id": str(user_id), "x-workspace-id": str(workspace_id)}


def test_submit_feedback_returns_aggregate_and_my_feedback() -> None:
    from backend.storage.conversations import (
        AssistantTurnDraft,
        append_assistant_turn,
        create_conversation,
    )

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        conversation = run_db(create_conversation(workspace_id, dataset_id))
        turn = run_db(
            append_assistant_turn(
                workspace_id,
                conversation.id,
                AssistantTurnDraft(
                    content="Revenue climbed 12% week over week.",
                    sql_runs=[],
                    widget_spec=None,
                    thinking_trace=[],
                    state="complete",
                ),
            )
        )

        client = TestClient(create_app())

        post_response = client.post(
            f"/api/turns/{turn.id}/feedback",
            headers=_auth(user_id, workspace_id),
            json={"rating": 1},
        )
        get_response = client.get(
            f"/api/turns/{turn.id}/feedback",
            headers=_auth(user_id, workspace_id),
        )

        expected = {
            "turn_id": str(turn.id),
            "aggregate": {"positive": 1, "negative": 0},
            "mine": {
                "rating": 1,
                "reason_code": None,
                "comment": None,
            },
        }
        assert post_response.status_code == 200
        assert _feedback_core(post_response.json()) == expected
        assert post_response.json()["linked"]["turn_id"] == str(turn.id)
        assert post_response.json()["linked"]["conversation_id"] == str(
            conversation.id
        )
        assert get_response.status_code == 200
        assert _feedback_core(get_response.json()) == expected
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_submit_feedback_rejects_negative_rating_without_reason() -> None:
    from backend.storage.conversations import (
        AssistantTurnDraft,
        append_assistant_turn,
        create_conversation,
    )

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        conversation = run_db(create_conversation(workspace_id, dataset_id))
        turn = run_db(
            append_assistant_turn(
                workspace_id,
                conversation.id,
                AssistantTurnDraft(
                    content="Revenue climbed 12% week over week.",
                    sql_runs=[],
                    widget_spec=None,
                    thinking_trace=[],
                    state="complete",
                ),
            )
        )

        client = TestClient(create_app())
        response = client.post(
            f"/api/turns/{turn.id}/feedback",
            headers=_auth(user_id, workspace_id),
            json={"rating": -1},
        )

        assert response.status_code == 400
        assert response.json() == {
            "detail": "Negative feedback requires a reason code"
        }
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_submit_feedback_upserts_per_turn_and_user() -> None:
    from backend.storage.conversations import (
        AssistantTurnDraft,
        append_assistant_turn,
        create_conversation,
    )

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        conversation = run_db(create_conversation(workspace_id, dataset_id))
        turn = run_db(
            append_assistant_turn(
                workspace_id,
                conversation.id,
                AssistantTurnDraft(
                    content="Revenue climbed 12% week over week.",
                    sql_runs=[],
                    widget_spec=None,
                    thinking_trace=[],
                    state="complete",
                ),
            )
        )

        client = TestClient(create_app())
        first_response = client.post(
            f"/api/turns/{turn.id}/feedback",
            headers=_auth(user_id, workspace_id),
            json={
                "rating": -1,
                "reason_code": "wrong_number",
                "comment": "This does not match the dashboard.",
            },
        )
        second_response = client.post(
            f"/api/turns/{turn.id}/feedback",
            headers=_auth(user_id, workspace_id),
            json={"rating": 1, "comment": "I rechecked it and the number is correct."},
        )

        assert first_response.status_code == 200
        assert second_response.status_code == 200
        assert _feedback_core(second_response.json()) == {
            "turn_id": str(turn.id),
            "aggregate": {"positive": 1, "negative": 0},
            "mine": {
                "rating": 1,
                "reason_code": None,
                "comment": "I rechecked it and the number is correct.",
            },
        }
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_feedback_route_hides_turn_without_chat_capability() -> None:
    from backend.storage.conversations import (
        AssistantTurnDraft,
        append_assistant_turn,
        create_conversation,
    )

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id, role="viewer"))

    try:
        conversation = run_db(create_conversation(workspace_id, dataset_id))
        turn = run_db(
            append_assistant_turn(
                workspace_id,
                conversation.id,
                AssistantTurnDraft(
                    content="Revenue climbed 12% week over week.",
                    sql_runs=[],
                    widget_spec=None,
                    thinking_trace=[],
                    state="complete",
                ),
            )
        )

        client = TestClient(create_app())
        response = client.get(
            f"/api/turns/{turn.id}/feedback",
            headers=_auth(user_id, workspace_id),
        )

        assert response.status_code == 404
        assert response.json() == {
            "detail": "Assistant turn not found for workspace"
        }
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_feedback_returns_404_for_nonexistent_turn() -> None:
    """GET/POST feedback for a turn that does not exist returns 404."""
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        nonexistent_turn_id = uuid.uuid4()
        client = TestClient(create_app())

        get_response = client.get(
            f"/api/turns/{nonexistent_turn_id}/feedback",
            headers=_auth(user_id, workspace_id),
        )
        post_response = client.post(
            f"/api/turns/{nonexistent_turn_id}/feedback",
            headers=_auth(user_id, workspace_id),
            json={"rating": 1},
        )

        assert get_response.status_code == 404
        assert post_response.status_code == 404
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_feedback_rejects_cross_workspace_access() -> None:
    """A user from workspace A cannot read/submit feedback on a turn in workspace B."""
    from backend.storage.conversations import (
        AssistantTurnDraft,
        append_assistant_turn,
        create_conversation,
    )

    # Setup workspace A with a conversation and turn
    workspace_a = uuid.uuid4()
    user_a = uuid.uuid4()
    conn_a = uuid.uuid4()
    dataset_a = uuid.uuid4()
    run_db(_seed(workspace_a, user_a, conn_a, dataset_a))

    # Setup workspace B with a separate user
    workspace_b = uuid.uuid4()
    user_b = uuid.uuid4()
    conn_b = uuid.uuid4()
    dataset_b = uuid.uuid4()
    run_db(_seed(workspace_b, user_b, conn_b, dataset_b))

    try:
        conversation = run_db(create_conversation(workspace_a, dataset_a))
        turn = run_db(
            append_assistant_turn(
                workspace_a,
                conversation.id,
                AssistantTurnDraft(
                    content="Revenue climbed 12% week over week.",
                    sql_runs=[],
                    widget_spec=None,
                    thinking_trace=[],
                    state="complete",
                ),
            )
        )

        client = TestClient(create_app())

        # user_b from workspace_b trying to GET feedback on workspace_a's turn
        get_response = client.get(
            f"/api/turns/{turn.id}/feedback",
            headers=_auth(user_b, workspace_b),
        )
        # user_b from workspace_b trying to POST feedback on workspace_a's turn
        post_response = client.post(
            f"/api/turns/{turn.id}/feedback",
            headers=_auth(user_b, workspace_b),
            json={"rating": 1},
        )

        assert get_response.status_code == 404
        assert get_response.json() == {
            "detail": "Assistant turn not found for workspace"
        }
        assert post_response.status_code == 404
        assert post_response.json() == get_response.json()
    finally:
        run_db(_cleanup(workspace_a, user_a))
        run_db(_cleanup(workspace_b, user_b))


def test_feedback_hides_turn_without_parent_dataset_access() -> None:
    from backend.storage.conversations import (
        AssistantTurnDraft,
        append_assistant_turn,
        create_conversation,
    )
    from backend.storage.feedback import list_for_turn

    workspace_id = uuid.uuid4()
    owner_id = uuid.uuid4()
    denied_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, owner_id, connection_id, dataset_id))
    run_db(_seed_user(denied_id))
    run_db(_seed_workspace_member(workspace_id, denied_id))

    try:
        conversation = run_db(create_conversation(workspace_id, dataset_id))
        turn = run_db(
            append_assistant_turn(
                workspace_id,
                conversation.id,
                AssistantTurnDraft(
                    content="Protected answer.",
                    sql_runs=[],
                    widget_spec=None,
                    thinking_trace=[],
                    state="complete",
                ),
            )
        )
        client = TestClient(create_app())

        get_response = client.get(
            f"/api/turns/{turn.id}/feedback",
            headers=_auth(denied_id, workspace_id),
        )
        post_response = client.post(
            f"/api/turns/{turn.id}/feedback",
            headers=_auth(denied_id, workspace_id),
            json={"rating": 1},
        )

        assert get_response.status_code == 404
        assert get_response.json() == {
            "detail": "Assistant turn not found for workspace"
        }
        assert post_response.status_code == 404
        assert post_response.json() == get_response.json()
        assert run_db(list_for_turn(workspace_id, turn.id)) == []
    finally:
        _cleanup_ids(
            workspace_ids=[workspace_id],
            user_ids=[owner_id, denied_id],
        )


def test_cross_user_feedback_isolation() -> None:
    """Each user sees only their own mine feedback, but the aggregate includes all."""
    from backend.storage.conversations import (
        AssistantTurnDraft,
        append_assistant_turn,
        create_conversation,
    )
    from backend.storage.feedback import FeedbackDraft, submit_feedback

    workspace_id = uuid.uuid4()
    user_a = uuid.uuid4()
    user_b = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    # Seed workspace with two members
    run_db(_seed(workspace_id, user_a, connection_id, dataset_id))
    run_db(_seed_user(user_b))
    run_db(_seed_workspace_member(workspace_id, user_b, role="member"))
    run_db(_seed_dataset_grant(workspace_id, dataset_id, user_b))

    try:
        conversation = run_db(create_conversation(workspace_id, dataset_id))
        turn = run_db(
            append_assistant_turn(
                workspace_id,
                conversation.id,
                AssistantTurnDraft(
                    content="Revenue climbed 12% week over week.",
                    sql_runs=[],
                    widget_spec=None,
                    thinking_trace=[],
                    state="complete",
                ),
            )
        )

        # User A gives thumbs up, User B gives thumbs down with reason
        run_db(
            submit_feedback(
                workspace_id,
                turn.id,
                FeedbackDraft(
                    submitted_by=user_a,
                    rating=1,
                    reason_code=None,
                    comment=None,
                ),
            )
        )
        run_db(
            submit_feedback(
                workspace_id,
                turn.id,
                FeedbackDraft(
                    submitted_by=user_b,
                    rating=-1,
                    reason_code="wrong_number",
                    comment="Does not match dashboard.",
                ),
            )
        )

        client = TestClient(create_app())

        # User A's GET should show their thumbs-up and combined aggregate
        response_a = client.get(
            f"/api/turns/{turn.id}/feedback",
            headers=_auth(user_a, workspace_id),
        )
        assert response_a.status_code == 200
        body_a = response_a.json()
        assert body_a["aggregate"] == {"positive": 1, "negative": 1}
        assert body_a["mine"] == {"rating": 1, "reason_code": None, "comment": None}

        # User B's GET should show their thumbs-down and the same combined aggregate
        response_b = client.get(
            f"/api/turns/{turn.id}/feedback",
            headers=_auth(user_b, workspace_id),
        )
        assert response_b.status_code == 200
        body_b = response_b.json()
        assert body_b["aggregate"] == {"positive": 1, "negative": 1}
        assert body_b["mine"]["rating"] == -1
        assert body_b["mine"]["reason_code"] == "wrong_number"
        assert body_b["mine"]["comment"] == "Does not match dashboard."
    finally:
        _cleanup_ids(workspace_ids=[workspace_id], user_ids=[user_a, user_b])
