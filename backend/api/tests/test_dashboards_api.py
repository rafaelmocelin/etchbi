from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Awaitable
from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.api.app import create_app
from backend.api.tests.dashboard_api_fixtures import seed_report_response
from backend.shared.config import get_settings
from backend.shared.db import get_engine, metadata_session
from backend.storage.dashboards import update_dashboard
from backend.storage.kept_answer_versions import create_version_in_session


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
    role: str = "admin",
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Dashboards API', 'dashboards-api', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Dash User', 'x')"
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
                    id, workspace_id, connection_id,
                    schema_name, table_name, kind,
                    semantic_layer, profiling, starter_questions,
                    configurator_state
                ) VALUES (
                    :id, :ws, :conn,
                    'public', 'orders', 'table',
                    '{}'::jsonb, '{}'::jsonb, '[]'::jsonb,
                    'ready'
                )
                """
            ),
            {"id": dataset_id, "ws": workspace_id, "conn": connection_id},
        )
        await session.commit()


async def _cleanup(workspace_id: uuid.UUID, user_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM dashboards WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM dataset_members WHERE workspace_id = :ws"),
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


async def _seed_workspace_user(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    role: str,
    display_name: str = "Extra Dash User",
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, :display_name, 'x')"
            ),
            {
                "id": user_id,
                "email": f"{user_id}@example.com",
                "display_name": display_name,
            },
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


async def _cleanup_workspace_user(user_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM workspace_members WHERE user_id = :id"),
            {"id": user_id},
        )
        await session.execute(
            text("DELETE FROM dataset_members WHERE user_id = :id"),
            {"id": user_id},
        )
        await session.execute(
            text("DELETE FROM users WHERE id = :id"),
            {"id": user_id},
        )
        await session.commit()


async def _set_dataset_grant(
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
                ON CONFLICT (dataset_id, user_id)
                DO UPDATE SET
                    workspace_id = EXCLUDED.workspace_id,
                    can_view = EXCLUDED.can_view,
                    can_chat = EXCLUDED.can_chat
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


async def _set_dataset_admin_only(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "UPDATE datasets SET admin_only = TRUE"
                " WHERE id = :id AND workspace_id = :ws"
            ),
            {"id": dataset_id, "ws": workspace_id},
        )
        await session.commit()


async def _dashboard_audit_events(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
) -> list[dict[str, object]]:
    async with metadata_session() as session:
        rows = await session.execute(
            text(
                """
                SELECT event, payload
                FROM dashboard_audit
                WHERE workspace_id = :workspace_id
                  AND dashboard_id = :dashboard_id
                ORDER BY created_at ASC, id ASC
                """
            ),
            {
                "workspace_id": workspace_id,
                "dashboard_id": dashboard_id,
            },
        )
        return [
            {"event": record["event"], "payload": record["payload"]}
            for record in rows.mappings().all()
        ]


async def _seed_dataset(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    dataset_id: uuid.UUID,
    *,
    table_name: str,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO datasets (
                    id, workspace_id, connection_id,
                    schema_name, table_name, kind,
                    semantic_layer, profiling, starter_questions,
                    configurator_state
                ) VALUES (
                    :id, :ws, :conn,
                    'public', :table_name, 'table',
                    '{}'::jsonb, '{}'::jsonb, '[]'::jsonb,
                    'ready'
                )
                """
            ),
            {
                "id": dataset_id,
                "ws": workspace_id,
                "conn": connection_id,
                "table_name": table_name,
            },
        )
        await session.commit()


def _auth(user_id: uuid.UUID, workspace_id: uuid.UUID) -> dict[str, str]:
    return {"x-user-id": str(user_id), "x-workspace-id": str(workspace_id)}


_DASH_BODY = {"title": "Q1 Revenue"}


def _publish_dashboard(
    client: TestClient,
    workspace_id: uuid.UUID,
    dashboard_id: str,
    headers: dict[str, str],
    *,
    expected_version: int,
) -> dict[str, object]:
    response = client.post(
        f"/api/workspaces/{workspace_id}/dashboards/{dashboard_id}/publish",
        json={"expected_version": expected_version},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _accept_title(
    client: TestClient,
    workspace_id: uuid.UUID,
    dashboard_id: str,
    headers: dict[str, str],
    *,
    title: str = _DASH_BODY["title"],
    expected_version: int,
) -> int:
    """Accept `title` via the editor PATCH endpoint (`PUT /dashboards/{id}`)
    — the only path that may record title acceptance (REP-012 / UX 8.1).
    Publishing a dashboard whose title was set only at creation (via `POST
    .../dashboards`, not this endpoint) is refused otherwise. Returns the
    new dashboard version."""
    response = client.put(
        f"/api/workspaces/{workspace_id}/dashboards/{dashboard_id}",
        json={"title": title, "expected_version": expected_version},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()["version"]


# ─── Test #1: create dashboard returns 201 ────────────────────────────────────


# ─── Test #2: list excludes soft-deleted ──────────────────────────────────────


def test_list_dashboards_excludes_soft_deleted() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards"

        r1 = seed_report_response(base, json={"title": "Keep"}, headers=headers)
        r2 = seed_report_response(base, json={"title": "Delete me"}, headers=headers)
        assert r1.status_code == 201
        assert r2.status_code == 201
        del_id = r2.json()["id"]

        client.delete(
            f"/api/workspaces/{workspace_id}/dashboards/{del_id}",
            headers=headers,
        )

        resp = client.get(base, headers=headers)
        assert resp.status_code == 200
        titles = [d["title"] for d in resp.json()]
        assert "Keep" in titles
        assert "Delete me" not in titles
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_report_archive_and_trash_are_separate_recovery_views() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))
    try:
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards"
        created = seed_report_response(base, json={"title": "Revenue"}, headers=headers)
        assert created.status_code == 201
        report_id = created.json()["id"]
        item = f"/api/workspaces/{workspace_id}/dashboards/{report_id}"

        archive = client.post(f"{item}/archive", headers=headers)
        assert archive.status_code == 200, archive.text
        assert archive.json()["archived_at"] is not None
        assert client.get(base, headers=headers).json() == []
        archived = client.get(f"{base}?include_archived=true", headers=headers)
        assert archived.status_code == 200
        assert [row["id"] for row in archived.json()] == [report_id]

        deleted = client.delete(item, headers=headers)
        assert deleted.status_code == 204
        assert client.get(f"{base}?include_archived=true", headers=headers).json() == []
        trash = client.get(f"{base}?include_deleted=true", headers=headers)
        assert trash.status_code == 200
        assert [row["id"] for row in trash.json()] == [report_id]

        restored = client.post(f"{item}/restore", headers=headers)
        assert restored.status_code == 200, restored.text
        active_ids = [row["id"] for row in client.get(base, headers=headers).json()]
        assert active_ids == [report_id]
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_legacy_report_gets_one_authoring_conversation_on_open() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))
    try:
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        created = seed_report_response(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards",
            json={"title": "Legacy report"},
            headers=headers,
        )
        assert created.status_code == 201
        report_id = created.json()["id"]
        target = f"/api/workspaces/{workspace_id}/dashboards/{report_id}/conversation"

        first = client.post(target, headers=headers)
        second = client.post(target, headers=headers)
        assert first.status_code == 200, first.text
        assert second.status_code == 200, second.text
        assert first.json() == second.json()
        conversation_id = first.json()["conversation_id"]
        conversation = client.get(
            f"/api/workspaces/{workspace_id}/conversations/{conversation_id}",
            headers=headers,
        )
        assert conversation.status_code == 200, conversation.text
        assert conversation.json()["dataset_id"] == str(dataset_id)
    finally:
        run_db(_cleanup(workspace_id, user_id))


# ─── Test #3: get single dashboard ───────────────────────────────────────────


def test_get_dashboard_returns_200_nonexistent_returns_404() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)

        created = seed_report_response(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards",
            json=_DASH_BODY,
            headers=headers,
        )
        dash_id = created.json()["id"]

        resp = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            headers=headers,
        )
        assert resp.status_code == 200
        assert resp.json()["id"] == dash_id

        missing = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{uuid.uuid4()}",
            headers=headers,
        )
        assert missing.status_code == 404
    finally:
        run_db(_cleanup(workspace_id, user_id))


# ─── Test #4: PUT updates title + version; stale version → 409 ──────────────


def test_put_dashboard_updates_and_409_on_stale_version() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)

        created = seed_report_response(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards",
            json=_DASH_BODY,
            headers=headers,
        )
        dash_id = created.json()["id"]

        resp = client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            json={"title": "Updated", "expected_version": 1},
            headers=headers,
        )
        assert resp.status_code == 200
        assert resp.json()["title"] == "Updated"
        assert resp.json()["version"] == 2

        conflict = client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            json={"title": "Conflict", "expected_version": 1},
            headers=headers,
        )
        assert conflict.status_code == 409
    finally:
        run_db(_cleanup(workspace_id, user_id))


# ─── Test #5: soft delete → 204; subsequent GET → 404 ────────────────────────


def test_soft_delete_returns_204_and_get_returns_404() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)

        created = seed_report_response(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards",
            json=_DASH_BODY,
            headers=headers,
        )
        dash_id = created.json()["id"]

        del_resp = client.delete(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}", headers=headers
        )
        assert del_resp.status_code == 204

        get_resp = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}", headers=headers
        )
        assert get_resp.status_code == 404
    finally:
        run_db(_cleanup(workspace_id, user_id))


# ─── Test #6: restore in-window → 200; expired → 410 ────────────────────────


def test_restore_in_window_200_expired_410() -> None:
    from datetime import UTC, timedelta

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards"

        # In-window restore
        r_in = seed_report_response(base, json={"title": "In window"}, headers=headers)
        dash_in_id = r_in.json()["id"]
        client.delete(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_in_id}",
            headers=headers,
        )

        restore_resp = client.post(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_in_id}/restore",
            headers=headers,
        )
        assert restore_resp.status_code == 200
        assert restore_resp.json()["id"] == dash_in_id

        # Expired restore
        from datetime import datetime

        from backend.storage import dashboards as dash_storage

        r_exp = seed_report_response(base, json={"title": "Expired"}, headers=headers)
        dash_exp_id = r_exp.json()["id"]
        expired_at = datetime.now(UTC) - timedelta(days=31)
        run_db(
            dash_storage.soft_delete_dashboard(
                workspace_id, uuid.UUID(dash_exp_id), deleted_at=expired_at
            )
        )

        expired_resp = client.post(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_exp_id}/restore",
            headers=headers,
        )
        assert expired_resp.status_code == 410
    finally:
        run_db(_cleanup(workspace_id, user_id))


# ─── Test #7: viewer 403 on create, 200 on GET ───────────────────────────────


