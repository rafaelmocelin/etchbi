from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable

from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.api.app import create_app
from backend.shared.db import get_engine, metadata_session
from backend.storage.audit_log import list_for_workspace as list_audit_log_for_workspace
from backend.storage.dataset_members import get_grant as get_dataset_grant


def run_db[T](awaitable: Awaitable[T]) -> T:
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
                " VALUES (:id, 'Datasets', 'datasets', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.commit()


async def _seed_user(user_id: uuid.UUID, *, email: str, display_name: str) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, :display_name, 'x')"
            ),
            {
                "id": user_id,
                "email": email,
                "display_name": display_name,
            },
        )
        await session.commit()


async def _seed_workspace_member(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    role: str,
) -> None:
    async with metadata_session() as session:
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


async def _seed_connection(workspace_id: uuid.UUID, connection_id: uuid.UUID) -> None:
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
                    :dataset_id,
                    :workspace_id,
                    :connection_id,
                    'sales',
                    'orders',
                    'table'
                )
                """
            ),
            {
                "dataset_id": dataset_id,
                "workspace_id": workspace_id,
                "connection_id": connection_id,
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


async def _cleanup(workspace_id: uuid.UUID, user_ids: list[uuid.UUID]) -> None:
    async with metadata_session() as session:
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


def test_admin_can_list_dataset_access() -> None:
    workspace_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    member_id = uuid.uuid4()
    viewer_id = uuid.uuid4()
    run_db(_seed_workspace(workspace_id))
    run_db(_seed_user(admin_id, email="admin@example.com", display_name="Admin"))
    run_db(_seed_user(member_id, email="member@example.com", display_name="Member"))
    run_db(_seed_user(viewer_id, email="viewer@example.com", display_name="Viewer"))
    run_db(_seed_workspace_member(workspace_id, admin_id, role="admin"))
    run_db(_seed_workspace_member(workspace_id, member_id, role="member"))
    run_db(_seed_workspace_member(workspace_id, viewer_id, role="viewer"))
    run_db(_seed_connection(workspace_id, connection_id))
    run_db(_seed_dataset(workspace_id, connection_id, dataset_id))
    run_db(
        _seed_dataset_grant(
            workspace_id,
            dataset_id,
            member_id,
            can_view=True,
            can_chat=True,
        )
    )
    try:
        client = TestClient(create_app())

        response = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/access",
            headers=_auth_headers(admin_id, workspace_id),
        )

        assert response.status_code == 200
        assert response.json() == [
            {
                "id": str(member_id),
                "email": "member@example.com",
                "display_name": "Member",
                "role": "member",
                "can_view": True,
                "can_chat": True,
            },
            {
                "id": str(viewer_id),
                "email": "viewer@example.com",
                "display_name": "Viewer",
                "role": "viewer",
                "can_view": False,
                "can_chat": False,
            },
        ]
    finally:
        run_db(_cleanup(workspace_id, [admin_id, member_id, viewer_id]))


def test_admin_can_upsert_dataset_access_and_record_audit_event() -> None:
    workspace_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    member_id = uuid.uuid4()
    run_db(_seed_workspace(workspace_id))
    run_db(_seed_user(admin_id, email="admin@example.com", display_name="Admin"))
    run_db(_seed_user(member_id, email="member@example.com", display_name="Member"))
    run_db(_seed_workspace_member(workspace_id, admin_id, role="admin"))
    run_db(_seed_workspace_member(workspace_id, member_id, role="member"))
    run_db(_seed_connection(workspace_id, connection_id))
    run_db(_seed_dataset(workspace_id, connection_id, dataset_id))
    try:
        client = TestClient(create_app())

        response = client.put(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/access/{member_id}",
            headers=_auth_headers(admin_id, workspace_id),
            json={"can_view": False, "can_chat": True},
        )

        assert response.status_code == 200
        assert response.json() == {
            "id": str(member_id),
            "email": "member@example.com",
            "display_name": "Member",
            "role": "member",
            "can_view": True,
            "can_chat": True,
        }

        grant = run_db(get_dataset_grant(workspace_id, dataset_id, member_id))
        assert grant is not None
        assert grant.can_view is True
        assert grant.can_chat is True

        entries = run_db(list_audit_log_for_workspace(workspace_id))
        assert [entry.event_type for entry in entries] == ["dataset.access_granted"]
        assert entries[0].target_type == "dataset_member"
        assert entries[0].target_id == str(member_id)
        assert entries[0].payload["dataset_id"] == str(dataset_id)
        assert entries[0].payload["can_view"] is True
        assert entries[0].payload["can_chat"] is True
    finally:
        run_db(_cleanup(workspace_id, [admin_id, member_id]))


def test_revoke_dataset_access_requires_existing_grant_and_records_audit() -> None:
    workspace_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    member_id = uuid.uuid4()
    run_db(_seed_workspace(workspace_id))
    run_db(_seed_user(admin_id, email="admin@example.com", display_name="Admin"))
    run_db(_seed_user(member_id, email="member@example.com", display_name="Member"))
    run_db(_seed_workspace_member(workspace_id, admin_id, role="admin"))
    run_db(_seed_workspace_member(workspace_id, member_id, role="member"))
    run_db(_seed_connection(workspace_id, connection_id))
    run_db(_seed_dataset(workspace_id, connection_id, dataset_id))
    try:
        client = TestClient(create_app())

        missing = client.delete(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/access/{member_id}",
            headers=_auth_headers(admin_id, workspace_id),
        )
        assert missing.status_code == 404
        assert missing.json() == {"detail": "Grant not found"}

        run_db(
            _seed_dataset_grant(
                workspace_id,
                dataset_id,
                member_id,
                can_view=True,
                can_chat=False,
            )
        )

        deleted = client.delete(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/access/{member_id}",
            headers=_auth_headers(admin_id, workspace_id),
        )
        assert deleted.status_code == 204
        assert run_db(get_dataset_grant(workspace_id, dataset_id, member_id)) is None

        entries = run_db(list_audit_log_for_workspace(workspace_id))
        assert [entry.event_type for entry in entries] == ["dataset.access_revoked"]
        assert entries[0].payload["can_view"] is True
        assert entries[0].payload["can_chat"] is False
    finally:
        run_db(_cleanup(workspace_id, [admin_id, member_id]))


def test_non_admin_cannot_manage_dataset_access() -> None:
    workspace_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    member_id = uuid.uuid4()
    run_db(_seed_workspace(workspace_id))
    run_db(_seed_user(admin_id, email="admin@example.com", display_name="Admin"))
    run_db(_seed_user(member_id, email="member@example.com", display_name="Member"))
    run_db(_seed_workspace_member(workspace_id, admin_id, role="admin"))
    run_db(_seed_workspace_member(workspace_id, member_id, role="member"))
    run_db(_seed_connection(workspace_id, connection_id))
    run_db(_seed_dataset(workspace_id, connection_id, dataset_id))
    try:
        client = TestClient(create_app())

        get_response = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/access",
            headers=_auth_headers(member_id, workspace_id),
        )
        put_response = client.put(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/access/{member_id}",
            headers=_auth_headers(member_id, workspace_id),
            json={"can_view": True, "can_chat": False},
        )

        assert get_response.status_code == 403
        assert put_response.status_code == 403
        assert get_response.json() == {
            "code": "PermissionDenied",
            "detail": "Missing capability: manage_datasets",
        }
        assert put_response.json() == {
            "code": "PermissionDenied",
            "detail": "Missing capability: manage_datasets",
        }
    finally:
        run_db(_cleanup(workspace_id, [admin_id, member_id]))
