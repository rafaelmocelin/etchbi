from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable
from datetime import UTC, date, datetime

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
                " VALUES (:id, 'Datasets', 'datasets', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Datasets User', 'x')"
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
        await session.commit()


async def _seed_additional_workspace_member(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    role: str,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Datasets User', 'x')"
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


async def _seed_dataset_grant(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    can_view: bool,
    can_chat: bool,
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
                    :can_view,
                    :can_chat
                )
                """
            ),
            {
                "dataset_id": dataset_id,
                "user_id": user_id,
                "workspace_id": workspace_id,
                "can_view": can_view,
                "can_chat": can_chat,
            },
        )
        await session.commit()


async def _cleanup_workspace_member(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM audit_log_entries WHERE workspace_id = :workspace_id"),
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
            text("DELETE FROM workspace_members WHERE workspace_id = :workspace_id"),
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


async def _finalize_dataset(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                UPDATE datasets
                SET semantic_layer = CAST(:semantic_layer AS jsonb),
                    quality_score = 8,
                    starter_questions = CAST(:starter_questions AS jsonb),
                    configurator_state = 'ready'
                WHERE workspace_id = :workspace_id
                  AND id = :dataset_id
                """
            ),
            {
                "workspace_id": workspace_id,
                "dataset_id": dataset_id,
                "semantic_layer": '{"table_purpose":"Sales orders"}',
                "starter_questions": '["What changed in order volume last month?"]',
            },
        )
        await session.commit()


async def _set_configurator_state(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    state: str,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                UPDATE datasets
                SET configurator_state = :state
                WHERE workspace_id = :workspace_id
                  AND id = :dataset_id
                """
            ),
            {
                "workspace_id": workspace_id,
                "dataset_id": dataset_id,
                "state": state,
            },
        )
        await session.commit()


async def _mark_dataset_admin_only(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                UPDATE datasets
                SET admin_only = true
                WHERE workspace_id = :workspace_id
                  AND id = :dataset_id
                """
            ),
            {
                "workspace_id": workspace_id,
                "dataset_id": dataset_id,
            },
        )
        await session.commit()


async def _soft_delete_dataset(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                UPDATE datasets
                SET soft_deleted_at = :deleted_at
                WHERE workspace_id = :workspace_id
                  AND id = :dataset_id
                """
            ),
            {
                "workspace_id": workspace_id,
                "dataset_id": dataset_id,
                "deleted_at": DELETED_AT,
            },
        )
        await session.commit()


DELETED_AT = datetime(2026, 5, 1, tzinfo=UTC)


async def _seed_dashboard(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    *,
    soft_deleted: bool = False,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO dashboards (
                    id, workspace_id, dataset_id, title, visibility, soft_deleted_at
                ) VALUES (
                    :id, :workspace_id, :dataset_id, 'Revenue', 'dataset',
                    :soft_deleted_at
                )
                """
            ),
            {
                "id": uuid.uuid4(),
                "workspace_id": workspace_id,
                "dataset_id": dataset_id,
                "soft_deleted_at": DELETED_AT if soft_deleted else None,
            },
        )
        await session.commit()


async def _seed_pin(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    *,
    soft_deleted: bool = False,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO pins (
                    id, workspace_id, dataset_id,
                    title, original_question, sql,
                    widget_catalog_version, skill_version, time_reference_mode,
                    soft_deleted_at
                ) VALUES (
                    :id, :workspace_id, :dataset_id,
                    'Revenue last 30d', 'What was revenue last 30d?', 'SELECT 1',
                    'v1', 'analytics-viz/v3', 'rolling',
                    :soft_deleted_at
                )
                """
            ),
            {
                "id": uuid.uuid4(),
                "workspace_id": workspace_id,
                "dataset_id": dataset_id,
                "soft_deleted_at": DELETED_AT if soft_deleted else None,
            },
        )
        await session.commit()


async def _seed_conversation_with_turn(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    *,
    conversation_created_at: datetime,
    turn_created_at: datetime | None,
    soft_deleted: bool = False,
) -> None:
    conversation_id = uuid.uuid4()
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO conversations (
                    id, workspace_id, dataset_id, created_at, soft_deleted_at
                ) VALUES (
                    :id, :workspace_id, :dataset_id, :created_at, :soft_deleted_at
                )
                """
            ),
            {
                "id": conversation_id,
                "workspace_id": workspace_id,
                "dataset_id": dataset_id,
                "created_at": conversation_created_at,
                "soft_deleted_at": DELETED_AT if soft_deleted else None,
            },
        )
        if turn_created_at is not None:
            await session.execute(
                text(
                    """
                    INSERT INTO conversation_turns (
                        id, conversation_id, sequence, role, content, state, created_at
                    ) VALUES (
                        :id, :conversation_id, 1, 'user', 'Trend?', 'complete',
                        :created_at
                    )
                    """
                ),
                {
                    "id": uuid.uuid4(),
                    "conversation_id": conversation_id,
                    "created_at": turn_created_at,
                },
            )
        await session.commit()