def test_viewer_403_on_create_200_on_get() -> None:
    workspace_id = uuid.uuid4()
    member_id = uuid.uuid4()
    viewer_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, member_id, connection_id, dataset_id, role="member"))
    run_db(
        _set_dataset_grant(
            workspace_id,
            dataset_id,
            member_id,
            can_view=True,
            can_chat=False,
        )
    )
    run_db(
        _seed_workspace_user(
            workspace_id,
            viewer_id,
            role="viewer",
            display_name="Viewer User",
        )
    )
    run_db(
        _set_dataset_grant(
            workspace_id,
            dataset_id,
            viewer_id,
            can_view=True,
            can_chat=False,
        )
    )

    try:
        client = TestClient(create_app())
        member_headers = _auth(member_id, workspace_id)
        viewer_headers = _auth(viewer_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards"

        # Create as member
        created = seed_report_response(base, json=_DASH_BODY, headers=member_headers)
        assert created.status_code == 201
        dash_id = created.json()["id"]
        accepted_version = _accept_title(
            client,
            workspace_id,
            dash_id,
            member_headers,
            expected_version=created.json()["version"],
        )
        _publish_dashboard(
            client,
            workspace_id,
            dash_id,
            member_headers,
            expected_version=accepted_version,
        )

        # Viewer can GET, but hydrated response tells the UI to stay read-only.
        ok = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            headers=viewer_headers,
        )
        assert ok.status_code == 200
        assert ok.json()["can_edit"] is False
        assert ok.json()["can_manage_sharing"] is False
        assert ok.json()["visibility"] == "dataset"
    finally:
        run_db(_cleanup_workspace_user(viewer_id))
        run_db(_cleanup(workspace_id, member_id))


def test_member_requires_dataset_view_for_dashboard_dataset_routes() -> None:
    workspace_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    member_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, admin_id, connection_id, dataset_id))
    run_db(_seed_workspace_user(workspace_id, member_id, role="member"))

    try:
        client = TestClient(create_app())
        member_headers = _auth(member_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards"

        denied_list = client.get(base, headers=member_headers)
        assert denied_list.status_code == 403
        assert denied_list.json() == {
            "code": "PermissionDenied",
            "detail": "Missing dataset access: view",
        }

        run_db(
            _set_dataset_grant(
                workspace_id,
                dataset_id,
                member_id,
                can_view=True,
                can_chat=False,
            )
        )

        allowed_create = seed_report_response(
            base, json=_DASH_BODY, headers=member_headers
        )
        assert allowed_create.status_code == 201, allowed_create.text

        allowed_list = client.get(base, headers=member_headers)
        assert allowed_list.status_code == 200, allowed_list.text
        assert [dash["id"] for dash in allowed_list.json()] == [
            allowed_create.json()["id"]
        ]
    finally:
        run_db(_cleanup_workspace_user(member_id))
        run_db(_cleanup(workspace_id, admin_id))


def test_get_dashboard_resolves_parent_dataset_access() -> None:
    workspace_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    member_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    other_dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, admin_id, connection_id, dataset_id))
    run_db(_seed_workspace_user(workspace_id, member_id, role="member"))
    run_db(
        _seed_dataset(
            workspace_id,
            connection_id,
            other_dataset_id,
            table_name="customers",
        )
    )
    run_db(
        _set_dataset_grant(
            workspace_id,
            other_dataset_id,
            member_id,
            can_view=True,
            can_chat=False,
        )
    )

    try:
        client = TestClient(create_app())
        admin_headers = _auth(admin_id, workspace_id)
        member_headers = _auth(member_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards"

        created = seed_report_response(base, json=_DASH_BODY, headers=admin_headers)
        assert created.status_code == 201, created.text
        dash_id = created.json()["id"]
        accepted_version = _accept_title(
            client,
            workspace_id,
            dash_id,
            admin_headers,
            expected_version=created.json()["version"],
        )
        _publish_dashboard(
            client,
            workspace_id,
            dash_id,
            admin_headers,
            expected_version=accepted_version,
        )

        denied = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            headers=member_headers,
        )
        assert denied.status_code == 403
        assert denied.json() == {
            "code": "PermissionDenied",
            "detail": "Missing dashboard access",
        }

        run_db(
            _set_dataset_grant(
                workspace_id,
                dataset_id,
                member_id,
                can_view=True,
                can_chat=False,
            )
        )

        allowed = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            headers=member_headers,
        )
        assert allowed.status_code == 200, allowed.text
        assert allowed.json()["id"] == dash_id
    finally:
        run_db(_cleanup_workspace_user(member_id))
        run_db(_cleanup(workspace_id, admin_id))


def test_published_report_rejects_workspace_visibility() -> None:
    workspace_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    viewer_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, admin_id, connection_id, dataset_id))
    run_db(
        _seed_workspace_user(
            workspace_id,
            viewer_id,
            role="viewer",
            display_name="Workspace Viewer",
        )
    )

    try:
        client = TestClient(create_app())
        admin_headers = _auth(admin_id, workspace_id)
        viewer_headers = _auth(viewer_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards"

        created = seed_report_response(base, json=_DASH_BODY, headers=admin_headers)
        assert created.status_code == 201, created.text
        dash_id = created.json()["id"]
        accepted_version = _accept_title(
            client,
            workspace_id,
            dash_id,
            admin_headers,
            expected_version=created.json()["version"],
        )
        _publish_dashboard(
            client,
            workspace_id,
            dash_id,
            admin_headers,
            expected_version=accepted_version,
        )

        denied = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            headers=viewer_headers,
        )
        assert denied.status_code == 403

        updated = client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}/visibility",
            json={"visibility": "workspace"},
            headers=admin_headers,
        )
        assert updated.status_code == 422, updated.text
        assert updated.json()["detail"] == (
            "Published reports can be shared only with Dataset members"
        )

        still_denied = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            headers=viewer_headers,
        )
        assert still_denied.status_code == 403
    finally:
        run_db(_cleanup_workspace_user(viewer_id))
        run_db(_cleanup(workspace_id, admin_id))


def test_list_shared_dashboards_includes_workspace_visible_without_grant() -> None:
    workspace_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    viewer_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, admin_id, connection_id, dataset_id))
    run_db(
        _seed_workspace_user(
            workspace_id,
            viewer_id,
            role="viewer",
            display_name="Shared Dash Viewer",
        )
    )

    try:
        client = TestClient(create_app())
        admin_headers = _auth(admin_id, workspace_id)
        viewer_headers = _auth(viewer_id, workspace_id)
        create_base = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards"

        created = seed_report_response(
            create_base,
            json={"title": "Order performance overview"},
            headers=admin_headers,
        )
        assert created.status_code == 201, created.text
        dash_id = created.json()["id"]

        updated = client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}/visibility",
            json={"visibility": "workspace"},
            headers=admin_headers,
        )
        assert updated.status_code == 200, updated.text

        listed = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/shared",
            headers=viewer_headers,
        )
        assert listed.status_code == 200, listed.text
        assert listed.json() == [
            {
                "id": dash_id,
                "dataset_id": str(dataset_id),
                "title": "Order performance overview",
                "table_name": "orders",
                "visibility": "workspace",
                "version": 2,
            }
        ]
    finally:
        run_db(_cleanup_workspace_user(viewer_id))
        run_db(_cleanup(workspace_id, admin_id))


def test_list_shared_dashboards_excludes_dashboards_from_viewable_datasets() -> None:
    workspace_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    member_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, admin_id, connection_id, dataset_id))
    run_db(
        _seed_workspace_user(
            workspace_id,
            member_id,
            role="member",
            display_name="Dataset Member",
        )
    )
    run_db(
        _set_dataset_grant(
            workspace_id,
            dataset_id,
            member_id,
            can_view=True,
            can_chat=False,
        )
    )

    try:
        client = TestClient(create_app())
        admin_headers = _auth(admin_id, workspace_id)
        member_headers = _auth(member_id, workspace_id)
        create_base = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards"

        created = seed_report_response(
            create_base,
            json={"title": "Dataset dashboard"},
            headers=admin_headers,
        )
        assert created.status_code == 201, created.text

        listed = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/shared",
            headers=member_headers,
        )
        assert listed.status_code == 200, listed.text
        assert listed.json() == []
    finally:
        run_db(_cleanup_workspace_user(member_id))
        run_db(_cleanup(workspace_id, admin_id))


def test_admin_only_dataset_workspace_dashboard_denies_non_admin() -> None:
    workspace_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    member_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, admin_id, connection_id, dataset_id))
    run_db(_seed_workspace_user(workspace_id, member_id, role="member"))
    run_db(_set_dataset_admin_only(workspace_id, dataset_id))

    try:
        client = TestClient(create_app())
        admin_headers = _auth(admin_id, workspace_id)
        member_headers = _auth(member_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards"

        created = seed_report_response(base, json=_DASH_BODY, headers=admin_headers)
        assert created.status_code == 201, created.text
        dash_id = created.json()["id"]

        updated = client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}/visibility",
            json={"visibility": "workspace"},
            headers=admin_headers,
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["can_edit"] is True

        denied = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            headers=member_headers,
        )
        assert denied.status_code == 403, denied.text

        admin_view = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            headers=admin_headers,
        )
        assert admin_view.status_code == 200, admin_view.text
        assert admin_view.json()["can_edit"] is True
        assert admin_view.json()["can_manage_sharing"] is True
    finally:
        run_db(_cleanup_workspace_user(member_id))
        run_db(_cleanup(workspace_id, admin_id))


def test_private_dashboard_limits_access_to_creator_and_admin() -> None:
    workspace_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    creator_id = uuid.uuid4()
    member_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, admin_id, connection_id, dataset_id))
    run_db(_seed_workspace_user(workspace_id, creator_id, role="member"))
    run_db(_seed_workspace_user(workspace_id, member_id, role="member"))
    run_db(
        _set_dataset_grant(
            workspace_id,
            dataset_id,
            creator_id,
            can_view=True,
            can_chat=True,
        )
    )
    run_db(
        _set_dataset_grant(
            workspace_id,
            dataset_id,
            member_id,
            can_view=True,
            can_chat=False,
        )
    )

    try:
        client = TestClient(create_app())
        admin_headers = _auth(admin_id, workspace_id)
        creator_headers = _auth(creator_id, workspace_id)
        member_headers = _auth(member_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards"

        created = seed_report_response(base, json=_DASH_BODY, headers=creator_headers)
        assert created.status_code == 201, created.text
        dash_id = created.json()["id"]

        updated = client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}/visibility",
            json={"visibility": "private"},
            headers=creator_headers,
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["visibility"] == "private"
        assert updated.json()["can_manage_sharing"] is True

        denied = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            headers=member_headers,
        )
        assert denied.status_code == 403
        assert denied.json() == {
            "code": "PermissionDenied",
            "detail": "Missing dashboard access",
        }

        member_list = client.get(base, headers=member_headers)
        assert member_list.status_code == 200, member_list.text
        assert member_list.json() == []

        creator_list = client.get(base, headers=creator_headers)
        assert creator_list.status_code == 200, creator_list.text
        assert [item["id"] for item in creator_list.json()] == [dash_id]

        admin_list = client.get(base, headers=admin_headers)
        assert admin_list.status_code == 200, admin_list.text
        assert [item["id"] for item in admin_list.json()] == [dash_id]

        creator_ok = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            headers=creator_headers,
        )
        assert creator_ok.status_code == 200, creator_ok.text
        assert creator_ok.json()["can_manage_sharing"] is True

        admin_ok = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            headers=admin_headers,
        )
        assert admin_ok.status_code == 200, admin_ok.text
    finally:
        run_db(_cleanup_workspace_user(member_id))
        run_db(_cleanup_workspace_user(creator_id))
        run_db(_cleanup(workspace_id, admin_id))


