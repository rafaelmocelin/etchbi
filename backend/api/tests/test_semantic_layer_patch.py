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
                " VALUES (:id, 'Semantic Layer', 'semantic-layer', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Semantic Layer User', 'x')"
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
                " VALUES (:id, :email, 'Semantic Layer User', 'x')"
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


async def _seed_dataset(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    dataset_id: uuid.UUID,
    *,
    semantic_layer: str,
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
                    semantic_layer
                ) VALUES (
                    :id,
                    :workspace_id,
                    :connection_id,
                    'sales',
                    'orders',
                    'table',
                    CAST(:semantic_layer AS jsonb)
                )
                """
            ),
            {
                "id": dataset_id,
                "workspace_id": workspace_id,
                "connection_id": connection_id,
                "semantic_layer": semantic_layer,
            },
        )
        await session.commit()


async def _cleanup_workspace(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        rows = await session.execute(
            text(
                "SELECT user_id FROM workspace_members"
                " WHERE workspace_id = :workspace_id"
            ),
            {"workspace_id": workspace_id},
        )
        user_ids = [row.user_id for row in rows]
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
        for user_id in user_ids:
            await session.execute(
                text("DELETE FROM users WHERE id = :user_id"),
                {"user_id": user_id},
            )
        await session.commit()


def _auth_headers(user_id: uuid.UUID, workspace_id: uuid.UUID) -> dict[str, str]:
    return {
        "x-user-id": str(user_id),
        "x-workspace-id": str(workspace_id),
    }


def test_patch_semantic_layer_updates_dataset_for_admin() -> None:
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
        dataset_id = created.json()["id"]

        fetched = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}",
            headers=_auth_headers(user_id, workspace_id),
        )
        assert fetched.status_code == 200
        assert fetched.headers["etag"]

        response = client.patch(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/semantic-layer",
            headers={
                **_auth_headers(user_id, workspace_id),
                "if-match": fetched.headers["etag"],
            },
            json={
                "table": {
                    "purpose": "One row per sales order.",
                    "business_context": "Created when a customer checks out.",
                },
                "glossary": {
                    "net revenue": "Revenue after refunds and credits.",
                },
            },
        )

        assert response.status_code == 200
        assert response.headers["etag"] != fetched.headers["etag"]
        assert response.json()["semantic_layer"] == {
            "version": 1,
            "table": {
                "purpose": "One row per sales order.",
                "business_context": "Created when a customer checks out.",
            },
            "columns": [],
            "glossary": {
                "net revenue": "Revenue after refunds and credits.",
            },
        }
    finally:
        run_db(_cleanup_workspace(workspace_id))


def test_patch_semantic_layer_returns_conflict_for_stale_if_match() -> None:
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
        dataset_id = created.json()["id"]

        fetched = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}",
            headers=_auth_headers(user_id, workspace_id),
        )
        first_etag = fetched.headers["etag"]

        updated = client.patch(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/semantic-layer",
            headers={
                **_auth_headers(user_id, workspace_id),
                "if-match": first_etag,
            },
            json={"table": {"purpose": "Fresh purpose"}},
        )
        assert updated.status_code == 200

        stale = client.patch(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/semantic-layer",
            headers={
                **_auth_headers(user_id, workspace_id),
                "if-match": first_etag,
            },
            json={"table": {"business_context": "This should conflict."}},
        )

        assert stale.status_code == 409
        assert stale.json()["detail"] == (
            "Semantic layer changed; reload and reapply your edits."
        )
    finally:
        run_db(_cleanup_workspace(workspace_id))


def test_patch_semantic_layer_is_forbidden_for_members() -> None:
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
        dataset_id = created.json()["id"]

        async def grant_member_view() -> None:
            async with metadata_session() as session:
                await session.execute(
                    text(
                        "INSERT INTO dataset_members"
                        " (dataset_id, user_id, workspace_id, can_view, can_chat)"
                        " VALUES (:ds, :u, :ws, true, false)"
                    ),
                    {
                        "ds": dataset_id,
                        "u": member_user_id,
                        "ws": workspace_id,
                    },
                )
                await session.commit()

        run_db(grant_member_view())

        fetched = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}",
            headers=_auth_headers(member_user_id, workspace_id),
        )
        assert fetched.status_code == 200

        response = client.patch(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/semantic-layer",
            headers={
                **_auth_headers(member_user_id, workspace_id),
                "if-match": fetched.headers["etag"],
            },
            json={"table": {"purpose": "Members cannot edit this."}},
        )

        assert response.status_code == 403
        assert response.json()["detail"] == (
            "Missing capability: edit_semantic_layer"
        )
    finally:
        run_db(_cleanup_workspace(workspace_id))


def test_patch_semantic_layer_preserves_unedited_legacy_content() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    run_db(_seed_connection(workspace_id, connection_id))
    run_db(
        _seed_dataset(
            workspace_id,
            connection_id,
            dataset_id,
            semantic_layer=(
                '{"table_purpose":"Sales orders","default_time_dimension":"ordered_at"}'
            ),
        )
    )
    try:
        client = TestClient(create_app())

        fetched = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}",
            headers=_auth_headers(user_id, workspace_id),
        )
        assert fetched.status_code == 200

        response = client.patch(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/semantic-layer",
            headers={
                **_auth_headers(user_id, workspace_id),
                "if-match": fetched.headers["etag"],
            },
            json={
                "table": {
                    "business_context": "Rows are created at checkout time.",
                }
            },
        )

        assert response.status_code == 200
        assert response.json()["semantic_layer"] == {
            "version": 1,
            "table": {
                "purpose": "Sales orders",
                "business_context": "Rows are created at checkout time.",
            },
            "columns": [],
            "glossary": {},
            "default_time_dimension": "ordered_at",
        }
    finally:
        run_db(_cleanup_workspace(workspace_id))


def test_patch_semantic_layer_preserves_configurator_null_fields() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    run_db(_seed_connection(workspace_id, connection_id))
    run_db(
        _seed_dataset(
            workspace_id,
            connection_id,
            dataset_id,
            semantic_layer=(
                '{"version":1,"table":{"purpose":"Sales orders"},'
                '"columns":[{"name":"status","description":"Order state",'
                '"nullable_meaning":null}],"glossary":{}}'
            ),
        )
    )
    try:
        client = TestClient(create_app())

        fetched = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}",
            headers=_auth_headers(user_id, workspace_id),
        )
        assert fetched.status_code == 200

        response = client.patch(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/semantic-layer",
            headers={
                **_auth_headers(user_id, workspace_id),
                "if-match": fetched.headers["etag"],
            },
            json={"table": {"business_context": "Created at checkout."}},
        )

        assert response.status_code == 200
        assert response.json()["semantic_layer"]["columns"] == [
            {
                "name": "status",
                "description": "Order state",
                "nullable_meaning": None,
            }
        ]
    finally:
        run_db(_cleanup_workspace(workspace_id))


def test_patch_semantic_layer_persists_valid_metric_definition() -> None:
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
        dataset_id = created.json()["id"]

        fetched = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}",
            headers=_auth_headers(user_id, workspace_id),
        )

        response = client.patch(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/semantic-layer",
            headers={
                **_auth_headers(user_id, workspace_id),
                "if-match": fetched.headers["etag"],
            },
            json={
                "columns": [{"name": "clicks"}, {"name": "ftds"}],
                "metrics": [
                    {
                        "name": "C2D",
                        "expression_sql": (
                            "SUM(clicks)::numeric / NULLIF(SUM(ftds), 0)"
                        ),
                        "format": "ratio",
                    }
                ],
            },
        )

        assert response.status_code == 200
        assert response.json()["semantic_layer"]["metrics"] == [
            {
                "name": "C2D",
                "expression_sql": "SUM(clicks)::numeric / NULLIF(SUM(ftds), 0)",
                "format": "ratio",
            }
        ]
    finally:
        run_db(_cleanup_workspace(workspace_id))


def test_patch_semantic_layer_rejects_unsafe_metric_expression() -> None:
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
        dataset_id = created.json()["id"]

        fetched = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}",
            headers=_auth_headers(user_id, workspace_id),
        )

        response = client.patch(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/semantic-layer",
            headers={
                **_auth_headers(user_id, workspace_id),
                "if-match": fetched.headers["etag"],
            },
            json={
                "metrics": [
                    {
                        "name": "unsafe",
                        "expression_sql": "(SELECT COUNT(*) FROM users)",
                        "format": "integer",
                    }
                ],
            },
        )

        assert response.status_code == 422
    finally:
        run_db(_cleanup_workspace(workspace_id))


def test_patch_semantic_layer_rejects_invalid_merged_document() -> None:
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
        dataset_id = created.json()["id"]

        fetched = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}",
            headers=_auth_headers(user_id, workspace_id),
        )

        response = client.patch(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/semantic-layer",
            headers={
                **_auth_headers(user_id, workspace_id),
                "if-match": fetched.headers["etag"],
            },
            json={
                "columns": [
                    {
                        "description": "Missing required column name.",
                    }
                ]
            },
        )

        assert response.status_code == 422
    finally:
        run_db(_cleanup_workspace(workspace_id))
