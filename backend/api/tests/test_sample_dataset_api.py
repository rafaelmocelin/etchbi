from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable

from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.api.app import create_app
from backend.shared.db import get_engine, metadata_session


def run_db[T](awaitable: Awaitable[T]) -> T:
    async def runner() -> T:
        get_engine.cache_clear()
        try:
            return await awaitable
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    return asyncio.run(runner())


def _auth(user_id: uuid.UUID, workspace_id: uuid.UUID) -> dict[str, str]:
    return {"x-user-id": str(user_id), "x-workspace-id": str(workspace_id)}


async def _seed_workspace_member(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    role: str,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Sample API', :slug, 'internal')"
            ),
            {"id": workspace_id, "slug": f"sample-api-{workspace_id.hex[:8]}"},
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Sample User', 'x')"
            ),
            {"id": user_id, "email": f"{user_id}@example.com"},
        )
        await session.execute(
            text(
                "INSERT INTO workspace_members (workspace_id, user_id, role)"
                " VALUES (:workspace_id, :user_id, :role)"
            ),
            {"workspace_id": workspace_id, "user_id": user_id, "role": role},
        )
        await session.commit()


async def _cleanup(workspace_id: uuid.UUID, user_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :id"),
            {"id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM users WHERE id = :id"),
            {"id": user_id},
        )
        await session.commit()


def test_admin_provisions_sample_dataset_idempotently() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()

    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    try:
        client = TestClient(create_app())
        first = client.post(
            f"/api/workspaces/{workspace_id}/sample-dataset",
            headers=_auth(user_id, workspace_id),
        )
        assert first.status_code == 201, first.text
        dataset_id = first.json()["dataset_id"]

        second = client.post(
            f"/api/workspaces/{workspace_id}/sample-dataset",
            headers=_auth(user_id, workspace_id),
        )
        assert second.status_code == 201
        assert second.json()["dataset_id"] == dataset_id

        fetched = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}",
            headers=_auth(user_id, workspace_id),
        )
        assert fetched.status_code == 200
        body = fetched.json()
        assert body["is_sample"] is True
        assert body["configurator_state"] == "ready"
        assert body["starter_questions"]
        # Sample datasets are evaluation-only: pinning is off even for admins
        assert body["can_pin"] is False
        assert body["can_chat"] is True
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_member_cannot_provision_sample_dataset() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()

    run_db(_seed_workspace_member(workspace_id, user_id, role="member"))
    try:
        client = TestClient(create_app())
        response = client.post(
            f"/api/workspaces/{workspace_id}/sample-dataset",
            headers=_auth(user_id, workspace_id),
        )
        assert response.status_code == 403
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_keeping_an_answer_on_sample_dataset_returns_inline_error() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()

    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    try:
        client = TestClient(create_app())
        created = client.post(
            f"/api/workspaces/{workspace_id}/sample-dataset",
            headers=_auth(user_id, workspace_id),
        )
        dataset_id = created.json()["dataset_id"]

        async def seed_validated_turn():
            from backend.storage.conversations import (
                AssistantTurnDraft,
                UserTurnDraft,
                append_assistant_turn,
                append_user_turn,
                create_conversation,
            )

            conversation = await create_conversation(
                workspace_id, uuid.UUID(dataset_id)
            )
            await append_user_turn(
                workspace_id,
                conversation.id,
                UserTurnDraft(content="How many orders?"),
            )
            turn = await append_assistant_turn(
                workspace_id,
                conversation.id,
                AssistantTurnDraft(
                    content="There are 42 sample orders.",
                    sql_runs=[
                        {
                            "sql": "SELECT COUNT(*) AS orders FROM orders",
                            "designated": True,
                            "result_sample": [{"orders": 42}],
                            "row_count": 1,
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
            return conversation, turn

        conversation, turn = run_db(seed_validated_turn())

        response = client.post(
            f"/api/workspaces/{workspace_id}/conversations/{conversation.id}"
            f"/turns/{turn.id}/keep",
            headers=_auth(user_id, workspace_id),
        )
        assert response.status_code == 400, response.text
        assert response.json()["code"] == "SampleDatasetRestriction"
    finally:
        run_db(_cleanup(workspace_id, user_id))