def test_put_dashboard_visibility_requires_share_manage_and_records_audit() -> None:
    workspace_id = uuid.uuid4()
    member_id = uuid.uuid4()
    viewer_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, member_id, connection_id, dataset_id, role="member"))
    run_db(
        _set_dataset_grant(
            workspace_id,
            dataset_id,
            member_id,
            can_view=True,
            can_chat=True,
        )
    )
    run_db(_seed_workspace_user(workspace_id, viewer_id, role="viewer"))
    run_db(
        _set_dataset_grant(
            workspace_id,
            dataset_id,
            viewer_id,
            can_view=True,
            can_chat=False,
        )
    )

    try:
        client = TestClient(create_app())
        member_headers = _auth(member_id, workspace_id)
        viewer_headers = _auth(viewer_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards"

        created = seed_report_response(base, json=_DASH_BODY, headers=member_headers)
        assert created.status_code == 201, created.text
        dash_id = created.json()["id"]

        forbidden = client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}/visibility",
            json={"visibility": "workspace"},
            headers=viewer_headers,
        )
        assert forbidden.status_code == 403
        assert forbidden.json() == {
            "code": "PermissionDenied",
            "detail": "Missing dashboard share-management access",
        }

        updated = client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}/visibility",
            json={"visibility": "workspace"},
            headers=member_headers,
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["visibility"] == "workspace"

        audit_rows = run_db(_dashboard_audit_events(workspace_id, uuid.UUID(dash_id)))
        assert audit_rows[-1] == {
            "event": "dashboard.visibility_changed",
            "payload": {
                "from_visibility": "dataset",
                "to_visibility": "workspace",
            },
        }
    finally:
        run_db(_cleanup_workspace_user(viewer_id))
        run_db(_cleanup(workspace_id, member_id))


def test_dashboard_viewer_grant_allows_authorized_dataset_member_access() -> None:
    workspace_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    viewer_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, admin_id, connection_id, dataset_id))
    run_db(_seed_workspace_user(workspace_id, viewer_id, role="viewer"))
    run_db(
        _set_dataset_grant(
            workspace_id,
            dataset_id,
            viewer_id,
            can_view=True,
            can_chat=False,
        )
    )

    try:
        client = TestClient(create_app())
        admin_headers = _auth(admin_id, workspace_id)
        viewer_headers = _auth(viewer_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards"

        created = seed_report_response(base, json=_DASH_BODY, headers=admin_headers)
        assert created.status_code == 201, created.text
        dash_id = created.json()["id"]
        made_private = client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}/visibility",
            json={"visibility": "private"},
            headers=admin_headers,
        )
        assert made_private.status_code == 200, made_private.text
        accepted_version = _accept_title(
            client,
            workspace_id,
            dash_id,
            admin_headers,
            expected_version=made_private.json()["version"],
        )
        _publish_dashboard(
            client,
            workspace_id,
            dash_id,
            admin_headers,
            expected_version=accepted_version,
        )

        denied = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            headers=viewer_headers,
        )
        assert denied.status_code == 403

        grant = client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}/shares/viewers/{viewer_id}",
            headers=admin_headers,
        )
        assert grant.status_code == 200, grant.text
        assert grant.json()["has_viewer_grant"] is True

        shares = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}/shares",
            headers=admin_headers,
        )
        assert shares.status_code == 200, shares.text
        assert shares.json()["viewers"] == [
            {
                "id": str(viewer_id),
                "email": f"{viewer_id}@example.com",
                "display_name": "Extra Dash User",
                "role": "viewer",
                "has_viewer_grant": True,
                "has_dataset_access": True,
            }
        ]

        allowed = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            headers=viewer_headers,
        )
        assert allowed.status_code == 200, allowed.text

        dataset_allowed = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}",
            headers=viewer_headers,
        )
        assert dataset_allowed.status_code == 200

        edit_denied = client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            json={"title": "Nope"},
            headers=viewer_headers,
        )
        assert edit_denied.status_code == 403

        revoked = client.delete(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}/shares/viewers/{viewer_id}",
            headers=admin_headers,
        )
        assert revoked.status_code == 204

        revoked_missing = client.delete(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}/shares/viewers/{viewer_id}",
            headers=admin_headers,
        )
        assert revoked_missing.status_code == 404

        denied_again = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            headers=viewer_headers,
        )
        assert denied_again.status_code == 403
        revoked_pdf = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}/export.pdf",
            headers=viewer_headers,
        )
        assert revoked_pdf.status_code == 403

        audit_rows = run_db(_dashboard_audit_events(workspace_id, uuid.UUID(dash_id)))
        assert [row["event"] for row in audit_rows[-2:]] == [
            "dashboard.viewer_granted",
            "dashboard.viewer_revoked",
        ]
    finally:
        run_db(_cleanup_workspace_user(viewer_id))
        run_db(_cleanup(workspace_id, admin_id))


def test_a_published_report_keeps_and_accepts_member_only_share_links(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ETCHBI_PUBLIC_APP_URL", "https://team.example.test:8443/")
    workspace_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    pin_id = uuid.uuid4()

    # A local .env may define bootstrap ids, which give anonymous requests an
    # auth context and shift the denied status from 401. Blank them so this
    # test behaves the same locally and in CI.
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()

    run_db(_seed(workspace_id, admin_id, connection_id, dataset_id))

    async def _seed_pin_for_dashboard() -> None:
        async with metadata_session() as session:
            await _seed_pin(
                session,
                workspace_id,
                dataset_id,
                pin_id,
            )
            await session.commit()

    run_db(_seed_pin_for_dashboard())

    try:
        client = TestClient(create_app())
        admin_headers = _auth(admin_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards"

        created = seed_report_response(base, json=_DASH_BODY, headers=admin_headers)
        assert created.status_code == 201, created.text
        dash_id = created.json()["id"]

        updated = client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            json={
                # `title` is included so this same PUT also accepts it
                # (REP-012 / UX 8.1) — otherwise the `publish` call below
                # would be refused with `title_required`.
                "title": _DASH_BODY["title"],
                "layout": [{"i": str(pin_id), "x": 0, "y": 0, "w": 6, "h": 4}],
                "expected_version": 1,
            },
            headers=admin_headers,
        )
        assert updated.status_code == 200, updated.text

        _publish_dashboard(
            client,
            workspace_id,
            dash_id,
            admin_headers,
            expected_version=updated.json()["version"],
        )

        created_link = client.post(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}/shares/links",
            headers=admin_headers,
        )
        assert created_link.status_code == 201, created_link.text
        share_url = created_link.json()["share_url"]
        assert share_url.partition("?")[0] == (
            f"https://team.example.test:8443/datasets/{dataset_id}/dashboards/{dash_id}"
        )
        assert "share_token=" in share_url
        share_token = share_url.split("share_token=", 1)[1]

        # A published report accepts a new link too: it opens for a signed-in
        # member of the Workspace only (ADR 0011, amended 2026-10-01).
        second_link = client.post(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}/shares/links",
            headers=admin_headers,
        )
        assert second_link.status_code == 201, second_link.text

        shares = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}/shares",
            headers=admin_headers,
        )
        assert shares.status_code == 200, shares.text
        assert len(shares.json()["links"]) == 2

        link_url = (
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}"
            f"?share_token={share_token}"
        )
        member_view = client.get(link_url, headers=admin_headers)
        assert member_view.status_code == 200, member_view.text
        assert member_view.json()["is_draft"] is False
        assert member_view.json()["can_edit"] is False

        anonymous = client.get(link_url)
        assert anonymous.status_code == 401, anonymous.text

        revoked = client.delete(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}/shares/links/"
            f"{created_link.json()['id']}",
            headers=admin_headers,
        )
        assert revoked.status_code == 204

        audit_rows = run_db(_dashboard_audit_events(workspace_id, uuid.UUID(dash_id)))
        assert audit_rows[-1]["event"] == "dashboard.share_link_revoked"
    finally:
        get_settings.cache_clear()
        run_db(_cleanup(workspace_id, admin_id))


# ─── Test #8: cross-workspace returns 404 ────────────────────────────────────


async def _seed_pin(
    session,
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    pin_id: uuid.UUID,
    *,
    title: str = "Monthly Revenue",
    sql: str = "SELECT month, revenue FROM t",
    widget_spec: str = (
        '{"widget":"ranked_breakdown","version":1,"eyebrow":"Breakdown",'
        '"title":"Revenue by region","x_label":"Revenue",'
        '"label_key":"region","value_key":"revenue",'
        '"items":[{"label":"Seed","value":1}]}'
    ),
    result_rows: str = '[{"month": "Jan", "revenue": 1000}]',
    soft_deleted_at: datetime | None = None,
    conversation_id: uuid.UUID | None = None,
    turn_id: uuid.UUID | None = None,
) -> None:
    vals: dict = {
        "id": pin_id,
        "ws": workspace_id,
        "ds": dataset_id,
        "title": title,
        "sql": sql,
        "widget_spec": widget_spec,
        "rows": result_rows,
    }
    soft_col = ", soft_deleted_at" if soft_deleted_at is not None else ""
    soft_val = ", :sda" if soft_deleted_at is not None else ""
    if soft_deleted_at is not None:
        vals["sda"] = soft_deleted_at
    # conversation_id/turn_id: the pin↔turn/conversation provenance surfaced
    # to editors as `source_turn_id`/`source_conversation_id` (see
    # test_public_dashboard_read_omits_member_and_conversation_identifiers).
    # `turn_id` carries no FK (turns can be pruned independently), but
    # `conversation_id` does — callers must seed a real conversations row.
    conv_col = ", conversation_id" if conversation_id is not None else ""
    conv_val = ", :conversation_id" if conversation_id is not None else ""
    turn_col = ", turn_id" if turn_id is not None else ""
    turn_val = ", :turn_id" if turn_id is not None else ""
    if conversation_id is not None:
        vals["conversation_id"] = conversation_id
    if turn_id is not None:
        vals["turn_id"] = turn_id
    await session.execute(
        text(
            f"""
            INSERT INTO pins (
                id, workspace_id, dataset_id,
                title, original_question, sql,
                widget_spec, widget_catalog_version, skill_version,
                time_reference_mode, last_result_rows{soft_col}
                {conv_col}{turn_col}
            ) VALUES (
                :id, :ws, :ds,
                :title, 'show revenue', :sql,
                CAST(:widget_spec AS jsonb), 'v1', 'analytics-viz/v2',
                'rolling_30d', CAST(:rows AS jsonb){soft_val}
                {conv_val}{turn_val}
            )
            """
        ),
        vals,
    )
    version_id = await create_version_in_session(
        session,
        workspace_id=workspace_id,
        pin_id=pin_id,
        version=1,
        change_reason="created",
        changed_fields=[],
        created_by=None,
        sql=sql,
        statements=None,
        widget_spec=json.loads(widget_spec),
        semantic_layer_version=None,
        widget_catalog_version="v1",
        skill_version="analytics-viz/v2",
        time_reference_mode="rolling_30d",
    )
    await session.execute(
        text(
            "UPDATE pins SET current_version_id = :version_id, "
            "last_result_version_id = :version_id WHERE id = :pin_id"
        ),
        {"version_id": version_id, "pin_id": pin_id},
    )