async def _set_dataset_columns(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    *,
    semantic_layer: str,
    profiling: str,
    is_sample: bool = False,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                UPDATE datasets
                SET semantic_layer = CAST(:semantic_layer AS jsonb),
                    profiling = CAST(:profiling AS jsonb),
                    is_sample = :is_sample
                WHERE workspace_id = :workspace_id
                  AND id = :dataset_id
                """
            ),
            {
                "workspace_id": workspace_id,
                "dataset_id": dataset_id,
                "semantic_layer": semantic_layer,
                "profiling": profiling,
                "is_sample": is_sample,
            },
        )
        await session.commit()


def _auth_headers(user_id: uuid.UUID, workspace_id: uuid.UUID) -> dict[str, str]:
    return {
        "x-user-id": str(user_id),
        "x-workspace-id": str(workspace_id),
    }


def test_post_datasets_creates_pending_dataset() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    run_db(_seed_connection(workspace_id, connection_id))
    try:
        client = TestClient(create_app())

        response = client.post(
            f"/api/workspaces/{workspace_id}/datasets",
            headers=_auth_headers(user_id, workspace_id),
            json={
                "connection_id": str(connection_id),
                "schema_name": "sales",
                "table_name": "orders",
                "kind": "table",
            },
        )

        assert response.status_code == 201
        assert response.json()["workspace_id"] == str(workspace_id)
        assert response.json()["connection_id"] == str(connection_id)
        assert response.json()["schema_name"] == "sales"
        assert response.json()["table_name"] == "orders"
        assert response.json()["kind"] == "table"
        assert response.json()["configurator_state"] == "pending"
    finally:
        run_db(_cleanup_workspace_member(workspace_id, user_id))


def test_configurator_model_hint_and_setup_preflight(monkeypatch) -> None:
    from backend.agents import model_config
    from backend.storage.configurator_sessions import get_resumable_session

    workspace_id, user_id, connection_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    run_db(_seed_connection(workspace_id, connection_id))
    try:
        settings = model_config.get_settings().model_copy(
            update={
                "etchbi_llm_provider": "opper",
                "opper_api_key": None,
                "etchbi_model_provider_locked": False,
            }
        )
        monkeypatch.setattr(model_config, "get_settings", lambda: settings)
        monkeypatch.delenv("ETCHBI_MODEL_FAKE", raising=False)
        client = TestClient(create_app())
        base = f"/api/workspaces/{workspace_id}"
        headers = _auth_headers(user_id, workspace_id)
        payload = {
            "connection_id": str(connection_id),
            "schema_name": "sales",
            "table_name": "orders",
            "kind": "table",
            "for_configuration": True,
        }

        def connection():
            return client.get(f"{base}/connections", headers=headers).json()[0]

        # A stale picker must not leave a pending Dataset when setup is missing.
        for locked, owner in ((False, "workspace"), (True, "installation")):
            settings = settings.model_copy(
                update={"etchbi_model_provider_locked": locked}
            )
            assert connection()["model_setup"] == owner
            blocked = client.post(f"{base}/datasets", headers=headers, json=payload)
            assert blocked.status_code == 409
            assert blocked.json()["detail"]["model_setup"] == owner

        # A role-based Bedrock install needs no static AWS keys.
        settings = settings.model_copy(
            update={
                "etchbi_llm_provider": "bedrock",
                "etchbi_bedrock_model_id": "synthetic-model",
                "aws_region": "us-east-1",
            }
        )
        assert "model_setup" not in connection()
        created = client.post(f"{base}/datasets", headers=headers, json=payload)
        assert created.status_code == 201
        dataset_id = uuid.UUID(created.json()["id"])

        # If access disappears after creation, leave a resumable Dataset and
        # never claim a controller lease or ask a provider for a completion.
        settings = settings.model_copy(update={"etchbi_llm_provider": "opper"})
        path = f"{base}/datasets/{dataset_id}"
        assert client.get(path, headers=headers).json()["model_setup"] == "installation"
        start = client.post(f"{path}/configurator/start", headers=headers)
        assert start.status_code == 409
        assert start.json()["detail"]["model_setup"] == "installation"
        assert run_db(get_resumable_session(workspace_id, dataset_id)) is None
    finally:
        run_db(_cleanup_workspace_member(workspace_id, user_id))


def test_post_datasets_returns_conflict_for_duplicate_table() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    run_db(_seed_connection(workspace_id, connection_id))
    try:
        client = TestClient(create_app())
        payload = {
            "connection_id": str(connection_id),
            "schema_name": "sales",
            "table_name": "orders",
            "kind": "table",
        }

        first = client.post(
            f"/api/workspaces/{workspace_id}/datasets",
            headers=_auth_headers(user_id, workspace_id),
            json=payload,
        )
        second = client.post(
            f"/api/workspaces/{workspace_id}/datasets",
            headers=_auth_headers(user_id, workspace_id),
            json=payload,
        )

        assert first.status_code == 201
        assert second.status_code == 409
    finally:
        run_db(_cleanup_workspace_member(workspace_id, user_id))


def test_get_dataset_returns_finalized_dataset_details() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    run_db(_seed_connection(workspace_id, connection_id))
    try:
        client = TestClient(create_app())

        created = client.post(
            f"/api/workspaces/{workspace_id}/datasets",
            headers=_auth_headers(user_id, workspace_id),
            json={
                "connection_id": str(connection_id),
                "schema_name": "sales",
                "table_name": "orders",
                "kind": "table",
            },
        )
        assert created.status_code == 201

        dataset_id = uuid.UUID(created.json()["id"])
        run_db(_finalize_dataset(workspace_id, dataset_id))

        response = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}",
            headers=_auth_headers(user_id, workspace_id),
        )

        assert response.status_code == 200
        assert response.json()["id"] == str(dataset_id)
        assert response.json()["configurator_state"] == "ready"
        assert response.json()["quality_score"] == 8
        assert response.json()["starter_questions"] == [
            "What changed in order volume last month?"
        ]
        assert response.headers["etag"]
        assert response.json()["semantic_layer"] == {
            "version": 1,
            "table": {"purpose": "Sales orders"},
            "columns": [],
            "glossary": {},
        }
        assert response.json()["can_view_trace"] is True
        assert response.json()["can_chat"] is True
        assert response.json()["can_manage_access"] is True
        assert response.json()["dataset_refresh_paused"] is False
        assert response.json()["analysis_readiness"]["decision"] == "allow"
        assert response.json()["analysis_readiness"]["test_mode"] is False
    finally:
        run_db(_cleanup_workspace_member(workspace_id, user_id))


def test_get_dataset_marks_admin_only_capabilities_false_for_granted_members() -> None:
    workspace_id = uuid.uuid4()
    admin_user_id = uuid.uuid4()
    member_user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, admin_user_id, role="admin"))
    run_db(
        _seed_additional_workspace_member(
            workspace_id,
            member_user_id,
            role="member",
        )
    )
    run_db(_seed_connection(workspace_id, connection_id))
    try:
        client = TestClient(create_app())

        created = client.post(
            f"/api/workspaces/{workspace_id}/datasets",
            headers=_auth_headers(admin_user_id, workspace_id),
            json={
                "connection_id": str(connection_id),
                "schema_name": "sales",
                "table_name": "orders",
                "kind": "table",
            },
        )
        assert created.status_code == 201

        dataset_id = uuid.UUID(created.json()["id"])
        run_db(
            _seed_dataset_grant(
                workspace_id,
                dataset_id,
                member_user_id,
                can_view=True,
                can_chat=True,
            )
        )
        response = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}",
            headers=_auth_headers(member_user_id, workspace_id),
        )

        assert response.status_code == 200
        assert response.json()["can_view_trace"] is False
        assert response.json()["can_chat"] is True
        assert response.json()["can_manage_access"] is False
    finally:
        run_db(_cleanup_workspace_member(workspace_id, admin_user_id))
        run_db(_cleanup_workspace_member(workspace_id, member_user_id))


def test_ops_admin_only_dataset_is_hidden_from_granted_members() -> None:
    workspace_id = uuid.uuid4()
    admin_user_id = uuid.uuid4()
    member_user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, admin_user_id, role="admin"))
    run_db(
        _seed_additional_workspace_member(
            workspace_id,
            member_user_id,
            role="member",
        )
    )
    run_db(_seed_connection(workspace_id, connection_id))
    try:
        client = TestClient(create_app())

        created = client.post(
            f"/api/workspaces/{workspace_id}/datasets",
            headers=_auth_headers(admin_user_id, workspace_id),
            json={
                "connection_id": str(connection_id),
                "schema_name": "sales",
                "table_name": "orders",
                "kind": "table",
            },
        )
        assert created.status_code == 201

        dataset_id = uuid.UUID(created.json()["id"])
        run_db(_mark_dataset_admin_only(workspace_id, dataset_id))
        run_db(
            _seed_dataset_grant(
                workspace_id,
                dataset_id,
                member_user_id,
                can_view=True,
                can_chat=True,
            )
        )

        admin_list_response = client.get(
            f"/api/workspaces/{workspace_id}/datasets",
            headers=_auth_headers(admin_user_id, workspace_id),
        )
        member_list_response = client.get(
            f"/api/workspaces/{workspace_id}/datasets",
            headers=_auth_headers(member_user_id, workspace_id),
        )
        member_get_response = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}",
            headers=_auth_headers(member_user_id, workspace_id),
        )

        assert admin_list_response.status_code == 200
        assert [item["table_name"] for item in admin_list_response.json()] == ["orders"]
        assert member_list_response.status_code == 200
        assert member_list_response.json() == []
        assert member_get_response.status_code == 403
    finally:
        run_db(_cleanup_workspace_member(workspace_id, admin_user_id))
        run_db(_cleanup_workspace_member(workspace_id, member_user_id))


def test_put_dataset_access_rejects_admin_only_ops_dataset() -> None:
    workspace_id = uuid.uuid4()
    admin_user_id = uuid.uuid4()
    member_user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, admin_user_id, role="admin"))
    run_db(
        _seed_additional_workspace_member(
            workspace_id,
            member_user_id,
            role="member",
        )
    )
    run_db(_seed_connection(workspace_id, connection_id))
    try:
        client = TestClient(create_app())

        created = client.post(
            f"/api/workspaces/{workspace_id}/datasets",
            headers=_auth_headers(admin_user_id, workspace_id),
            json={
                "connection_id": str(connection_id),
                "schema_name": "sales",
                "table_name": "orders",
                "kind": "table",
            },
        )
        assert created.status_code == 201

        dataset_id = uuid.UUID(created.json()["id"])
        run_db(_mark_dataset_admin_only(workspace_id, dataset_id))

        response = client.put(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/access/{member_user_id}",
            headers=_auth_headers(admin_user_id, workspace_id),
            json={"can_view": True, "can_chat": True},
        )

        assert response.status_code == 400
        assert response.json() == {
            "detail": "Admin-only datasets cannot have member grants."
        }
    finally:
        run_db(_cleanup_workspace_member(workspace_id, admin_user_id))
        run_db(_cleanup_workspace_member(workspace_id, member_user_id))


def test_list_datasets_includes_connection_id_for_client_side_filtering() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    run_db(_seed_connection(workspace_id, connection_id))
    try:
        client = TestClient(create_app())

        created = client.post(
            f"/api/workspaces/{workspace_id}/datasets",
            headers=_auth_headers(user_id, workspace_id),
            json={
                "connection_id": str(connection_id),
                "schema_name": "sales",
                "table_name": "orders",
                "kind": "table",
            },
        )
        assert created.status_code == 201

        response = client.get(
            f"/api/workspaces/{workspace_id}/datasets",
            headers=_auth_headers(user_id, workspace_id),
        )

        assert response.status_code == 200
        assert response.json() == [
            {
                "id": created.json()["id"],
                "connection_id": str(connection_id),
                "table_name": "orders",
                "schema_name": "sales",
                "connection_name": "Warehouse",
                "configurator_state": "pending",
                "row_count": None,
                "has_drift": False,
                "is_sample": False,
                "column_count": None,
                "column_names": [],
                "dashboard_count": 0,
                "pin_count": 0,
                "can_chat": True,
                "last_opened_at": None,
            }
        ]
    finally:
        run_db(_cleanup_workspace_member(workspace_id, user_id))


def _create_dataset(
    client: TestClient,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    connection_id: uuid.UUID,
    table_name: str,
) -> uuid.UUID:
    created = client.post(
        f"/api/workspaces/{workspace_id}/datasets",
        headers=_auth_headers(user_id, workspace_id),
        json={
            "connection_id": str(connection_id),
            "schema_name": "sales",
            "table_name": table_name,
            "kind": "table",
        },
    )
    assert created.status_code == 201
    return uuid.UUID(created.json()["id"])


def _list_datasets_by_table(
    client: TestClient,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
) -> dict[str, dict[str, object]]:
    response = client.get(
        f"/api/workspaces/{workspace_id}/datasets",
        headers=_auth_headers(user_id, workspace_id),
    )
    assert response.status_code == 200
    return {item["table_name"]: item for item in response.json()}


def test_list_datasets_reports_usage_counts_and_last_opened_at() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    run_db(_seed_connection(workspace_id, connection_id))
    try:
        client = TestClient(create_app())
        used_id = _create_dataset(
            client, workspace_id, user_id, connection_id, "orders"
        )
        _create_dataset(client, workspace_id, user_id, connection_id, "customers")

        run_db(_seed_dashboard(workspace_id, used_id))
        run_db(_seed_pin(workspace_id, used_id))
        run_db(_seed_pin(workspace_id, used_id))
        run_db(
            _seed_conversation_with_turn(
                workspace_id,
                used_id,
                conversation_created_at=datetime(2026, 1, 1, tzinfo=UTC),
                turn_created_at=datetime(2026, 3, 9, 17, 45, tzinfo=UTC),
            )
        )

        items = _list_datasets_by_table(client, workspace_id, user_id)

        assert items["orders"]["dashboard_count"] == 1
        assert items["orders"]["pin_count"] == 2
        assert items["orders"]["last_opened_at"] == "2026-03-09T17:45:00Z"
        assert items["customers"]["dashboard_count"] == 0
        assert items["customers"]["pin_count"] == 0
        assert items["customers"]["last_opened_at"] is None
    finally:
        run_db(_cleanup_workspace_member(workspace_id, user_id))


def test_list_datasets_excludes_soft_deleted_usage_from_counts() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    run_db(_seed_connection(workspace_id, connection_id))
    try:
        client = TestClient(create_app())
        dataset_id = _create_dataset(
            client,
            workspace_id,
            user_id,
            connection_id,
            "orders",
        )

        run_db(_seed_dashboard(workspace_id, dataset_id, soft_deleted=True))
        run_db(_seed_pin(workspace_id, dataset_id, soft_deleted=True))
        run_db(
            _seed_conversation_with_turn(
                workspace_id,
                dataset_id,
                conversation_created_at=datetime(2026, 1, 1, tzinfo=UTC),
                turn_created_at=datetime(2026, 3, 9, 17, 45, tzinfo=UTC),
                soft_deleted=True,
            )
        )

        items = _list_datasets_by_table(client, workspace_id, user_id)

        assert items["orders"]["dashboard_count"] == 0
        assert items["orders"]["pin_count"] == 0
        assert items["orders"]["last_opened_at"] is None
    finally:
        run_db(_cleanup_workspace_member(workspace_id, user_id))


def test_list_datasets_counts_conversation_without_turns_as_opened() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    run_db(_seed_connection(workspace_id, connection_id))
    try:
        client = TestClient(create_app())
        dataset_id = _create_dataset(
            client,
            workspace_id,
            user_id,
            connection_id,
            "orders",
        )
        run_db(
            _seed_conversation_with_turn(
                workspace_id,
                dataset_id,
                conversation_created_at=datetime(2026, 4, 7, 8, 15, tzinfo=UTC),
                turn_created_at=None,
            )
        )

        items = _list_datasets_by_table(client, workspace_id, user_id)

        assert items["orders"]["last_opened_at"] == "2026-04-07T08:15:00Z"
    finally:
        run_db(_cleanup_workspace_member(workspace_id, user_id))


def test_list_datasets_derives_columns_from_semantic_layer_then_profiling() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    run_db(_seed_connection(workspace_id, connection_id))
    try:
        client = TestClient(create_app())
        semantic_id = _create_dataset(
            client, workspace_id, user_id, connection_id, "orders"
        )
        profiled_id = _create_dataset(
            client, workspace_id, user_id, connection_id, "customers"
        )
        _create_dataset(client, workspace_id, user_id, connection_id, "shipments")

        # Semantic layer wins over profiling when it declares columns.
        run_db(
            _set_dataset_columns(
                workspace_id,
                semantic_id,
                semantic_layer=(
                    '{"version":1,"columns":['
                    '{"name":"order_id"},{"name":"ordered_at"}]}'
                ),
                profiling='{"columns":[{"name":"ignored_profiling_column"}]}',
                is_sample=True,
            )
        )
        # No semantic columns yet (pre-configuration) → profiling fallback.
        # Profiling is raw unvalidated JSON, so unusable entries (non-dict,
        # missing name) are skipped rather than blowing up the whole list.
        run_db(
            _set_dataset_columns(
                workspace_id,
                profiled_id,
                semantic_layer='{"version":1,"columns":[]}',
                profiling=(
                    '{"columns":[{"name":"customer_id"},"not-a-dict",'
                    '{"data_type":"text"},{"name":"email"}]}'
                ),
            )
        )

        items = _list_datasets_by_table(client, workspace_id, user_id)

        assert items["orders"]["column_count"] == 2
        assert items["orders"]["column_names"] == ["order_id", "ordered_at"]
        assert items["orders"]["is_sample"] is True
        assert items["customers"]["column_count"] == 2
        assert items["customers"]["column_names"] == ["customer_id", "email"]
        assert items["customers"]["is_sample"] is False
        # No column source anywhere → unknown, not zero.
        assert items["shipments"]["column_count"] is None
        assert items["shipments"]["column_names"] == []
    finally:
        run_db(_cleanup_workspace_member(workspace_id, user_id))


def test_get_dataset_returns_404_for_other_workspace() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    other_workspace_id = uuid.uuid4()
    other_user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    run_db(_seed_workspace_member(other_workspace_id, other_user_id, role="admin"))
    run_db(_seed_connection(other_workspace_id, connection_id))
    try:
        client = TestClient(create_app())

        created = client.post(
            f"/api/workspaces/{other_workspace_id}/datasets",
            headers=_auth_headers(other_user_id, other_workspace_id),
            json={
                "connection_id": str(connection_id),
                "schema_name": "sales",
                "table_name": "orders",
                "kind": "table",
            },
        )
        assert created.status_code == 201

        dataset_id = created.json()["id"]
        response = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}",
            headers=_auth_headers(user_id, workspace_id),
        )

        assert response.status_code == 404
    finally:
        run_db(_cleanup_workspace_member(workspace_id, user_id))
        run_db(_cleanup_workspace_member(other_workspace_id, other_user_id))


def test_list_datasets_filters_non_admins_to_granted_datasets() -> None:
    workspace_id = uuid.uuid4()
    admin_user_id = uuid.uuid4()
    member_user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, admin_user_id, role="admin"))
    run_db(
        _seed_additional_workspace_member(workspace_id, member_user_id, role="member")
    )
    run_db(_seed_connection(workspace_id, connection_id))
    try:
        client = TestClient(create_app())

        first = client.post(
            f"/api/workspaces/{workspace_id}/datasets",
            headers=_auth_headers(admin_user_id, workspace_id),
            json={
                "connection_id": str(connection_id),
                "schema_name": "sales",
                "table_name": "orders",
                "kind": "table",
            },
        )
        second = client.post(
            f"/api/workspaces/{workspace_id}/datasets",
            headers=_auth_headers(admin_user_id, workspace_id),
            json={
                "connection_id": str(connection_id),
                "schema_name": "sales",
                "table_name": "customers",
                "kind": "table",
            },
        )
        assert first.status_code == 201
        assert second.status_code == 201

        granted_dataset_id = uuid.UUID(first.json()["id"])
        run_db(
            _seed_dataset_grant(
                workspace_id,
                granted_dataset_id,
                member_user_id,
                can_view=True,
                can_chat=False,
            )
        )

        admin_response = client.get(
            f"/api/workspaces/{workspace_id}/datasets",
            headers=_auth_headers(admin_user_id, workspace_id),
        )
        member_response = client.get(
            f"/api/workspaces/{workspace_id}/datasets",
            headers=_auth_headers(member_user_id, workspace_id),
        )

        assert admin_response.status_code == 200
        assert [item["table_name"] for item in admin_response.json()] == [
            "customers",
            "orders",
        ]
        assert all(item["can_chat"] is True for item in admin_response.json())
        assert member_response.status_code == 200
        assert [item["table_name"] for item in member_response.json()] == ["orders"]
        assert member_response.json()[0]["can_chat"] is False
    finally:
        run_db(_cleanup_workspace_member(workspace_id, admin_user_id))
        run_db(_cleanup_workspace_member(workspace_id, member_user_id))


def test_get_dataset_returns_403_without_dataset_grant() -> None:
    workspace_id = uuid.uuid4()
    admin_user_id = uuid.uuid4()
    member_user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, admin_user_id, role="admin"))
    run_db(
        _seed_additional_workspace_member(workspace_id, member_user_id, role="member")
    )
    run_db(_seed_connection(workspace_id, connection_id))
    try:
        client = TestClient(create_app())

        created = client.post(
            f"/api/workspaces/{workspace_id}/datasets",
            headers=_auth_headers(admin_user_id, workspace_id),
            json={
                "connection_id": str(connection_id),
                "schema_name": "sales",
                "table_name": "orders",
                "kind": "table",
            },
        )
        assert created.status_code == 201

        response = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{created.json()['id']}",
            headers=_auth_headers(member_user_id, workspace_id),
        )

        assert response.status_code == 403
        assert response.json() == {
            "code": "PermissionDenied",
            "detail": "Missing dataset access: view",
        }
    finally:
        run_db(_cleanup_workspace_member(workspace_id, admin_user_id))
        run_db(_cleanup_workspace_member(workspace_id, member_user_id))


def test_get_nonexistent_dataset_returns_403_for_member_not_404() -> None:
    """A member asking about a dataset id that was never created gets 403.

    This is an anti-enumeration property, not an accident of ordering. A 404
    here would let a member probe which datasets exist in their workspace that
    they were deliberately excluded from: "403" would mean "it exists and is
    not yours" and "404" would mean "it does not exist", so walking a list of
    ids would leak the private half of the workspace's dataset inventory. The
    non-admin branch of `evaluate_dataset_access` therefore denies on a `None`
    join result exactly as it denies on an ungranted one, and the response is
    byte-identical to the ungranted case above.
    """
    workspace_id = uuid.uuid4()
    member_user_id = uuid.uuid4()
    never_created_dataset_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, member_user_id, role="member"))
    try:
        client = TestClient(create_app())

        response = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{never_created_dataset_id}",
            headers=_auth_headers(member_user_id, workspace_id),
        )

        assert response.status_code == 403
        assert response.json() == {
            "code": "PermissionDenied",
            "detail": "Missing dataset access: view",
        }
    finally:
        run_db(_cleanup_workspace_member(workspace_id, member_user_id))


def test_get_nonexistent_dataset_returns_404_for_admin() -> None:
    """An admin — and only an admin — can observe that a dataset is absent.

    `evaluate_dataset_access` short-circuits to True for admins, so the request
    reaches the route body and gets the honest 404. This locks the reachability
    of the frontend's `missing` load-failure state: it is admin-only by
    construction, and a member can never be shown "we couldn't find that
    dataset" for a workspace peer's private dataset.
    """
    workspace_id = uuid.uuid4()
    admin_user_id = uuid.uuid4()
    never_created_dataset_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, admin_user_id, role="admin"))
    try:
        client = TestClient(create_app())

        response = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{never_created_dataset_id}",
            headers=_auth_headers(admin_user_id, workspace_id),
        )

        assert response.status_code == 404
        assert response.json() == {"detail": "Dataset not found for workspace"}
    finally:
        run_db(_cleanup_workspace_member(workspace_id, admin_user_id))


def test_drift_and_schema_routes_return_403_without_dataset_grant() -> None:
    workspace_id = uuid.uuid4()
    admin_user_id = uuid.uuid4()
    member_user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, admin_user_id, role="admin"))
    run_db(
        _seed_additional_workspace_member(workspace_id, member_user_id, role="member")
    )
    run_db(_seed_connection(workspace_id, connection_id))
    try:
        client = TestClient(create_app())

        created = client.post(
            f"/api/workspaces/{workspace_id}/datasets",
            headers=_auth_headers(admin_user_id, workspace_id),
            json={
                "connection_id": str(connection_id),
                "schema_name": "sales",
                "table_name": "orders",
                "kind": "table",
            },
        )
        assert created.status_code == 201

        drift_response = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{created.json()['id']}/drift",
            headers=_auth_headers(member_user_id, workspace_id),
        )
        schema_response = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{created.json()['id']}/schema",
            headers=_auth_headers(member_user_id, workspace_id),
        )

        assert drift_response.status_code == 403
        assert schema_response.status_code == 403
    finally:
        run_db(_cleanup_workspace_member(workspace_id, admin_user_id))
        run_db(_cleanup_workspace_member(workspace_id, member_user_id))


def test_drift_and_schema_routes_allow_member_with_view_grant(monkeypatch) -> None:
    workspace_id = uuid.uuid4()
    admin_user_id = uuid.uuid4()
    member_user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, admin_user_id, role="admin"))
    run_db(
        _seed_additional_workspace_member(workspace_id, member_user_id, role="member")
    )
    run_db(_seed_connection(workspace_id, connection_id))
    try:
        import backend.api.routes.datasets as datasets_route

        async def stub_list_columns(
            requested_workspace_id,
            requested_connection_id,
            requested_schema_name,
            requested_table_name,
        ):
            assert requested_workspace_id == workspace_id
            assert requested_connection_id == connection_id
            assert requested_schema_name == "sales"
            assert requested_table_name == "orders"
            return []

        monkeypatch.setattr(datasets_route, "list_columns", stub_list_columns)

        client = TestClient(create_app())

        created = client.post(
            f"/api/workspaces/{workspace_id}/datasets",
            headers=_auth_headers(admin_user_id, workspace_id),
            json={
                "connection_id": str(connection_id),
                "schema_name": "sales",
                "table_name": "orders",
                "kind": "table",
            },
        )
        assert created.status_code == 201

        dataset_id = uuid.UUID(created.json()["id"])
        run_db(
            _seed_dataset_grant(
                workspace_id,
                dataset_id,
                member_user_id,
                can_view=True,
                can_chat=False,
            )
        )

        drift_response = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{created.json()['id']}/drift",
            headers=_auth_headers(member_user_id, workspace_id),
        )
        schema_response = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{created.json()['id']}/schema",
            headers=_auth_headers(member_user_id, workspace_id),
        )

        assert drift_response.status_code == 200
        assert drift_response.json() == {
            "additive": [],
            "modifying": [],
            "destructive": [],
            "checked_at": None,
        }
        assert schema_response.status_code == 200
    finally:
        run_db(_cleanup_workspace_member(workspace_id, admin_user_id))
        run_db(_cleanup_workspace_member(workspace_id, member_user_id))


def test_post_list_tables_returns_tables_and_views(monkeypatch) -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    run_db(_seed_connection(workspace_id, connection_id))
    try:
        import backend.api.routes.datasets as datasets_route

        class StubCustomerPool:
            async def execute(
                self,
                requested_workspace_id,
                requested_connection_id,
                sql,
                *,
                purpose,
                dataset_id=None,
                conversation_id=None,
            ):
                assert requested_workspace_id == workspace_id
                assert requested_connection_id == connection_id
                assert purpose == "list_tables"
                assert "pg_class" in sql
                assert "reltuples" in sql
                assert "information_schema.tables" not in sql
                # `pg_class` is not privilege-filtered the way the
                # `information_schema` view was, so the picker must filter
                # explicitly or it will offer unreadable relations.
                assert "has_table_privilege(current_user, c.oid, 'SELECT')" in sql
                del dataset_id, conversation_id
                return type(
                    "QueryResult",
                    (),
                    {
                        "rows": [
                            {
                                "schema_name": "sales",
                                "table_name": "orders",
                                "kind": "table",
                                "row_estimate": 42000,
                            },
                            {
                                "schema_name": "sales",
                                "table_name": "daily_orders",
                                "kind": "view",
                                "row_estimate": None,
                            },
                        ]
                    },
                )()

        monkeypatch.setattr(
            datasets_route,
            "build_customer_pool",
            lambda: StubCustomerPool(),
        )

        client = TestClient(create_app())

        response = client.post(
            f"/api/workspaces/{workspace_id}/connections/{connection_id}/list-tables",
            headers=_auth_headers(user_id, workspace_id),
        )

        assert response.status_code == 200
        assert response.json() == [
            {
                "schema_name": "sales",
                "table_name": "orders",
                "kind": "table",
                "row_estimate": 42000,
                "existing_dataset_id": None,
                "existing_configurator_state": None,
            },
            {
                "schema_name": "sales",
                "table_name": "daily_orders",
                "kind": "view",
                "row_estimate": None,
                "existing_dataset_id": None,
                "existing_configurator_state": None,
            },
        ]
    finally:
        run_db(_cleanup_workspace_member(workspace_id, user_id))


def test_post_list_tables_flags_existing_dataset_id_for_live_datasets_only(
    monkeypatch,
) -> None:
    """A live Dataset on ``sales.orders`` shows up as ``existing_dataset_id``;
    a soft-deleted Dataset on ``sales.daily_orders`` does not — the pill must
    not claim a soft-deleted table is "already configured"."""
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    run_db(_seed_connection(workspace_id, connection_id))
    try:
        import backend.api.routes.datasets as datasets_route

        client = TestClient(create_app())

        live_created = client.post(
            f"/api/workspaces/{workspace_id}/datasets",
            headers=_auth_headers(user_id, workspace_id),
            json={
                "connection_id": str(connection_id),
                "schema_name": "sales",
                "table_name": "orders",
                "kind": "table",
            },
        )
        assert live_created.status_code == 201
        live_dataset_id = live_created.json()["id"]

        deleted_created = client.post(
            f"/api/workspaces/{workspace_id}/datasets",
            headers=_auth_headers(user_id, workspace_id),
            json={
                "connection_id": str(connection_id),
                "schema_name": "sales",
                "table_name": "daily_orders",
                "kind": "view",
            },
        )
        assert deleted_created.status_code == 201
        deleted_dataset_id = deleted_created.json()["id"]
        run_db(_soft_delete_dataset(workspace_id, uuid.UUID(deleted_dataset_id)))

        class StubCustomerPool:
            async def execute(
                self,
                requested_workspace_id,
                requested_connection_id,
                sql,
                *,
                purpose,
                dataset_id=None,
                conversation_id=None,
            ):
                del sql, dataset_id, conversation_id, purpose
                assert requested_workspace_id == workspace_id
                assert requested_connection_id == connection_id
                return type(
                    "QueryResult",
                    (),
                    {
                        "rows": [
                            {
                                "schema_name": "sales",
                                "table_name": "orders",
                                "kind": "table",
                                "row_estimate": 42000,
                            },
                            {
                                "schema_name": "sales",
                                "table_name": "daily_orders",
                                "kind": "view",
                                "row_estimate": 10,
                            },
                        ]
                    },
                )()

        monkeypatch.setattr(
            datasets_route,
            "build_customer_pool",
            lambda: StubCustomerPool(),
        )

        response = client.post(
            f"/api/workspaces/{workspace_id}/connections/{connection_id}/list-tables",
            headers=_auth_headers(user_id, workspace_id),
        )

        assert response.status_code == 200
        by_table = {row["table_name"]: row for row in response.json()}
        assert by_table["orders"]["existing_dataset_id"] == live_dataset_id
        assert by_table["orders"]["existing_configurator_state"] == "pending"
        assert by_table["daily_orders"]["existing_dataset_id"] is None
        assert by_table["daily_orders"]["existing_configurator_state"] is None
    finally:
        run_db(_cleanup_workspace_member(workspace_id, user_id))


def test_post_list_tables_returns_configurator_state_for_ready_and_clarifying(
    monkeypatch,
) -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    run_db(_seed_connection(workspace_id, connection_id))
    try:
        import backend.api.routes.datasets as datasets_route

        client = TestClient(create_app())

        ready_created = client.post(
            f"/api/workspaces/{workspace_id}/datasets",
            headers=_auth_headers(user_id, workspace_id),
            json={
                "connection_id": str(connection_id),
                "schema_name": "sales",
                "table_name": "orders",
                "kind": "table",
            },
        )
        assert ready_created.status_code == 201
        ready_id = ready_created.json()["id"]
        run_db(_finalize_dataset(workspace_id, uuid.UUID(ready_id)))

        clarifying_created = client.post(
            f"/api/workspaces/{workspace_id}/datasets",
            headers=_auth_headers(user_id, workspace_id),
            json={
                "connection_id": str(connection_id),
                "schema_name": "sales",
                "table_name": "daily_orders",
                "kind": "view",
            },
        )
        assert clarifying_created.status_code == 201
        clarifying_id = clarifying_created.json()["id"]
        run_db(
            _set_configurator_state(
                workspace_id, uuid.UUID(clarifying_id), "clarifying"
            )
        )

        class StubCustomerPool:
            async def execute(
                self,
                requested_workspace_id,
                requested_connection_id,
                sql,
                *,
                purpose,
                dataset_id=None,
                conversation_id=None,
            ):
                del requested_workspace_id, requested_connection_id, sql
                del purpose, dataset_id, conversation_id
                return type(
                    "Result",
                    (),
                    {
                        "rows": [
                            {
                                "schema_name": "sales",
                                "table_name": "orders",
                                "kind": "table",
                                "row_estimate": 42000,
                            },
                            {
                                "schema_name": "sales",
                                "table_name": "daily_orders",
                                "kind": "view",
                                "row_estimate": 10,
                            },
                        ]
                    },
                )()

        monkeypatch.setattr(
            datasets_route,
            "build_customer_pool",
            lambda: StubCustomerPool(),
        )

        response = client.post(
            f"/api/workspaces/{workspace_id}/connections/{connection_id}/list-tables",
            headers=_auth_headers(user_id, workspace_id),
        )

        assert response.status_code == 200
        by_table = {row["table_name"]: row for row in response.json()}
        assert by_table["orders"]["existing_dataset_id"] == ready_id
        assert by_table["orders"]["existing_configurator_state"] == "ready"
        assert by_table["daily_orders"]["existing_dataset_id"] == clarifying_id
        assert by_table["daily_orders"]["existing_configurator_state"] == "clarifying"
    finally:
        run_db(_cleanup_workspace_member(workspace_id, user_id))


def test_post_list_tables_returns_structured_connection_error(monkeypatch) -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    run_db(_seed_connection(workspace_id, connection_id))
    try:
        import backend.api.routes.datasets as datasets_route
        from backend.shared.errors import ConnectionRefused

        class StubCustomerPool:
            async def execute(
                self,
                requested_workspace_id,
                requested_connection_id,
                sql,
                *,
                purpose,
                dataset_id=None,
                conversation_id=None,
            ):
                assert requested_workspace_id == workspace_id
                assert requested_connection_id == connection_id
                assert purpose == "list_tables"
                del sql, dataset_id, conversation_id
                raise ConnectionRefused(
                    "Unable to connect to the configured database at 127.0.0.1:5433."
                )

        monkeypatch.setattr(
            datasets_route,
            "build_customer_pool",
            lambda: StubCustomerPool(),
        )

        client = TestClient(create_app())

        response = client.post(
            f"/api/workspaces/{workspace_id}/connections/{connection_id}/list-tables",
            headers=_auth_headers(user_id, workspace_id),
        )

        assert response.status_code == 503
        assert response.json() == {
            "code": "ConnectionRefused",
            "detail": "Unable to connect to the configured database at 127.0.0.1:5433.",
        }
    finally:
        run_db(_cleanup_workspace_member(workspace_id, user_id))


def test_post_preview_relation_happy_path(monkeypatch) -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    run_db(_seed_connection(workspace_id, connection_id))
    try:
        import backend.api.routes.datasets as datasets_route

        client = TestClient(create_app())

        # A live Dataset already configured on this exact table — the
        # preview response should surface it as ``existing_dataset_id``.
        created = client.post(
            f"/api/workspaces/{workspace_id}/datasets",
            headers=_auth_headers(user_id, workspace_id),
            json={
                "connection_id": str(connection_id),
                "schema_name": "gold",
                "table_name": "daily_conversion",
                "kind": "table",
            },
        )
        assert created.status_code == 201
        dataset_id = created.json()["id"]

        class StubCustomerPool:
            def __init__(self) -> None:
                self.calls: list[str] = []

            async def execute(
                self,
                requested_workspace_id,
                requested_connection_id,
                sql,
                *,
                purpose,
                dataset_id=None,
                conversation_id=None,
            ):
                assert requested_workspace_id == workspace_id
                assert requested_connection_id == connection_id
                assert purpose == "list_tables"
                del dataset_id, conversation_id
                self.calls.append(sql)
                if "reltuples" in sql:
                    rows = [{"relkind": "r", "row_estimate": 86000}]
                elif "pg_attribute" in sql:
                    rows = [
                        {"name": "date", "data_type": "date"},
                        {"name": "clicks", "data_type": "integer"},
                    ]
                else:
                    rows = [{"date": date(2026, 8, 16), "clicks": 4182}]
                return type("QueryResult", (), {"rows": rows})()

        stub_pool = StubCustomerPool()
        monkeypatch.setattr(
            datasets_route,
            "build_customer_pool",
            lambda: stub_pool,
        )

        response = client.post(
            f"/api/workspaces/{workspace_id}/connections/{connection_id}"
            "/preview-relation",
            headers=_auth_headers(user_id, workspace_id),
            json={"schema_name": "gold", "table_name": "daily_conversion"},
        )

        assert response.status_code == 200
        assert response.json() == {
            "schema_name": "gold",
            "table_name": "daily_conversion",
            "kind": "table",
            "row_estimate": 86000,
            "columns": [
                {"name": "date", "data_type": "date"},
                {"name": "clicks", "data_type": "integer"},
            ],
            "sample_rows": [{"date": "2026-08-16", "clicks": 4182}],
            "existing_dataset_id": dataset_id,
            "existing_configurator_state": "pending",
        }
        # Three round trips: catalog, columns, sample — never one query per
        # column and never a query per relation on the connection.
        assert len(stub_pool.calls) == 3
    finally:
        run_db(_cleanup_workspace_member(workspace_id, user_id))


def test_post_preview_relation_missing_relation_returns_typed_404(
    monkeypatch,
) -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    run_db(_seed_connection(workspace_id, connection_id))
    try:
        import backend.api.routes.datasets as datasets_route

        class StubCustomerPool:
            def __init__(self) -> None:
                self.call_count = 0

            async def execute(
                self,
                requested_workspace_id,
                requested_connection_id,
                sql,
                *,
                purpose,
                dataset_id=None,
                conversation_id=None,
            ):
                del (
                    requested_workspace_id,
                    requested_connection_id,
                    dataset_id,
                    conversation_id,
                    purpose,
                )
                self.call_count += 1
                if "SELECT * FROM" in sql:
                    raise AssertionError(
                        "preview-relation must not sample a relation with no columns"
                    )
                return type("QueryResult", (), {"rows": []})()

        stub_pool = StubCustomerPool()
        monkeypatch.setattr(
            datasets_route,
            "build_customer_pool",
            lambda: stub_pool,
        )

        client = TestClient(create_app())

        response = client.post(
            f"/api/workspaces/{workspace_id}/connections/{connection_id}"
            "/preview-relation",
            headers=_auth_headers(user_id, workspace_id),
            json={"schema_name": "gold", "table_name": "ghost_table"},
        )

        assert response.status_code == 404
        assert '"gold"."ghost_table"' in response.json()["detail"]
        # Catalog + columns only — the sample query is skipped once columns
        # come back empty, never fired against a relation that isn't there.
        assert stub_pool.call_count == 2
    finally:
        run_db(_cleanup_workspace_member(workspace_id, user_id))


def test_member_cannot_create_datasets_or_list_tables() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="member"))
    run_db(_seed_connection(workspace_id, connection_id))
    try:
        client = TestClient(create_app())

        create_response = client.post(
            f"/api/workspaces/{workspace_id}/datasets",
            headers=_auth_headers(user_id, workspace_id),
            json={
                "connection_id": str(connection_id),
                "schema_name": "sales",
                "table_name": "orders",
                "kind": "table",
            },
        )
        list_tables_response = client.post(
            f"/api/workspaces/{workspace_id}/connections/{connection_id}/list-tables",
            headers=_auth_headers(user_id, workspace_id),
        )

        assert create_response.status_code == 403
        assert list_tables_response.status_code == 403
    finally:
        run_db(_cleanup_workspace_member(workspace_id, user_id))


def test_routes_reject_connection_ids_from_other_workspaces(monkeypatch) -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    other_workspace_id = uuid.uuid4()
    other_user_id = uuid.uuid4()
    foreign_connection_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    run_db(_seed_workspace_member(other_workspace_id, other_user_id, role="admin"))
    run_db(_seed_connection(other_workspace_id, foreign_connection_id))
    try:
        import backend.api.routes.datasets as datasets_route

        class UnexpectedCustomerPool:
            async def execute(self, *args, **kwargs):
                raise AssertionError("list-tables should reject before pool execution")

        monkeypatch.setattr(
            datasets_route,
            "build_customer_pool",
            lambda: UnexpectedCustomerPool(),
        )

        client = TestClient(create_app())

        create_response = client.post(
            f"/api/workspaces/{workspace_id}/datasets",
            headers=_auth_headers(user_id, workspace_id),
            json={
                "connection_id": str(foreign_connection_id),
                "schema_name": "sales",
                "table_name": "orders",
                "kind": "table",
            },
        )
        list_tables_response = client.post(
            f"/api/workspaces/{workspace_id}/connections/{foreign_connection_id}/list-tables",
            headers=_auth_headers(user_id, workspace_id),
        )
        preview_relation_response = client.post(
            f"/api/workspaces/{workspace_id}/connections/{foreign_connection_id}"
            "/preview-relation",
            headers=_auth_headers(user_id, workspace_id),
            json={"schema_name": "sales", "table_name": "orders"},
        )

        assert create_response.status_code == 404
        assert list_tables_response.status_code == 404
        assert preview_relation_response.status_code == 404
    finally:
        run_db(_cleanup_workspace_member(workspace_id, user_id))
        run_db(_cleanup_workspace_member(other_workspace_id, other_user_id))
