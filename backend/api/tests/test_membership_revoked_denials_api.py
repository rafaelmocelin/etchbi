"""UX-016 widening — the membership-vs-capability split reaches every router.

`ux-016-revoked-session-recovery.md` shipped `resolve_session_context` +
`require_active_session`, wired only into `backend/api/routes/workspace.py`
(11 endpoints). Every other router — `datasets`, `dashboards`, `chat`,
`connections`, `pins`, `conversations` among them — authorized exclusively
through `require_capability` / `require_dataset_access`, whose shared
`resolver.py::resolve()` collapsed two different denials into one bool:
"no active `workspace_members` row at all" (the session itself is dead) and
"an active member whose role lacks the capability" (an ordinary 403). A
revoked member who kept browsing got scattered plain 403s from these routers
and never the typed, cookie-clearing 401 the frontend needs to run session
recovery — the exact symptom this finding names.

The fix: `resolver.py::resolve_role` (and `dataset_access.py`'s analogous
`resolve_dataset_access_resolution`) expose the caller's role — or `None`
for no active membership — so `require_capability` and `require_dataset_access`
can raise `SessionInvalidError(MEMBERSHIP_REVOKED)` (401, cleared cookie) for
the dead-session case while still raising plain `PermissionDenied` (403) for
the ordinary "active member, wrong role" case. `backend/api/routes/dashboards.py
::_require_dashboard_read_user_id` — a hand-rolled equivalent of
`require_capability(DASHBOARD_VIEW)` used by the dashboard read/tile-data/
filter-values paths because they also accept a share token — got
the identical split, since it is exactly the "revoked member keeps browsing a
dashboard" surface.

This file proves the fix reaches a representative route on each of those
routers, that the over-blocking guard (an ACTIVE member who simply lacks a
capability) still gets the ordinary 403, that no mutation occurs for a
revoked caller, that the privacy-safe denial telemetry still fires with no
identifiers, and that a share-link request from a revoked member is just a
non-member's: the same non-enumerating 404 as a bad token, never the typed 401.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable
from unittest.mock import Mock

import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.api.app import create_app
from backend.api.tests.dashboard_api_fixtures import seed_report_response
from backend.api.tests.test_public_dashboard_sharing_api import (
    _seed_dashboard_with_tile,
)
from backend.models.schema import workspace_members_table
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


def _auth(user_id: uuid.UUID, workspace_id: uuid.UUID) -> dict[str, str]:
    return {"x-user-id": str(user_id), "x-workspace-id": str(workspace_id)}


async def _seed(
    workspace_id: uuid.UUID,
    admin_id: uuid.UUID,
    connection_id: uuid.UUID,
    dataset_id: uuid.UUID,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Revocation API', 'revocation-api', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Admin User', 'x')"
            ),
            {"id": admin_id, "email": f"{admin_id}@example.com"},
        )
        await session.execute(
            text(
                "INSERT INTO workspace_members (workspace_id, user_id, role)"
                " VALUES (:ws, :u, 'admin')"
            ),
            {"ws": workspace_id, "u": admin_id},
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


async def _seed_workspace_user(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    role: str,
    display_name: str = "Revocable User",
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
                " VALUES (:ws, :u, :role)"
            ),
            {"ws": workspace_id, "u": user_id, "role": role},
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
                    dataset_id, user_id, workspace_id, can_view, can_chat
                ) VALUES (:dataset_id, :user_id, :workspace_id, :can_view, :can_chat)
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


async def _revoke_membership(workspace_id: uuid.UUID, user_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            sa.delete(workspace_members_table).where(
                workspace_members_table.c.workspace_id == workspace_id,
                workspace_members_table.c.user_id == user_id,
            )
        )
        await session.commit()


async def _cleanup(workspace_id: uuid.UUID, user_ids: list[uuid.UUID]) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM dashboard_audit WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM conversations WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM pins WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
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
        for user_id in user_ids:
            await session.execute(
                text("DELETE FROM users WHERE id = :id"),
                {"id": user_id},
            )
        await session.commit()


# ---------------------------------------------------------------------------
# A revoked member gets the typed 401 on a representative route per router.
# ---------------------------------------------------------------------------


def test_revoked_member_gets_typed_401_on_datasets_router() -> None:
    """`GET .../datasets` is guarded only by `require_capability(VIEW_DATASET)`."""
    workspace_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    member_id = uuid.uuid4()
    run_db(_seed(workspace_id, admin_id, connection_id, dataset_id))
    run_db(_seed_workspace_user(workspace_id, member_id, role="member"))

    try:
        client = TestClient(create_app())
        path = f"/api/workspaces/{workspace_id}/datasets"

        before = client.get(path, headers=_auth(member_id, workspace_id))
        assert before.status_code == 200

        run_db(_revoke_membership(workspace_id, member_id))

        after = client.get(path, headers=_auth(member_id, workspace_id))
        assert after.status_code == 401
        assert after.json()["code"] == "membership_revoked"
    finally:
        run_db(_cleanup(workspace_id, [admin_id, member_id]))


def test_revoked_member_gets_typed_401_on_connections_router() -> None:
    """`GET .../connections` is guarded only by
    `require_capability(VIEW_CONNECTIONS)`.
    """
    workspace_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    member_id = uuid.uuid4()
    run_db(_seed(workspace_id, admin_id, connection_id, dataset_id))
    run_db(_seed_workspace_user(workspace_id, member_id, role="member"))

    try:
        client = TestClient(create_app())
        path = f"/api/workspaces/{workspace_id}/connections"

        before = client.get(path, headers=_auth(member_id, workspace_id))
        assert before.status_code == 200

        run_db(_revoke_membership(workspace_id, member_id))

        after = client.get(path, headers=_auth(member_id, workspace_id))
        assert after.status_code == 401
        assert after.json()["code"] == "membership_revoked"
    finally:
        run_db(_cleanup(workspace_id, [admin_id, member_id]))


def test_revoked_member_gets_typed_401_on_pins_router() -> None:
    """`GET .../pins` is guarded by `require_capability(PIN_CREATE)` AND
    `require_dataset_access(VIEW)`; `require_capability` runs first and must
    catch the dead session before `require_dataset_access` ever runs.
    """
    workspace_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    member_id = uuid.uuid4()
    run_db(_seed(workspace_id, admin_id, connection_id, dataset_id))
    run_db(_seed_workspace_user(workspace_id, member_id, role="member"))
    run_db(
        _set_dataset_grant(
            workspace_id, dataset_id, member_id, can_view=True, can_chat=False
        )
    )

    try:
        client = TestClient(create_app())
        path = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/pins"

        before = client.get(path, headers=_auth(member_id, workspace_id))
        assert before.status_code == 200

        run_db(_revoke_membership(workspace_id, member_id))

        after = client.get(path, headers=_auth(member_id, workspace_id))
        assert after.status_code == 401
        assert after.json()["code"] == "membership_revoked"
    finally:
        run_db(_cleanup(workspace_id, [admin_id, member_id]))


def test_revoked_member_gets_typed_401_on_chat_router_and_performs_no_mutation() -> (
    None
):
    """`POST .../conversations` is a mutation, guarded by
    `require_capability(CHAT_DATASET)` + `require_dataset_access(CHAT)`. A
    revoked caller must be denied before `create_dataset_conversation` ever
    runs, so no `conversations` row is created.
    """
    workspace_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    member_id = uuid.uuid4()
    run_db(_seed(workspace_id, admin_id, connection_id, dataset_id))
    run_db(_seed_workspace_user(workspace_id, member_id, role="member"))
    run_db(
        _set_dataset_grant(
            workspace_id, dataset_id, member_id, can_view=True, can_chat=True
        )
    )
    run_db(_revoke_membership(workspace_id, member_id))

    try:
        client = TestClient(create_app())
        path = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/conversations"

        response = client.post(path, headers=_auth(member_id, workspace_id))
        assert response.status_code == 401
        assert response.json()["code"] == "membership_revoked"

        async def _count_conversations() -> int:
            async with metadata_session() as session:
                row = await session.execute(
                    text("SELECT count(*) FROM conversations WHERE workspace_id = :ws"),
                    {"ws": workspace_id},
                )
                return row.scalar_one()

        assert run_db(_count_conversations()) == 0
    finally:
        run_db(_cleanup(workspace_id, [admin_id, member_id]))


def test_revoked_member_gets_typed_401_on_dashboards_router_list_route() -> None:
    """`GET .../datasets/{id}/dashboards` is guarded by
    `require_capability(DASHBOARD_VIEW)` + `require_dataset_access(VIEW)`.
    """
    workspace_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    member_id = uuid.uuid4()
    run_db(_seed(workspace_id, admin_id, connection_id, dataset_id))
    run_db(_seed_workspace_user(workspace_id, member_id, role="member"))
    run_db(
        _set_dataset_grant(
            workspace_id, dataset_id, member_id, can_view=True, can_chat=False
        )
    )

    try:
        client = TestClient(create_app())
        path = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards"

        before = client.get(path, headers=_auth(member_id, workspace_id))
        assert before.status_code == 200

        run_db(_revoke_membership(workspace_id, member_id))

        after = client.get(path, headers=_auth(member_id, workspace_id))
        assert after.status_code == 401
        assert after.json()["code"] == "membership_revoked"
    finally:
        run_db(_cleanup(workspace_id, [admin_id, member_id]))


def test_revoked_member_gets_typed_401_on_dashboard_get_route() -> None:
    """`GET .../dashboards/{dashboard_id}` carries NO `dependencies=[...]`
    list at all — it authorizes through the hand-rolled
    `_require_dashboard_read_user_id`, because the same route also accepts an
    anonymous `share_token`. This is the exact "revoked member keeps browsing
    a dashboard" surface UX-016 names, and it needed its own fix mirroring
    `require_capability`'s split.
    """
    workspace_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    member_id = uuid.uuid4()
    run_db(_seed(workspace_id, admin_id, connection_id, dataset_id))
    run_db(_seed_workspace_user(workspace_id, member_id, role="member"))
    run_db(
        _set_dataset_grant(
            workspace_id, dataset_id, member_id, can_view=True, can_chat=False
        )
    )

    try:
        client = TestClient(create_app())
        created = seed_report_response(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards",
            json={"title": "Revocation Dashboard"},
            headers=_auth(admin_id, workspace_id),
        )
        assert created.status_code == 201, created.text
        dashboard_id = created.json()["id"]

        before = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{dashboard_id}",
            headers=_auth(member_id, workspace_id),
        )
        assert before.status_code == 200

        run_db(_revoke_membership(workspace_id, member_id))

        after = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{dashboard_id}",
            headers=_auth(member_id, workspace_id),
        )
        assert after.status_code == 401
        assert after.json()["code"] == "membership_revoked"
    finally:
        run_db(_cleanup(workspace_id, [admin_id, member_id]))


# ---------------------------------------------------------------------------
# The over-blocking guard: an ACTIVE member lacking a capability, or lacking
# a dataset grant, still gets the ordinary, unweakened 403 — never the 401.
# ---------------------------------------------------------------------------


def test_active_viewer_without_capability_still_gets_plain_403() -> None:
    """A Viewer (a real `workspace_members` row) POSTing a Connection lacks
    `MANAGE_CONNECTIONS`. This must stay a plain 403 — the ordinary,
    legitimate denial UX-016 is careful not to weaken into a 401.
    """
    workspace_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    viewer_id = uuid.uuid4()
    run_db(_seed(workspace_id, admin_id, connection_id, dataset_id))
    run_db(_seed_workspace_user(workspace_id, viewer_id, role="viewer"))

    try:
        client = TestClient(create_app())
        response = client.post(
            f"/api/workspaces/{workspace_id}/connections",
            headers=_auth(viewer_id, workspace_id),
            json={
                "name": "New Connection",
                "host": "db.internal",
                "port": 5432,
                "database_name": "analytics",
                "username": "reader",
                "password": "secret",
            },
        )
        assert response.status_code == 403
        assert response.json() == {
            "code": "PermissionDenied",
            "detail": "Missing capability: manage_connections",
        }
    finally:
        run_db(_cleanup(workspace_id, [admin_id, viewer_id]))


def test_active_member_without_dataset_grant_still_gets_plain_403() -> None:
    """A Member (a real `workspace_members` row, holding `PIN_CREATE`) with
    NO `dataset_members` grant on this Dataset is denied by
    `require_dataset_access`, not `require_capability`. Still a plain 403.
    """
    workspace_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    member_id = uuid.uuid4()
    run_db(_seed(workspace_id, admin_id, connection_id, dataset_id))
    run_db(_seed_workspace_user(workspace_id, member_id, role="member"))

    try:
        client = TestClient(create_app())
        response = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/pins",
            headers=_auth(member_id, workspace_id),
        )
        assert response.status_code == 403
        assert response.json() == {
            "code": "PermissionDenied",
            "detail": "Missing dataset access: view",
        }
    finally:
        run_db(_cleanup(workspace_id, [admin_id, member_id]))


# ---------------------------------------------------------------------------
# The privacy-safe denial event still fires for the membership-revoked
# branch, with no entity identifier reaching it.
# ---------------------------------------------------------------------------


def test_membership_revoked_denial_reaches_privacy_safe_route_telemetry(
    monkeypatch,
) -> None:
    workspace_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    member_id = uuid.uuid4()
    run_db(_seed(workspace_id, admin_id, connection_id, dataset_id))
    run_db(_seed_workspace_user(workspace_id, member_id, role="member"))
    run_db(_revoke_membership(workspace_id, member_id))

    try:
        denial_log = Mock()
        monkeypatch.setattr(
            "backend.permissions.denial_telemetry.logger.info",
            denial_log,
        )

        response = TestClient(create_app()).get(
            f"/api/workspaces/{workspace_id}/datasets",
            headers=_auth(member_id, workspace_id),
        )

        assert response.status_code == 401
        assert response.json()["code"] == "membership_revoked"
        denial_log.assert_called_once_with(
            "conversation_authorization_denied",
            extra={
                "authorization_action": "require_capability:view_dataset",
                "required_dataset_access": None,
                "required_workspace_capability": "view_dataset",
                "route_category": "route",
            },
        )
        # Non-disclosure: the categories above are safe to log precisely
        # because no entity identifier — including the workspace or user
        # whose session just died — ever reaches this event.
        serialized_log = str(denial_log.call_args)
        assert str(workspace_id) not in serialized_log
        assert str(member_id) not in serialized_log
    finally:
        run_db(_cleanup(workspace_id, [admin_id, member_id]))


# ---------------------------------------------------------------------------
# A share-link request is a membership check, not a capability one: a revoked
# user riding a valid link is a non-member, so they get the same non-enumerating
# 404 as a bad token (never the typed membership_revoked 401, which would tell
# an outsider the link was real). A live member opens it; an anonymous visitor
# is asked to sign in.
# ---------------------------------------------------------------------------


def test_share_link_request_from_a_revoked_member_is_a_plain_404(monkeypatch) -> None:
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()
    workspace_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    revoked_id = uuid.uuid4()
    client = TestClient(create_app())
    dashboard_id = _seed_dashboard_with_tile(
        workspace_id=workspace_id,
        admin_id=admin_id,
        connection_id=connection_id,
        dataset_id=dataset_id,
        pin_id=uuid.uuid4(),
        client=client,
        title="Shared Dashboard",
    )
    try:
        run_db(_seed_workspace_user(workspace_id, revoked_id, role="member"))
        run_db(_revoke_membership(workspace_id, revoked_id))
        share = client.post(
            f"/api/workspaces/{workspace_id}/dashboards/{dashboard_id}/shares/links",
            headers=_auth(admin_id, workspace_id),
        )
        assert share.status_code == 201, share.text
        share_token = share.json()["share_url"].split("share_token=", 1)[1]
        url = (
            f"/api/workspaces/{workspace_id}/dashboards/{dashboard_id}"
            f"?share_token={share_token}"
        )

        # Anonymous: sign in first.
        assert client.get(url).status_code == 401

        # A live member opens it.
        opened = client.get(url, headers=_auth(admin_id, workspace_id))
        assert opened.status_code == 200, opened.text

        # The revoked user is a non-member now: a plain 404, not membership_revoked.
        revoked = client.get(url, headers=_auth(revoked_id, workspace_id))
        assert revoked.status_code == 404
        assert revoked.json() == {"detail": "Dashboard not found"}
    finally:
        get_settings.cache_clear()
        run_db(_cleanup(workspace_id, [admin_id, revoked_id]))