# ─── Test #9: hydrated GET embeds pin fields per tile ────────────────────────


def test_hydrated_get_embeds_pin_fields_per_tile() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    pin_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    async def _extra_seed() -> None:
        async with metadata_session() as session:
            await _seed_pin(session, workspace_id, dataset_id, pin_id)
            await session.commit()

    run_db(_extra_seed())

    try:
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards"

        # Create dashboard, then PUT layout referencing the pin
        created = seed_report_response(base, json=_DASH_BODY, headers=headers)
        dash_id = created.json()["id"]

        put_resp = client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            json={
                "layout": [{"i": str(pin_id), "x": 0, "y": 0, "w": 6, "h": 4}],
                "expected_version": 1,
            },
            headers=headers,
        )
        assert put_resp.status_code == 200, put_resp.text

        get_resp = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            headers=headers,
        )
        assert get_resp.status_code == 200
        data = get_resp.json()

        assert len(data["layout"]) == 1
        tile = data["layout"][0]
        assert tile["i"] == str(pin_id)
        assert tile["pin_title"] == "Monthly Revenue"
        assert tile["pin_result_columns"] == ["month", "revenue"]
        assert tile["pin_unavailable"] is False
        assert tile["refresh_status"] == "ok"
        assert tile["drift_status"] == []
        assert tile["widget_spec"] is not None
        # Provenance + trace pointer for the live-tile chrome (origin badge +
        # "view trace" deep-link). The seeded pin uses the server defaults.
        assert tile["origin"] == "manual"
        assert tile["source_turn_id"] is None
        assert tile["source_conversation_id"] is None
    finally:
        run_db(_cleanup(workspace_id, user_id))


_WRONG_METRIC_KEEP_VALIDATION = (
    '{"status":"qualify","contract_id":"c-keep","findings":[{'
    '"code":"wrong_metric","stage":"semantic","severity":"repairable",'
    '"message":"A required metric identifier is absent from the SQL."}]}'
)


# ─── Test #10: hydration does not leak cross-dataset pins ────────────────────


def test_hydrated_get_flags_cross_dataset_pin_unavailable() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    other_dataset_id = uuid.uuid4()
    pin_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    async def _extra_seed() -> None:
        async with metadata_session() as session:
            await session.execute(
                text(
                    """
                    INSERT INTO datasets (
                        id, workspace_id, connection_id,
                        schema_name, table_name, kind,
                        semantic_layer, profiling, starter_questions,
                        configurator_state
                    ) VALUES (
                        :id, :ws, :conn,
                        'public', 'customers', 'table',
                        '{}'::jsonb, '{}'::jsonb, '[]'::jsonb,
                        'ready'
                    )
                    """
                ),
                {"id": other_dataset_id, "ws": workspace_id, "conn": connection_id},
            )
            await _seed_pin(session, workspace_id, other_dataset_id, pin_id)
            await session.commit()

    run_db(_extra_seed())

    try:
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards"

        created = seed_report_response(base, json=_DASH_BODY, headers=headers)
        dash_id = created.json()["id"]
        put_resp = client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            json={
                "layout": [{"i": str(pin_id), "x": 0, "y": 0, "w": 6, "h": 4}],
                "expected_version": 1,
            },
            headers=headers,
        )
        assert put_resp.status_code == 404, put_resp.text

        # Also protect hydration of an invalid layout saved before this check.
        run_db(
            update_dashboard(
                workspace_id,
                uuid.UUID(dash_id),
                layout=[{"i": str(pin_id), "x": 0, "y": 0, "w": 6, "h": 4}],
            )
        )

        get_resp = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            headers=headers,
        )
        tile = get_resp.json()["layout"][0]
        assert tile["pin_unavailable"] is True
        assert tile["pin_title"] is None
        assert tile["widget_spec"] is None
    finally:
        run_db(_cleanup(workspace_id, user_id))


# ─── Test #11: layout decorations survive hydration ─────────────────────────


def test_hydrated_get_preserves_section_heading_decoration() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards"

        created = seed_report_response(base, json=_DASH_BODY, headers=headers)
        dash_id = created.json()["id"]
        put_resp = client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            json={
                "layout": [
                    {
                        "i": "heading-1",
                        "item_type": "decoration",
                        "x": 0,
                        "y": 0,
                        "w": 12,
                        "h": 2,
                        "widget_spec": {
                            "widget": "section_heading",
                            "version": 1,
                            "eyebrow": "Executive summary",
                            "text": "Revenue performance",
                        },
                    }
                ],
                "expected_version": 1,
            },
            headers=headers,
        )
        assert put_resp.status_code == 200, put_resp.text

        get_resp = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            headers=headers,
        )
        assert get_resp.status_code == 200, get_resp.text
        tile = get_resp.json()["layout"][0]
        assert tile["item_type"] == "decoration"
        assert tile["i"] == "heading-1"
        assert tile["widget_spec"] == {
            "widget": "section_heading",
            "version": 1,
            "eyebrow": "Executive summary",
            "text": "Revenue performance",
        }
        assert tile["pin_unavailable"] is False
        assert tile["pin_result_columns"] == []
    finally:
        run_db(_cleanup(workspace_id, user_id))


# ─── Test #11: soft-deleted pin flagged pin_unavailable ──────────────────────


def test_hydrated_get_flags_unavailable_pin() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    pin_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    async def _extra_seed() -> None:
        async with metadata_session() as session:
            await _seed_pin(
                session,
                workspace_id,
                dataset_id,
                pin_id,
            )
            await session.commit()

    run_db(_extra_seed())

    async def _delete_pin() -> None:
        async with metadata_session() as session, session.begin():
            await session.execute(
                text("UPDATE pins SET soft_deleted_at = now() WHERE id = :pin"),
                {"pin": pin_id},
            )

    try:
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards"

        created = seed_report_response(base, json=_DASH_BODY, headers=headers)
        dash_id = created.json()["id"]

        client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            json={
                "layout": [{"i": str(pin_id), "x": 0, "y": 0, "w": 6, "h": 4}],
                "expected_version": 1,
            },
            headers=headers,
        )

        run_db(_delete_pin())
        get_resp = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            headers=headers,
        )
        tile = get_resp.json()["layout"][0]
        assert tile["pin_unavailable"] is True
        assert tile["pin_title"] is None
    finally:
        run_db(_cleanup(workspace_id, user_id))


# ─── Test #11: PUT with layout updates layout and bumps version ───────────────


def test_put_with_layout_updates_and_bumps_version() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))
    pin_id = uuid.uuid4()

    async def _extra_seed() -> None:
        async with metadata_session() as session, session.begin():
            await _seed_pin(session, workspace_id, dataset_id, pin_id)

    run_db(_extra_seed())

    try:
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards"

        created = seed_report_response(base, json=_DASH_BODY, headers=headers)
        dash_id = created.json()["id"]
        assert created.json()["version"] == 1

        new_layout = [{"i": str(pin_id), "x": 0, "y": 0, "w": 4, "h": 3}]
        put_resp = client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            json={"layout": new_layout, "expected_version": 1},
            headers=headers,
        )
        assert put_resp.status_code == 200, put_resp.text
        assert put_resp.json()["version"] == 2

        # Stale version → 409
        conflict = client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            json={"layout": new_layout, "expected_version": 1},
            headers=headers,
        )
        assert conflict.status_code == 409
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_get_swap_options_returns_disabled_reasons() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    pin_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    async def _extra_seed() -> None:
        async with metadata_session() as session:
            await _seed_pin(
                session,
                workspace_id,
                dataset_id,
                pin_id,
                widget_spec=(
                    '{"widget":"tabular","version":1,"eyebrow":"Table",'
                    '"title":"Revenue by region",'
                    '"columns":['
                    '{"key":"region","label":"Region","type":"string"},'
                    '{"key":"revenue","label":"Revenue","type":"number"}'
                    '],"rows":[{"region":"Seed","revenue":1}]}'
                ),
                result_rows=(
                    '[{"region":"North America","revenue":1040000},'
                    '{"region":"EMEA","revenue":687000}]'
                ),
            )
            await session.commit()

    run_db(_extra_seed())

    try:
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards"

        created = seed_report_response(base, json=_DASH_BODY, headers=headers)
        dash_id = created.json()["id"]

        client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            json={
                "layout": [{"i": str(pin_id), "x": 0, "y": 0, "w": 6, "h": 4}],
                "expected_version": 1,
            },
            headers=headers,
        )

        resp = client.get(
            (
                f"/api/workspaces/{workspace_id}/dashboards/{dash_id}"
                f"/tiles/{pin_id}/swap-options"
            ),
            headers=headers,
        )

        assert resp.status_code == 200, resp.text
        assert resp.json() == {
            "options": [
                {
                    "widget": "prose",
                    "compatible": False,
                    "reason": "Not compatible with this widget",
                },
                {
                    "widget": "single_number",
                    "compatible": False,
                    "reason": "Not compatible with this widget",
                },
                {
                    "widget": "time_trend",
                    "compatible": False,
                    "reason": "No date column in this pin",
                },
                {
                    "widget": "ranked_breakdown",
                    "compatible": True,
                    "reason": None,
                },
                {"widget": "tabular", "compatible": False, "reason": "Current widget"},
                {"widget": "pivot_table", "compatible": True, "reason": None},
            ]
        }
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_post_swap_returns_compatible_widget_spec() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    pin_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    async def _extra_seed() -> None:
        async with metadata_session() as session:
            await _seed_pin(
                session,
                workspace_id,
                dataset_id,
                pin_id,
                widget_spec=(
                    '{"widget":"ranked_breakdown","version":1,"eyebrow":"Breakdown",'
                    '"title":"Revenue by region","x_label":"Revenue",'
                    '"label_key":"region","value_key":"revenue",'
                    '"items":[{"label":"Seed","value":1}]}'
                ),
                result_rows=(
                    '[{"region":"North America","revenue":1040000},'
                    '{"region":"EMEA","revenue":687000}]'
                ),
            )
            await session.commit()

    run_db(_extra_seed())

    try:
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards"

        created = seed_report_response(base, json=_DASH_BODY, headers=headers)
        dash_id = created.json()["id"]

        client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            json={
                "layout": [{"i": str(pin_id), "x": 0, "y": 0, "w": 6, "h": 4}],
                "expected_version": 1,
            },
            headers=headers,
        )

        resp = client.post(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}/tiles/{pin_id}/swap",
            json={"target_widget": "tabular"},
            headers=headers,
        )

        assert resp.status_code == 200, resp.text
        assert resp.json() == {
            "widget": "tabular",
            "version": 1,
            "eyebrow": "Breakdown",
            "title": "Revenue by region",
            "columns": [
                {"key": "region", "label": "Region", "type": "string"},
                {
                    "key": "revenue",
                    "label": "Revenue",
                    "type": "number",
                    "format": "currency",
                },
            ],
            "rows": [
                {"region": "North America", "revenue": 1040000},
                {"region": "EMEA", "revenue": 687000},
            ],
        }
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_post_swap_returns_400_for_incompatible_target() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    pin_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    async def _extra_seed() -> None:
        async with metadata_session() as session:
            await _seed_pin(
                session,
                workspace_id,
                dataset_id,
                pin_id,
                result_rows=(
                    '[{"region":"North America","revenue":1040000},'
                    '{"region":"EMEA","revenue":687000}]'
                ),
            )
            await session.commit()

    run_db(_extra_seed())

    try:
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards"

        created = seed_report_response(base, json=_DASH_BODY, headers=headers)
        dash_id = created.json()["id"]

        client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            json={
                "layout": [{"i": str(pin_id), "x": 0, "y": 0, "w": 6, "h": 4}],
                "expected_version": 1,
            },
            headers=headers,
        )

        resp = client.post(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}/tiles/{pin_id}/swap",
            json={"target_widget": "time_trend"},
            headers=headers,
        )

        assert resp.status_code == 400
        assert "not compatible" in resp.json()["detail"]
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_get_tile_data_reexecutes_pin_sql_with_filters(monkeypatch) -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    expected_dataset_id = dataset_id
    pin_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    async def _extra_seed() -> None:
        async with metadata_session() as session:
            await _seed_pin(
                session,
                workspace_id,
                dataset_id,
                pin_id,
                sql="SELECT region, revenue FROM orders",
                result_rows=(
                    '[{"region":"North America","revenue":1040000},'
                    '{"region":"EMEA","revenue":687000}]'
                ),
            )
            await session.commit()

    run_db(_extra_seed())

    try:
        import backend.api.routes.dashboards as dashboards_route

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
                assert purpose == "dashboard_tile_data"
                assert dataset_id == expected_dataset_id
                assert conversation_id is None
                assert "SELECT region, revenue FROM orders" in sql
                assert "WHERE region = 'EMEA'" in sql
                return type(
                    "QueryResult",
                    (),
                    {
                        "rows": [
                            {"region": "EMEA", "revenue": 687000},
                        ]
                    },
                )()

        monkeypatch.setattr(
            dashboards_route,
            "build_customer_pool",
            lambda: StubCustomerPool(),
        )

        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards"

        created = seed_report_response(base, json=_DASH_BODY, headers=headers)
        dash_id = created.json()["id"]

        client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            json={
                "layout": [{"i": str(pin_id), "x": 0, "y": 0, "w": 6, "h": 4}],
                "expected_version": 1,
            },
            headers=headers,
        )

        resp = client.get(
            (
                f"/api/workspaces/{workspace_id}/dashboards/{dash_id}"
                f"/tiles/{pin_id}/data?filters=region:EMEA"
            ),
            headers=headers,
        )

        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["widget_spec"] == {
            "widget": "ranked_breakdown",
            "version": 1,
            "eyebrow": "Breakdown",
            "title": "Revenue by region",
            "x_label": "Revenue",
            "label_key": "region",
            "value_key": "revenue",
            "value_format": "currency",
            "items": [{"label": "EMEA", "value": 687000}],
        }
        assert body["applied_columns"] == ["region"]
        assert body["constrained_columns"] == []
        assert body["not_affected_columns"] == []
        # A pin with no period slots is a view the Period control does not move.
        assert body["period_applies"] is False
        assert body["date_range_status"] == "not_affected"
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_force_refresh_bypasses_default_tile_cache_and_preserves_it_on_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    pin_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    async def _extra_seed() -> None:
        async with metadata_session() as session:
            await _seed_pin(
                session,
                workspace_id,
                dataset_id,
                pin_id,
                sql="SELECT region, revenue FROM orders",
                widget_spec=(
                    '{"widget":"ranked_breakdown","version":1,'
                    '"eyebrow":"Breakdown","title":"Revenue by region",'
                    '"x_label":"Revenue","label_key":"region",'
                    '"value_key":"revenue","value_format":"currency",'
                    '"items":[{"label":"Seed","value":1}]}'
                ),
                result_rows='[{"region":"Seed","revenue":1}]',
            )
            await session.commit()

    run_db(_extra_seed())

    try:
        import backend.api.routes.dashboards as dashboards_route
        from backend.shared.errors import CustomerDBQueryError

        class StubCustomerPool:
            fail = False
            calls = 0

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
                self.calls += 1
                assert requested_workspace_id == workspace_id
                assert requested_connection_id == connection_id
                assert purpose == "dashboard_tile_data"
                assert dataset_id == dataset_id_expected
                assert conversation_id is None
                assert "SELECT region, revenue FROM orders" in sql
                if self.fail:
                    raise CustomerDBQueryError("database unavailable")
                return type(
                    "QueryResult",
                    (),
                    {"rows": [{"region": "Fresh", "revenue": 99}]},
                )()

        dataset_id_expected = dataset_id
        pool = StubCustomerPool()
        monkeypatch.setattr(dashboards_route, "build_customer_pool", lambda: pool)

        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards"
        created = seed_report_response(base, json=_DASH_BODY, headers=headers)
        dash_id = created.json()["id"]
        client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            json={
                "layout": [{"i": str(pin_id), "x": 0, "y": 0, "w": 6, "h": 4}],
                "expected_version": 1,
            },
            headers=headers,
        )
        url = f"/api/workspaces/{workspace_id}/dashboards/{dash_id}/tiles/{pin_id}/data"

        cached = client.get(url, headers=headers)
        assert cached.status_code == 200, cached.text
        assert cached.json()["widget_spec"]["items"] == [{"label": "Seed", "value": 1}]
        assert pool.calls == 0

        refreshed = client.get(f"{url}?force_refresh=true", headers=headers)
        assert refreshed.status_code == 200, refreshed.text
        assert refreshed.json()["widget_spec"]["items"] == [
            {"label": "Fresh", "value": 99}
        ]
        assert pool.calls == 1

        pool.fail = True
        failed = client.get(f"{url}?force_refresh=true", headers=headers)
        assert failed.status_code == 200, failed.text
        assert failed.json()["reason"] == "query_failed"
        assert failed.json()["widget_spec"]["items"] == [{"label": "Seed", "value": 1}]
        assert pool.calls == 2

        async def _cached_rows() -> str:
            async with metadata_session() as session:
                result = await session.execute(
                    text("SELECT last_result_rows::text FROM pins WHERE id = :pin_id"),
                    {"pin_id": pin_id},
                )
                return result.scalar_one()

        assert json.loads(run_db(_cached_rows())) == [{"region": "Seed", "revenue": 1}]
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_tile_data_omits_unavailable_time_trend_comparison_but_keeps_primary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    pin_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    widget_spec = {
        "widget": "time_trend",
        "version": 1,
        "eyebrow": "Trend",
        "title": "Revenue by month",
        "x_label": "Month",
        "y_label": "Revenue",
        "x_key": "month",
        "series": {
            "name": "Revenue",
            "value_key": "revenue",
            "points": [{"x": "May 2026", "y": 12}],
        },
        "comparison": {
            "name": "Previous period",
            "baseline_key": "previous_revenue",
            "points": [{"x": "May 2026", "y": 8}],
        },
    }
    sql = (
        "SELECT date_trunc('month', ordered_at)::date AS month, "
        "SUM(revenue) FILTER (WHERE ordered_at >= {{period_start}} "
        "AND ordered_at < {{period_end}}) AS revenue, "
        "SUM(revenue) FILTER (WHERE ordered_at >= {{previous_start}} "
        "AND ordered_at < {{previous_end}}) AS previous_revenue "
        "FROM orders GROUP BY 1 ORDER BY 1"
    )

    async def _extra_seed() -> None:
        async with metadata_session() as session:
            await _seed_pin(
                session,
                workspace_id,
                dataset_id,
                pin_id,
                sql=sql,
                widget_spec=json.dumps(widget_spec),
                result_rows='[{"month":"2026-05-01","revenue":12,"previous_revenue":8}]',
            )
            await session.execute(
                text(
                    "UPDATE pins SET period_default = CAST(:period AS jsonb) "
                    "WHERE id = :pin_id"
                ),
                {
                    "pin_id": pin_id,
                    "period": (
                        '{"kind":"fixed","start":"2026-06-01","end":"2026-07-01"}'
                    ),
                },
            )
            await session.commit()

    run_db(_extra_seed())

    try:
        import backend.api.routes.dashboards as dashboards_route

        class StubCustomerPool:
            empty_primary = False

            async def execute(
                self,
                requested_workspace_id,
                requested_connection_id,
                requested_sql,
                *,
                purpose,
                dataset_id=None,
                conversation_id=None,
            ):
                assert requested_workspace_id == workspace_id
                assert requested_connection_id == connection_id
                assert purpose == "dashboard_tile_data"
                assert dataset_id == dataset_id_expected
                assert conversation_id is None
                assert "{{period_start}}" not in requested_sql
                assert "{{previous_start}}" not in requested_sql
                return type(
                    "QueryResult",
                    (),
                    {
                        "rows": [
                            {
                                "month": date(2026, 6, 1),
                                "revenue": None if self.empty_primary else 25,
                                "previous_revenue": None,
                            }
                        ]
                    },
                )()

        dataset_id_expected = dataset_id
        pool = StubCustomerPool()
        monkeypatch.setattr(
            dashboards_route,
            "_dataset_anchor",
            lambda *_args: asyncio.sleep(0, result=datetime(2026, 6, 30).date()),
        )
        monkeypatch.setattr(dashboards_route, "build_customer_pool", lambda: pool)

        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards"
        created = seed_report_response(base, json=_DASH_BODY, headers=headers)
        dash_id = created.json()["id"]
        client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            json={
                "layout": [{"i": str(pin_id), "x": 0, "y": 0, "w": 6, "h": 4}],
                "expected_version": 1,
            },
            headers=headers,
        )

        response = client.get(
            (
                f"/api/workspaces/{workspace_id}/dashboards/{dash_id}"
                f"/tiles/{pin_id}/data?force_refresh=true"
            ),
            headers=headers,
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert "reason" not in body
        assert body["date_range_status"] == "applied"
        assert body["period_compares"] is False
        assert body["comparison_unavailable_reason"] == "no_valid_baseline"
        assert "comparison" not in body["widget_spec"]
        assert body["widget_spec"]["series"]["points"] == [{"x": "2026-06-01", "y": 25}]

        # An invalid primary chart must not be made to look successful merely
        # because removing its comparison was attempted.
        pool.empty_primary = True
        failed_primary = client.get(
            (
                f"/api/workspaces/{workspace_id}/dashboards/{dash_id}"
                f"/tiles/{pin_id}/data?force_refresh=true"
            ),
            headers=headers,
        )
        assert failed_primary.status_code == 200, failed_primary.text
        failure_body = failed_primary.json()
        assert failure_body["reason"] == "query_failed"
        assert "comparison_unavailable_reason" not in failure_body
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_get_tile_data_merges_repeated_column_filters_into_in_predicate(
    monkeypatch,
) -> None:
    """Repeated filters=column:value params for one column produce IN semantics."""
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    pin_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    async def _extra_seed() -> None:
        async with metadata_session() as session:
            await _seed_pin(
                session,
                workspace_id,
                dataset_id,
                pin_id,
                sql="SELECT region, revenue FROM orders",
                result_rows=(
                    '[{"region":"North America","revenue":1040000},'
                    '{"region":"EMEA","revenue":687000},'
                    '{"region":"APAC","revenue":455000}]'
                ),
            )
            await session.commit()

    run_db(_extra_seed())

    try:
        import backend.api.routes.dashboards as dashboards_route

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
                assert "WHERE region IN ('EMEA', 'APAC')" in sql
                return type(
                    "QueryResult",
                    (),
                    {
                        "rows": [
                            {"region": "EMEA", "revenue": 687000},
                            {"region": "APAC", "revenue": 455000},
                        ]
                    },
                )()

        monkeypatch.setattr(
            dashboards_route,
            "build_customer_pool",
            lambda: StubCustomerPool(),
        )

        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards"

        created = seed_report_response(base, json=_DASH_BODY, headers=headers)
        dash_id = created.json()["id"]

        client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            json={
                "layout": [{"i": str(pin_id), "x": 0, "y": 0, "w": 6, "h": 4}],
                "expected_version": 1,
            },
            headers=headers,
        )

        resp = client.get(
            (
                f"/api/workspaces/{workspace_id}/dashboards/{dash_id}"
                f"/tiles/{pin_id}/data?filters=region:EMEA&filters=region:APAC"
            ),
            headers=headers,
        )

        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["applied_columns"] == ["region"]
        assert body["not_affected_columns"] == []
        assert body["widget_spec"]["items"] == [
            {"label": "EMEA", "value": 687000},
            {"label": "APAC", "value": 455000},
        ]
    finally:
        run_db(_cleanup(workspace_id, user_id))


_PIVOT_ROLLUP_PIN_SQL = (
    "SELECT sitemap, operator, SUM(clicks) AS clicks, SUM(ftds) AS ftds, "
    "SUM(clicks)::numeric / NULLIF(SUM(ftds), 0) AS c2d, "
    "CASE WHEN GROUPING(sitemap) = 1 THEN 'total' "
    "WHEN GROUPING(operator) = 1 THEN 'subtotal' ELSE 'detail' END AS row_role "
    "FROM orders GROUP BY ROLLUP (sitemap, operator)"
)

_PIVOT_WIDGET_SPEC = (
    '{"widget":"pivot_table","version":1,"eyebrow":"Pivot",'
    '"title":"Operators by sitemap","group_label":"Sitemap",'
    '"group_key":"sitemap","columns":['
    '{"key":"operator","label":"Operator","format":"string"},'
    '{"key":"clicks","label":"Op. Clicks","format":"integer"},'
    '{"key":"ftds","label":"FTDs","format":"integer"},'
    '{"key":"c2d","label":"C2D","format":"ratio"}],'
    '"rows":[{"row_role":"total","group":null,'
    '"cells":{"operator":null,"clicks":613,"ftds":2,"c2d":306.5}}]}'
)


def test_in_filter_on_pivot_tile_recomputes_subtotals_and_grand_total(
    monkeypatch,
) -> None:
    """Filters compose pre-aggregation on pivot pins (core decision #2).

    The IN predicate must inject into the pin SQL's own WHERE — before
    GROUP BY ROLLUP — so the filtered-out operator vanishes from detail rows,
    its subtotal, AND the grand total, all recomputed by SQL.
    """
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    pin_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    async def _extra_seed() -> None:
        async with metadata_session() as session:
            await _seed_pin(
                session,
                workspace_id,
                dataset_id,
                pin_id,
                sql=_PIVOT_ROLLUP_PIN_SQL,
                widget_spec=_PIVOT_WIDGET_SPEC,
                result_rows=(
                    '[{"sitemap":"Best Casinos","operator":"duckyluck",'
                    '"clicks":300,"ftds":1,"c2d":300.0,"row_role":"detail"},'
                    '{"sitemap":"Best Casinos","operator":"wildz",'
                    '"clicks":113,"ftds":1,"c2d":113.0,"row_role":"detail"},'
                    '{"sitemap":"Best Casinos","operator":null,'
                    '"clicks":413,"ftds":2,"c2d":206.5,"row_role":"subtotal"},'
                    '{"sitemap":null,"operator":null,'
                    '"clicks":413,"ftds":2,"c2d":206.5,"row_role":"total"}]'
                ),
            )
            await session.commit()

    run_db(_extra_seed())

    try:
        import backend.api.routes.dashboards as dashboards_route

        recomputed_rows = [
            {
                "sitemap": "Best Casinos",
                "operator": "duckyluck",
                "clicks": 300,
                "ftds": 1,
                "c2d": 300.0,
                "row_role": "detail",
            },
            {
                "sitemap": "Best Casinos",
                "operator": "bovada",
                "clicks": 200,
                "ftds": 1,
                "c2d": 200.0,
                "row_role": "detail",
            },
            {
                "sitemap": "Best Casinos",
                "operator": None,
                "clicks": 500,
                "ftds": 2,
                "c2d": 250.0,
                "row_role": "subtotal",
            },
            {
                "sitemap": None,
                "operator": None,
                "clicks": 500,
                "ftds": 2,
                "c2d": 250.0,
                "row_role": "total",
            },
        ]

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
                # Predicate landed BEFORE aggregation, inside the pin SQL.
                assert (
                    "FROM orders WHERE operator IN ('duckyluck', 'bovada') "
                    "GROUP BY ROLLUP (sitemap, operator)"
                ) in sql
                return type("QueryResult", (), {"rows": recomputed_rows})()

        monkeypatch.setattr(
            dashboards_route,
            "build_customer_pool",
            lambda: StubCustomerPool(),
        )

        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards"

        created = seed_report_response(base, json=_DASH_BODY, headers=headers)
        dash_id = created.json()["id"]

        client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            json={
                "layout": [{"i": str(pin_id), "x": 0, "y": 0, "w": 12, "h": 14}],
                "expected_version": 1,
            },
            headers=headers,
        )

        resp = client.get(
            (
                f"/api/workspaces/{workspace_id}/dashboards/{dash_id}"
                f"/tiles/{pin_id}/data"
                "?filters=operator:duckyluck&filters=operator:bovada"
            ),
            headers=headers,
        )

        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["applied_columns"] == ["operator"]
        rows = body["widget_spec"]["rows"]
        # Filtered-out operator is gone from detail rows...
        detail_operators = [
            row["cells"]["operator"] for row in rows if row["row_role"] == "detail"
        ]
        assert detail_operators == ["duckyluck", "bovada"]
        # ...and subtotal AND grand total were recomputed pre-aggregation.
        subtotal = next(row for row in rows if row["row_role"] == "subtotal")
        assert subtotal["group"] == "Best Casinos"
        assert subtotal["cells"]["clicks"] == 500
        assert subtotal["cells"]["c2d"] == 250.0
        total = next(row for row in rows if row["row_role"] == "total")
        assert total["group"] is None
        assert total["cells"]["clicks"] == 500
        assert total["cells"]["c2d"] == 250.0
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_get_tile_data_returns_not_affected_when_filter_column_is_missing(
    monkeypatch,
) -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    pin_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    async def _extra_seed() -> None:
        async with metadata_session() as session:
            await _seed_pin(
                session,
                workspace_id,
                dataset_id,
                pin_id,
                sql="SELECT region, revenue FROM orders",
                result_rows=(
                    '[{"region":"North America","revenue":1040000},'
                    '{"region":"EMEA","revenue":687000}]'
                ),
            )
            await session.commit()

    run_db(_extra_seed())

    try:
        import backend.api.routes.dashboards as dashboards_route

        class UnexpectedCustomerPool:
            async def execute(self, *args, **kwargs):
                raise AssertionError(
                    "not-affected tiles should not hit the customer DB"
                )

        monkeypatch.setattr(
            dashboards_route,
            "build_customer_pool",
            lambda: UnexpectedCustomerPool(),
        )

        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards"

        created = seed_report_response(base, json=_DASH_BODY, headers=headers)
        dash_id = created.json()["id"]

        client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            json={
                "layout": [{"i": str(pin_id), "x": 0, "y": 0, "w": 6, "h": 4}],
                "expected_version": 1,
            },
            headers=headers,
        )

        resp = client.get(
            (
                f"/api/workspaces/{workspace_id}/dashboards/{dash_id}"
                f"/tiles/{pin_id}/data?filters=country:Brazil"
            ),
            headers=headers,
        )

        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["widget_spec"] == {
            "widget": "ranked_breakdown",
            "version": 1,
            "eyebrow": "Breakdown",
            "title": "Revenue by region",
            "x_label": "Revenue",
            "label_key": "region",
            "value_key": "revenue",
            "items": [{"label": "Seed", "value": 1}],
        }
        assert body["applied_columns"] == []
        assert body["constrained_columns"] == []
        assert body["not_affected_columns"] == ["country"]
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_get_tile_data_applies_filter_to_aggregate_tile_at_source_level(
    monkeypatch,
) -> None:
    """
    Aggregate KPI tiles (SELECT COUNT(*) FROM orders) don't expose the filter column
    in their result set, but the filter should still be applied by injecting a WHERE
    clause into the underlying SQL before aggregation — not marked as not_affected.
    """
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    pin_id = uuid.uuid4()

    # Seed dataset with a semantic layer that has 'region' as a table column.
    async def _seed_with_semantic() -> None:
        async with metadata_session() as session:
            await session.execute(
                text(
                    "INSERT INTO workspaces (id, name, slug, tagging)"
                    " VALUES (:id, 'Dashboards API', 'dashboards-api-agg', 'internal')"
                ),
                {"id": workspace_id},
            )
            await session.execute(
                text(
                    "INSERT INTO users (id, email, display_name, hashed_password)"
                    " VALUES (:id, :email, 'Dash User', 'x')"
                ),
                {"id": user_id, "email": f"{user_id}@example.com"},
            )
            await session.execute(
                text(
                    "INSERT INTO workspace_members (workspace_id, user_id, role)"
                    " VALUES (:ws, :u, 'admin')"
                ),
                {"ws": workspace_id, "u": user_id},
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
            # Semantic layer includes 'region' — a table column not in the KPI result.
            await session.execute(
                text(
                    """
                    INSERT INTO datasets (
                        id, workspace_id, connection_id,
                        schema_name, table_name, kind,
                        semantic_layer, profiling, starter_questions,
                        configurator_state
                    ) VALUES (
                        :id, :ws, :conn,
                        'public', 'orders', 'table',
                        CAST(:sl AS jsonb), '{}'::jsonb, '[]'::jsonb,
                        'ready'
                    )
                    """
                ),
                {
                    "id": dataset_id,
                    "ws": workspace_id,
                    "conn": connection_id,
                    "sl": (
                        '{"version":1,"columns":[{"name":"region"},{"name":"total"}]}'
                    ),
                },
            )
            await _seed_pin(
                session,
                workspace_id,
                dataset_id,
                pin_id,
                sql="SELECT COUNT(*) AS total_orders FROM orders",
                # Use prose so remap_widget is a no-op.
                # The assertion here is about SQL injection, not widget remapping.
                widget_spec='{"widget":"prose","version":1,"markdown":"5 orders"}',
                # 'region' is NOT in the result columns — this is the aggregate case.
                result_rows='[{"total_orders":5}]',
            )
            await session.commit()

    run_db(_seed_with_semantic())

    executed_sqls: list[str] = []

    class CapturingStubbedPool:
        async def execute(self, _ws, _conn, sql, **_kw):
            executed_sqls.append(sql)

            class Result:
                rows = [{"total_orders": 3}]

            return Result()

    try:
        import backend.api.routes.dashboards as dashboards_route

        monkeypatch.setattr(
            dashboards_route,
            "build_customer_pool",
            lambda: CapturingStubbedPool(),
        )

        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards"

        created = seed_report_response(base, json=_DASH_BODY, headers=headers)
        dash_id = created.json()["id"]

        client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            json={
                "layout": [{"i": str(pin_id), "x": 0, "y": 0, "w": 6, "h": 4}],
                "expected_version": 1,
            },
            headers=headers,
        )

        resp = client.get(
            (
                f"/api/workspaces/{workspace_id}/dashboards/{dash_id}"
                f"/tiles/{pin_id}/data?filters=region:apac"
            ),
            headers=headers,
        )

        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["applied_columns"] == ["region"]
        assert body["not_affected_columns"] == []
        assert len(executed_sqls) == 1
        assert "WHERE region = 'apac'" in executed_sqls[0], (
            f"Expected injected WHERE clause in SQL: {executed_sqls[0]}"
        )
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_get_tile_data_allows_single_point_time_trend_after_filter(
    monkeypatch,
) -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    expected_dataset_id = dataset_id
    pin_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    async def _extra_seed() -> None:
        async with metadata_session() as session:
            await session.execute(
                text(
                    """
                    UPDATE datasets
                    SET semantic_layer = CAST(:semantic_layer AS jsonb)
                    WHERE id = :dataset_id
                    """
                ),
                {
                    "dataset_id": dataset_id,
                    "semantic_layer": (
                        '{"version":1,"table":{"canonical_timestamp":"ordered_at"},'
                        '"columns":[{"name":"ordered_at","type":"timestamp"},'
                        '{"name":"region","type":"text"}]}'
                    ),
                },
            )
            await _seed_pin(
                session,
                workspace_id,
                dataset_id,
                pin_id,
                sql=(
                    "SELECT date_trunc('week', ordered_at) AS week_start, "
                    "count(id) AS order_count FROM orders "
                    "WHERE ordered_at >= NOW() - INTERVAL '8 weeks' "
                    "GROUP BY 1 ORDER BY 1"
                ),
                widget_spec=(
                    '{"widget":"time_trend","version":1,"eyebrow":"Trend",'
                    '"title":"Orders by week","x_label":"Week","y_label":"Orders",'
                    '"x_key":"week_start",'
                    '"series":{"name":"Orders","value_key":"order_count","points":['
                    '{"x":"Seed 1","y":1},{"x":"Seed 2","y":2}]}}'
                ),
                result_rows=(
                    '[{"week_start":"2026-03-30","order_count":2},'
                    '{"week_start":"2026-04-06","order_count":2}]'
                ),
            )
            await session.commit()

    run_db(_extra_seed())

    try:
        import backend.api.routes.dashboards as dashboards_route

        calls: list[str] = []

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
                assert purpose == "dashboard_tile_data"
                assert dataset_id == expected_dataset_id
                assert conversation_id is None
                calls.append(sql)
                return type(
                    "QueryResult",
                    (),
                    {
                        "rows": [
                            {"week_start": "2026-04-13", "order_count": 1},
                        ]
                    },
                )()

        monkeypatch.setattr(
            dashboards_route,
            "build_customer_pool",
            lambda: StubCustomerPool(),
        )

        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards"

        created = seed_report_response(base, json=_DASH_BODY, headers=headers)
        dash_id = created.json()["id"]

        client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            json={
                "layout": [{"i": str(pin_id), "x": 0, "y": 0, "w": 6, "h": 4}],
                "expected_version": 1,
            },
            headers=headers,
        )

        resp = client.get(
            (
                f"/api/workspaces/{workspace_id}/dashboards/{dash_id}"
                f"/tiles/{pin_id}/data?filters=region:apac"
            ),
            headers=headers,
        )

        assert resp.status_code == 200, resp.text
        assert calls == [
            (
                "SELECT date_trunc('week', ordered_at) AS week_start, count(id) AS "
                "order_count FROM orders WHERE ordered_at >= (now() - CAST('8 weeks' "
                "AS interval)) AND region = 'apac' GROUP BY 1 ORDER BY 1"
            ),
        ]
        body = resp.json()
        assert body["widget_spec"] == {
            "widget": "time_trend",
            "version": 1,
            "eyebrow": "Trend",
            "title": "Orders by week",
            "x_label": "Week",
            "y_label": "Orders",
            "x_key": "week_start",
            "series": {
                "name": "Orders",
                "value_key": "order_count",
                "points": [
                    {"x": "2026-04-13", "y": 1},
                ],
            },
        }
        assert body["applied_columns"] == ["region"]
        assert body["not_affected_columns"] == []
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_get_tile_data_marks_date_range_not_affected_for_dateless_tiles(
    monkeypatch,
) -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    pin_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    async def _extra_seed() -> None:
        async with metadata_session() as session:
            await _seed_pin(
                session,
                workspace_id,
                dataset_id,
                pin_id,
                sql="SELECT revenue FROM orders",
                widget_spec=(
                    '{"widget":"prose","version":1,"markdown":"Revenue total."}'
                ),
                result_rows='[{"revenue":1040000}]',
            )
            await session.commit()

    run_db(_extra_seed())

    try:
        import backend.api.routes.dashboards as dashboards_route

        class UnexpectedCustomerPool:
            async def execute(self, *args, **kwargs):
                raise AssertionError(
                    "date-range-not-affected tiles should not hit the customer DB"
                )

        monkeypatch.setattr(
            dashboards_route,
            "build_customer_pool",
            lambda: UnexpectedCustomerPool(),
        )

        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards"

        created = seed_report_response(base, json=_DASH_BODY, headers=headers)
        dash_id = created.json()["id"]

        client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            json={
                "layout": [{"i": str(pin_id), "x": 0, "y": 0, "w": 6, "h": 4}],
                "expected_version": 1,
            },
            headers=headers,
        )

        resp = client.get(
            (
                f"/api/workspaces/{workspace_id}/dashboards/{dash_id}"
                f"/tiles/{pin_id}/data?date_range=2026-05-01:2026-05-31"
            ),
            headers=headers,
        )

        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["widget_spec"] == {
            "widget": "prose",
            "version": 1,
            "markdown": "Revenue total.",
        }
        assert body["applied_columns"] == []
        assert body["not_affected_columns"] == []
        assert body["date_range_status"] == "not_affected"
        assert body["period_applies"] is False
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_get_tile_data_returns_empty_state_for_empty_filtered_results(
    monkeypatch,
) -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    expected_dataset_id = dataset_id
    pin_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    async def _extra_seed() -> None:
        async with metadata_session() as session:
            await _seed_pin(
                session,
                workspace_id,
                dataset_id,
                pin_id,
                sql=(
                    "SELECT region, SUM(revenue) AS revenue FROM orders GROUP BY region"
                ),
                widget_spec=(
                    '{"widget":"ranked_breakdown","version":1,'
                    '"eyebrow":"Breakdown","title":"Revenue by region",'
                    '"x_label":"Revenue","label_key":"region","value_key":"revenue",'
                    '"items":[{"label":"Seed","value":1}]}'
                ),
                result_rows='[{"region":"north-america","revenue":100}]',
            )
            await session.execute(
                text(
                    """
                    UPDATE datasets
                    SET semantic_layer = CAST(:semantic_layer AS jsonb)
                    WHERE id = :dataset_id
                    """
                ),
                {
                    "dataset_id": dataset_id,
                    "semantic_layer": (
                        '{"table":{"name":"orders","canonical_timestamp":"ordered_at"}}'
                    ),
                },
            )
            await session.commit()

    run_db(_extra_seed())

    try:
        import backend.api.routes.dashboards as dashboards_route

        calls: list[str] = []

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
                assert purpose == "dashboard_tile_data"
                assert dataset_id == expected_dataset_id
                assert conversation_id is None
                calls.append(sql)
                return type("QueryResult", (), {"rows": []})()

        monkeypatch.setattr(
            dashboards_route,
            "build_customer_pool",
            lambda: StubCustomerPool(),
        )

        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards"

        created = seed_report_response(base, json=_DASH_BODY, headers=headers)
        dash_id = created.json()["id"]

        client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
            json={
                "layout": [{"i": str(pin_id), "x": 0, "y": 0, "w": 6, "h": 4}],
                "expected_version": 1,
            },
            headers=headers,
        )

        resp = client.get(
            (
                f"/api/workspaces/{workspace_id}/dashboards/{dash_id}"
                f"/tiles/{pin_id}/data?filters=region:north-america"
            ),
            headers=headers,
        )

        assert resp.status_code == 200, resp.text
        assert calls == [
            (
                "SELECT region, sum(revenue) AS revenue FROM orders "
                "WHERE region = 'north-america' GROUP BY region"
            ),
        ]
        body = resp.json()
        assert body["applied_columns"] == ["region"]
        assert body["not_affected_columns"] == []
        assert body["empty_reason"] == "No data for selected filters."
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_cross_workspace_returns_404() -> None:
    workspace_id = uuid.uuid4()
    other_workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    other_user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    other_connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    other_dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))
    run_db(
        _seed(other_workspace_id, other_user_id, other_connection_id, other_dataset_id)
    )

    try:
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)

        created = seed_report_response(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards",
            json=_DASH_BODY,
            headers=headers,
        )
        dash_id = created.json()["id"]

        # Access from other workspace
        other_headers = _auth(other_user_id, other_workspace_id)
        cross = client.get(
            f"/api/workspaces/{other_workspace_id}/dashboards/{dash_id}",
            headers=other_headers,
        )
        assert cross.status_code == 404

        cross_list = client.get(
            f"/api/workspaces/{other_workspace_id}/datasets/{dataset_id}/dashboards",
            headers=other_headers,
        )
        assert cross_list.status_code == 404
    finally:
        run_db(_cleanup(workspace_id, user_id))
        run_db(_cleanup(other_workspace_id, other_user_id))


# ─── Phase 15 slice 3: relative date presets anchored to latest_data_date ────


async def _seed_date_capable_pin(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    pin_id: uuid.UUID,
    *,
    latest_data_date: datetime | None,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                UPDATE datasets
                SET semantic_layer = CAST(:semantic_layer AS jsonb),
                    latest_data_date = :latest_data_date
                WHERE id = :dataset_id
                """
            ),
            {
                "dataset_id": dataset_id,
                "semantic_layer": (
                    '{"version":1,"table":{"canonical_timestamp":"ordered_at"},'
                    '"columns":[{"name":"ordered_at","type":"timestamp"}]}'
                ),
                "latest_data_date": latest_data_date,
            },
        )
        await _seed_pin(
            session,
            workspace_id,
            dataset_id,
            pin_id,
            sql="SELECT ordered_at, revenue FROM orders",
            widget_spec=(
                '{"widget":"time_trend","version":1,"eyebrow":"Trend",'
                '"title":"Revenue by day","x_label":"Day","y_label":"Revenue",'
                '"x_key":"ordered_at",'
                '"series":{"name":"Revenue","value_key":"revenue","points":['
                '{"x":"Seed 1","y":1},{"x":"Seed 2","y":2}]}}'
            ),
            result_rows=(
                '[{"ordered_at":"2026-05-01","revenue":10},'
                '{"ordered_at":"2026-05-02","revenue":12}]'
            ),
        )
        await session.commit()


def _create_dashboard_with_tile(
    client: TestClient,
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    pin_id: uuid.UUID,
    headers: dict[str, str],
) -> str:
    base = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards"
    created = seed_report_response(base, json=_DASH_BODY, headers=headers)
    dash_id: str = created.json()["id"]
    client.put(
        f"/api/workspaces/{workspace_id}/dashboards/{dash_id}",
        json={
            "layout": [{"i": str(pin_id), "x": 0, "y": 0, "w": 6, "h": 4}],
            "expected_version": 1,
        },
        headers=headers,
    )
    return dash_id


def test_get_tile_data_rejects_both_date_preset_and_date_range() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    pin_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))
    run_db(
        _seed_date_capable_pin(
            workspace_id,
            dataset_id,
            pin_id,
            latest_data_date=datetime(2026, 5, 15, 9, 30, tzinfo=UTC),
        )
    )

    try:
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        dash_id = _create_dashboard_with_tile(
            client, workspace_id, dataset_id, pin_id, headers
        )

        resp = client.get(
            (
                f"/api/workspaces/{workspace_id}/dashboards/{dash_id}"
                f"/tiles/{pin_id}/data"
                "?date_preset=month_to_date"
                "&date_range=2026-05-01:2026-05-31"
            ),
            headers=headers,
        )

        assert resp.status_code == 400, resp.text
        assert "mutually exclusive" in resp.json()["detail"]
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_get_tile_data_rejects_unknown_date_preset() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    pin_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))
    run_db(
        _seed_date_capable_pin(
            workspace_id,
            dataset_id,
            pin_id,
            latest_data_date=None,
        )
    )

    try:
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        dash_id = _create_dashboard_with_tile(
            client, workspace_id, dataset_id, pin_id, headers
        )

        resp = client.get(
            (
                f"/api/workspaces/{workspace_id}/dashboards/{dash_id}"
                f"/tiles/{pin_id}/data?date_preset=last_14_days"
            ),
            headers=headers,
        )

        assert resp.status_code == 400, resp.text
        assert "Invalid date_preset" in resp.json()["detail"]
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_get_tile_data_preset_marks_dateless_tiles_not_affected(
    monkeypatch,
) -> None:
    """A pin with no period slots is not moved by a preset, by design: it
    answers as written, says the Period does not apply, and never hits the
    customer DB."""
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    pin_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    async def _extra_seed() -> None:
        async with metadata_session() as session:
            await _seed_pin(
                session,
                workspace_id,
                dataset_id,
                pin_id,
                sql="SELECT revenue FROM orders",
                widget_spec=(
                    '{"widget":"prose","version":1,"markdown":"Revenue total."}'
                ),
                result_rows='[{"revenue":1040000}]',
            )
            await session.commit()

    run_db(_extra_seed())

    try:
        import backend.api.routes.dashboards as dashboards_route

        class UnexpectedCustomerPool:
            async def execute(self, *args, **kwargs):
                raise AssertionError(
                    "preset on a dateless tile should not hit the customer DB"
                )

        monkeypatch.setattr(
            dashboards_route,
            "build_customer_pool",
            lambda: UnexpectedCustomerPool(),
        )

        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        dash_id = _create_dashboard_with_tile(
            client, workspace_id, dataset_id, pin_id, headers
        )

        resp = client.get(
            (
                f"/api/workspaces/{workspace_id}/dashboards/{dash_id}"
                f"/tiles/{pin_id}/data?date_preset=month_to_date"
            ),
            headers=headers,
        )

        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["widget_spec"] == {
            "widget": "prose",
            "version": 1,
            "markdown": "Revenue total.",
        }
        assert body["applied_columns"] == []
        assert body["not_affected_columns"] == []
        assert body["date_range_status"] == "not_affected"
        assert body["period_applies"] is False
    finally:
        run_db(_cleanup(workspace_id, user_id))


# ─── Phase 15 slice 4: live filter-values + declared cascading controls ─────


def test_put_dashboard_controls_persists_declared_control_bar() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)

        created = seed_report_response(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards",
            json=_DASH_BODY,
            headers=headers,
        )
        dash_id = created.json()["id"]

        resp = client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}/controls",
            json={
                "version": 1,
                "filters": [
                    {"column": "site_tag", "kind": "multi_select"},
                    {
                        "column": "site_name",
                        "kind": "required_single",
                        "depends_on": "site_tag",
                    },
                ],
            },
            headers=headers,
        )

        assert resp.status_code == 200, resp.text
        assert resp.json()["version"] == 2
        assert resp.json()["controls"] == {
            "version": 1,
            "filters": [
                {
                    "column": "site_tag",
                    "kind": "multi_select",
                    "depends_on": None,
                },
                {
                    "column": "site_name",
                    "kind": "required_single",
                    "depends_on": "site_tag",
                },
            ],
        }
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_put_dashboard_controls_drops_parameters_by_and_compare() -> None:
    """A controls blob is the Period and the filters; the rest is dropped (ADR 0024)."""
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        created = seed_report_response(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards",
            json=_DASH_BODY,
            headers=headers,
        )
        dash_id = created.json()["id"]

        resp = client.put(
            f"/api/workspaces/{workspace_id}/dashboards/{dash_id}/controls",
            json={
                "version": 1,
                "period": {"kind": "preset", "preset": "last_30_days"},
                "date_preset": "month_to_date",
                "filters": [{"column": "site_tag"}],
                "parameters": [{"param_name": "metric"}],
                "compare": {"mode": "previous_period"},
            },
            headers=headers,
        )

        assert resp.status_code == 200, resp.text
        assert resp.json()["controls"] == {
            "version": 1,
            "period": {"kind": "preset", "preset": "last_30_days"},
            "filters": [
                {"column": "site_tag", "kind": "multi_select", "depends_on": None}
            ],
        }
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_get_dashboard_filter_values_returns_live_distinct_values(
    monkeypatch,
) -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    expected_dataset_id = dataset_id

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    async def _seed_semantic_columns() -> None:
        async with metadata_session() as session:
            await session.execute(
                text(
                    """
                    UPDATE datasets
                    SET semantic_layer = CAST(:semantic_layer AS jsonb)
                    WHERE id = :dataset_id
                    """
                ),
                {
                    "dataset_id": dataset_id,
                    "semantic_layer": (
                        '{"version":1,"columns":['
                        '{"name":"site_tag","type":"text"},'
                        '{"name":"site_name","type":"text"}]}'
                    ),
                },
            )
            await session.commit()

    run_db(_seed_semantic_columns())

    try:
        import backend.api.routes.dashboards as dashboards_route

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
                assert purpose == "dashboard_filter_values"
                assert dataset_id == expected_dataset_id
                assert conversation_id is None
                assert "SELECT DISTINCT site_name FROM public.orders" in sql
                assert "site_name IS NOT NULL" in sql
                assert "site_tag IN ('OUSC', 'BTCGG')" in sql
                return type(
                    "QueryResult",
                    (),
                    {"rows": [{"site_name": "Alpha"}, {"site_name": "Bravo"}]},
                )()

        monkeypatch.setattr(
            dashboards_route,
            "build_customer_pool",
            lambda: StubCustomerPool(),
        )

        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        created = seed_report_response(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards",
            json=_DASH_BODY,
            headers=headers,
        )
        dash_id = created.json()["id"]

        resp = client.get(
            (
                f"/api/workspaces/{workspace_id}/dashboards/{dash_id}/filter-values"
                "?column=site_name"
                "&filters=site_tag:OUSC"
                "&filters=site_tag:BTCGG"
            ),
            headers=headers,
        )

        assert resp.status_code == 200, resp.text
        assert resp.json() == {
            "column": "site_name",
            "values": ["Alpha", "Bravo"],
            "truncated": False,
        }
    finally:
        run_db(_cleanup(workspace_id, user_id))
