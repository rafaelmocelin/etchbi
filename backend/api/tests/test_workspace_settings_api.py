from __future__ import annotations

import asyncio
import csv
import io
import json
import uuid
from collections.abc import Awaitable
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from pytest import MonkeyPatch
from sqlalchemy import text

from backend.api.app import create_app
from backend.auth.passwords import hash_password
from backend.auth.session_cookie import SessionData, encode_session_cookie
from backend.models.schema import (
    AuditLogEntry,
    WorkspaceRole,
    workspace_members_table,
    workspaces_table,
)
from backend.permissions import decorators
from backend.shared.config import get_settings
from backend.shared.db import get_engine, metadata_session
from backend.shared.errors import PermissionDenied
from backend.storage.audit_log import list_for_workspace as list_audit_log_for_workspace
from backend.storage.workspaces import change_membership


def run_db[T](awaitable: Awaitable[T]) -> T:
    async def runner() -> T:
        get_engine.cache_clear()
        try:
            return await awaitable
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    return asyncio.run(runner())


async def _seed(
    workspace_id: uuid.UUID,
    admin_user_id: uuid.UUID,
    member_user_id: uuid.UUID,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Acme Corp', 'acme-corp', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, :display_name, 'x')"
            ),
            {
                "id": admin_user_id,
                "email": "admin@acme.com",
                "display_name": "Admin User",
            },
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, :display_name, 'x')"
            ),
            {
                "id": member_user_id,
                "email": "member@acme.com",
                "display_name": "Member User",
            },
        )
        await session.execute(
            text(
                "INSERT INTO workspace_members (workspace_id, user_id, role)"
                " VALUES (:workspace_id, :user_id, :role)"
            ),
            {
                "workspace_id": workspace_id,
                "user_id": admin_user_id,
                "role": "admin",
            },
        )
        await session.execute(
            text(
                "INSERT INTO workspace_members (workspace_id, user_id, role)"
                " VALUES (:workspace_id, :user_id, :role)"
            ),
            {
                "workspace_id": workspace_id,
                "user_id": member_user_id,
                "role": "member",
            },
        )
        await session.commit()


async def _insert_workspace(
    workspace_id: uuid.UUID,
    *,
    name: str = "Audit Workspace",
    slug: str = "audit-workspace",
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, :name, :slug, 'internal')"
            ),
            {"id": workspace_id, "name": name, "slug": slug},
        )
        await session.commit()


async def _seed_admin_pair(
    workspace_id: uuid.UUID,
    primary_admin_user_id: uuid.UUID,
    secondary_admin_user_id: uuid.UUID,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Acme Corp', 'acme-corp', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, :display_name, 'x')"
            ),
            {
                "id": primary_admin_user_id,
                "email": "admin@acme.com",
                "display_name": "Admin User",
            },
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, :display_name, 'x')"
            ),
            {
                "id": secondary_admin_user_id,
                "email": "second-admin@acme.com",
                "display_name": "Second Admin",
            },
        )
        await session.execute(
            text(
                "INSERT INTO workspace_members (workspace_id, user_id, role)"
                " VALUES (:workspace_id, :user_id, 'admin')"
            ),
            {"workspace_id": workspace_id, "user_id": primary_admin_user_id},
        )
        await session.execute(
            text(
                "INSERT INTO workspace_members (workspace_id, user_id, role)"
                " VALUES (:workspace_id, :user_id, 'admin')"
            ),
            {"workspace_id": workspace_id, "user_id": secondary_admin_user_id},
        )
        await session.commit()


async def _seed_with_password(
    workspace_id: uuid.UUID,
    admin_user_id: uuid.UUID,
) -> None:
    """Seed workspace with admin user having a real hashed password."""
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Cookie Corp', 'cookie-corp', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Cookie Admin', :hashed_password)"
            ),
            {
                "id": admin_user_id,
                "email": "cookie-admin@example.com",
                "hashed_password": hash_password("password123"),
            },
        )
        await session.execute(
            text(
                "INSERT INTO workspace_members (workspace_id, user_id, role)"
                " VALUES (:workspace_id, :user_id, 'admin')"
            ),
            {"workspace_id": workspace_id, "user_id": admin_user_id},
        )
        await session.commit()


async def _cleanup(workspace_id: uuid.UUID, *user_ids: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM audit_log_entries WHERE workspace_id = :id"),
            {"id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM workspace_members WHERE workspace_id = :id"),
            {"id": workspace_id},
        )
        await session.execute(
            text(
                "DELETE FROM users WHERE email IN "
                "('admin@acme.com', 'member@acme.com', 'cookie-admin@example.com')"
            ),
        )
        for user_id in user_ids:
            await session.execute(
                text("DELETE FROM users WHERE id = :id"),
                {"id": user_id},
            )
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :id"),
            {"id": workspace_id},
        )
        await session.commit()


async def _insert_audit_entry(
    workspace_id: uuid.UUID,
    *,
    event_type: str,
    target_type: str,
    target_id: str,
    created_at: datetime,
    actor_user_id: uuid.UUID | None = None,
    payload: dict[str, object] | None = None,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO audit_log_entries "
                "(id, workspace_id, actor_user_id, event_type, target_type, "
                "target_id, payload, created_at) "
                "VALUES (:id, :workspace_id, :actor_user_id, :event_type, "
                ":target_type, :target_id, CAST(:payload AS jsonb), :created_at)"
            ),
            {
                "id": uuid.uuid4(),
                "workspace_id": workspace_id,
                "actor_user_id": actor_user_id,
                "event_type": event_type,
                "target_type": target_type,
                "target_id": target_id,
                "payload": json.dumps(payload or {}),
                "created_at": created_at,
            },
        )
        await session.commit()


async def _fetch_member_role(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
) -> str | None:
    async with metadata_session() as session:
        row = await session.execute(
            sa.select(workspace_members_table.c.role).where(
                workspace_members_table.c.workspace_id == workspace_id,
                workspace_members_table.c.user_id == user_id,
            )
        )
    return row.scalar_one_or_none()


def _auth_headers(user_id: uuid.UUID, workspace_id: uuid.UUID) -> dict[str, str]:
    return {
        "x-workspace-id": str(workspace_id),
        "x-user-id": str(user_id),
    }


def test_settings_returns_workspace_identity_and_live_members() -> None:
    workspace_id = uuid.uuid4()
    admin_user_id = uuid.uuid4()
    member_user_id = uuid.uuid4()
    run_db(_seed(workspace_id, admin_user_id, member_user_id))

    try:
        client = TestClient(create_app())
        response = client.get(
            f"/api/workspaces/{workspace_id}/settings",
            headers=_auth_headers(admin_user_id, workspace_id),
        )

        assert response.status_code == 200
        body = response.json()
        assert body["workspace"]["id"] == str(workspace_id)
        assert body["workspace"]["name"] == "Acme Corp"
        assert body["workspace"]["slug"] == "acme-corp"
        assert body["workspace"]["tagging"] == "internal"
        assert body["workspace"]["created_at"]

        assert [member["email"] for member in body["members"]] == [
            "admin@acme.com",
            "member@acme.com",
        ]
        assert body["members"][0]["display_name"] == "Admin User"
        assert body["members"][0]["role"] == "admin"
        assert body["members"][0]["joined_at"]
        assert body["members"][1]["display_name"] == "Member User"
        assert body["members"][1]["role"] == "member"
        assert body["members"][1]["joined_at"]
    finally:
        run_db(_cleanup(workspace_id))


def test_settings_returns_403_for_non_admin_members() -> None:
    workspace_id = uuid.uuid4()
    admin_user_id = uuid.uuid4()
    member_user_id = uuid.uuid4()
    run_db(_seed(workspace_id, admin_user_id, member_user_id))

    try:
        client = TestClient(create_app())
        response = client.get(
            f"/api/workspaces/{workspace_id}/settings",
            headers=_auth_headers(member_user_id, workspace_id),
        )

        assert response.status_code == 403
    finally:
        run_db(_cleanup(workspace_id))


def test_settings_returns_401_for_unauthenticated_requests(
    monkeypatch: MonkeyPatch,
) -> None:
    """Without any auth context, return 401."""
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()

    try:
        client = TestClient(create_app())
        workspace_id = uuid.uuid4()
        response = client.get(f"/api/workspaces/{workspace_id}/settings")
        assert response.status_code == 401
    finally:
        get_settings.cache_clear()


def test_settings_works_with_session_cookie_auth(
    monkeypatch: MonkeyPatch,
) -> None:
    """Admin accesses settings via a signed session cookie."""
    workspace_id = uuid.uuid4()
    admin_user_id = uuid.uuid4()
    monkeypatch.setenv("ETCHBI_SESSION_SECRET", "test-session-secret")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()
    run_db(_seed_with_password(workspace_id, admin_user_id))

    try:
        client = TestClient(create_app())
        cookie = encode_session_cookie(
            SessionData(user_id=admin_user_id, workspace_id=workspace_id),
            secret="test-session-secret",
        )
        client.cookies.set("etchbi_session", cookie)

        response = client.get(f"/api/workspaces/{workspace_id}/settings")

        assert response.status_code == 200
        body = response.json()
        assert body["workspace"]["id"] == str(workspace_id)
        assert body["workspace"]["name"] == "Cookie Corp"
        assert len(body["members"]) == 1
        assert body["members"][0]["email"] == "cookie-admin@example.com"
        assert body["members"][0]["role"] == "admin"
    finally:
        run_db(_cleanup(workspace_id))
        get_settings.cache_clear()


def test_settings_cookie_auth_non_admin_returns_403(
    monkeypatch: MonkeyPatch,
) -> None:
    """Non-admin member using cookie auth is denied access to settings."""
    workspace_id = uuid.uuid4()
    admin_user_id = uuid.uuid4()
    member_user_id = uuid.uuid4()
    monkeypatch.setenv("ETCHBI_SESSION_SECRET", "test-session-secret")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()
    run_db(_seed(workspace_id, admin_user_id, member_user_id))

    try:
        client = TestClient(create_app())
        cookie = encode_session_cookie(
            SessionData(user_id=member_user_id, workspace_id=workspace_id),
            secret="test-session-secret",
        )
        client.cookies.set("etchbi_session", cookie)

        response = client.get(f"/api/workspaces/{workspace_id}/settings")

        assert response.status_code == 403
    finally:
        run_db(_cleanup(workspace_id))
        get_settings.cache_clear()


def test_admin_can_change_another_members_role() -> None:
    workspace_id = uuid.uuid4()
    admin_user_id = uuid.uuid4()
    member_user_id = uuid.uuid4()
    run_db(_seed(workspace_id, admin_user_id, member_user_id))

    try:
        client = TestClient(create_app())
        response = client.patch(
            f"/api/workspaces/{workspace_id}/members/{member_user_id}",
            headers=_auth_headers(admin_user_id, workspace_id),
            json={"role": "viewer"},
        )

        assert response.status_code == 200
        body = response.json()
        assert body["id"] == str(member_user_id)
        assert body["email"] == "member@acme.com"
        assert body["display_name"] == "Member User"
        assert body["role"] == "viewer"
        assert body["joined_at"]

        assert run_db(_fetch_member_role(workspace_id, member_user_id)) == "viewer"

        entries = run_db(list_audit_log_for_workspace(workspace_id))
        assert [entry.event_type for entry in entries] == [
            "workspace.member_role_changed"
        ]
        assert entries[0].actor_user_id == admin_user_id
        assert entries[0].target_type == "workspace_member"
        assert entries[0].target_id == str(member_user_id)
        assert entries[0].payload["previous_role"] == "member"
        assert entries[0].payload["new_role"] == "viewer"
    finally:
        run_db(_cleanup(workspace_id))


def test_non_admin_cannot_change_member_role() -> None:
    workspace_id = uuid.uuid4()
    admin_user_id = uuid.uuid4()
    member_user_id = uuid.uuid4()
    run_db(_seed(workspace_id, admin_user_id, member_user_id))

    try:
        client = TestClient(create_app())
        response = client.patch(
            f"/api/workspaces/{workspace_id}/members/{admin_user_id}",
            headers=_auth_headers(member_user_id, workspace_id),
            json={"role": "viewer"},
        )

        assert response.status_code == 403
        assert response.json() == {
            "code": "PermissionDenied",
            "detail": "Missing capability: manage_workspace",
        }
        assert run_db(_fetch_member_role(workspace_id, admin_user_id)) == "admin"
    finally:
        run_db(_cleanup(workspace_id))


def test_admin_cannot_change_their_own_role() -> None:
    workspace_id = uuid.uuid4()
    admin_user_id = uuid.uuid4()
    member_user_id = uuid.uuid4()
    run_db(_seed(workspace_id, admin_user_id, member_user_id))

    try:
        client = TestClient(create_app())
        response = client.patch(
            f"/api/workspaces/{workspace_id}/members/{admin_user_id}",
            headers=_auth_headers(admin_user_id, workspace_id),
            json={"role": "viewer"},
        )

        assert response.status_code == 400
        assert response.json() == {
            "detail": "Admins cannot change their own workspace role.",
        }
        assert run_db(_fetch_member_role(workspace_id, admin_user_id)) == "admin"
    finally:
        run_db(_cleanup(workspace_id))


def test_admin_can_revoke_member_access() -> None:
    workspace_id = uuid.uuid4()
    admin_user_id = uuid.uuid4()
    member_user_id = uuid.uuid4()
    run_db(_seed(workspace_id, admin_user_id, member_user_id))

    try:
        client = TestClient(create_app())
        response = client.delete(
            f"/api/workspaces/{workspace_id}/members/{member_user_id}",
            headers=_auth_headers(admin_user_id, workspace_id),
        )

        assert response.status_code == 204
        assert run_db(_fetch_member_role(workspace_id, member_user_id)) is None

        entries = run_db(list_audit_log_for_workspace(workspace_id))
        assert [entry.event_type for entry in entries] == [
            "workspace.member_revoked"
        ]
        assert entries[0].actor_user_id == admin_user_id
        assert entries[0].target_type == "workspace_member"
        assert entries[0].target_id == str(member_user_id)
        assert entries[0].payload["email"] == "member@acme.com"
        assert entries[0].payload["role"] == "member"
    finally:
        run_db(_cleanup(workspace_id))


def test_admin_cannot_revoke_their_own_access() -> None:
    workspace_id = uuid.uuid4()
    admin_user_id = uuid.uuid4()
    member_user_id = uuid.uuid4()
    run_db(_seed(workspace_id, admin_user_id, member_user_id))

    try:
        client = TestClient(create_app())
        response = client.delete(
            f"/api/workspaces/{workspace_id}/members/{admin_user_id}",
            headers=_auth_headers(admin_user_id, workspace_id),
        )

        assert response.status_code == 400
        assert response.json() == {
            "detail": "Admins cannot revoke their own workspace access.",
        }
        assert run_db(_fetch_member_role(workspace_id, admin_user_id)) == "admin"
    finally:
        run_db(_cleanup(workspace_id))


@pytest.mark.parametrize(
    ("first", "second"),
    [("PATCH", "PATCH"), ("DELETE", "DELETE"), ("PATCH", "DELETE")],
)
def test_overlapping_admin_changes_keep_an_administrator(
    first: str, second: str, monkeypatch: MonkeyPatch
) -> None:
    """Both people open Settings as Admin. Only the first decision can stand."""
    workspace_id, mina, rowan = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    async def handover() -> None:
        await _seed_admin_pair(workspace_id, mina, rowan)
        authorized = asyncio.Barrier(2)
        resolve = decorators.resolve_role

        async def meet_after_read(
            team: uuid.UUID, actor: uuid.UUID
        ) -> WorkspaceRole | None:
            role = await resolve(team, actor)
            assert role is WorkspaceRole.ADMIN
            await asyncio.wait_for(authorized.wait(), timeout=5)
            return role

        monkeypatch.setattr(decorators, "resolve_role", meet_after_read)
        try:
            async with AsyncClient(
                transport=ASGITransport(app=create_app()), base_url="http://test"
            ) as client:

                async def change(
                    method: str, actor: uuid.UUID, other: uuid.UUID
                ) -> int:
                    response = await client.request(
                        method,
                        f"/api/workspaces/{workspace_id}/members/{other}",
                        headers=_auth_headers(actor, workspace_id),
                        json={"role": "member"} if method == "PATCH" else None,
                    )
                    return response.status_code

                results = await asyncio.gather(
                    change(first, mina, rowan), change(second, rowan, mina)
                )
            roles = [await _fetch_member_role(workspace_id, u) for u in (mina, rowan)]
            assert roles.count("admin") == 1
            winner = roles.index("admin")
            removed = (first, second)[winner] == "DELETE"
            assert roles[1 - winner] == (None if removed else "member")
            assert results[winner] == (204 if removed else 200)
            assert results[1 - winner] == (401 if removed else 403)
            [entry] = await list_audit_log_for_workspace(workspace_id)
            assert entry.actor_user_id == (mina, rowan)[winner]
            assert entry.target_id == str((rowan, mina)[winner])
        finally:
            await _cleanup(workspace_id, mina, rowan)

    run_db(handover())


def test_handover_keeps_other_team_and_rolls_back_a_failed_audit() -> None:
    north, harbor, mina, rowan = (uuid.uuid4() for _ in range(4))

    def interrupt_audit(*_: object) -> None:
        raise sa.exc.SQLAlchemyError("Interrupted audit write")

    async def exercise() -> None:
        await _seed_admin_pair(north, mina, rowan)
        await _insert_workspace(harbor)
        try:
            async with metadata_session() as session:
                await session.execute(
                    sa.insert(workspace_members_table),
                    [
                        {"workspace_id": harbor, "user_id": mina, "role": "member"},
                        {"workspace_id": harbor, "user_id": rowan, "role": "admin"},
                    ],
                )
                await session.commit()
            with pytest.raises(PermissionDenied):
                await change_membership(harbor, mina, rowan, new_role=None)
            sa.event.listen(AuditLogEntry, "before_insert", interrupt_audit)
            try:
                with pytest.raises(sa.exc.SQLAlchemyError, match="Interrupted audit"):
                    await change_membership(north, mina, rowan, new_role=None)
            finally:
                sa.event.remove(AuditLogEntry, "before_insert", interrupt_audit)
            assert await _fetch_member_role(north, rowan) == "admin"
            await change_membership(north, mina, rowan, new_role=WorkspaceRole.ADMIN)
            assert not await list_audit_log_for_workspace(north)
            await change_membership(north, mina, rowan, new_role=WorkspaceRole.MEMBER)
            assert await _fetch_member_role(north, rowan) == "member"
            assert await _fetch_member_role(harbor, rowan) == "admin"
            assert not await list_audit_log_for_workspace(harbor)
        finally:
            async with metadata_session() as session:
                await session.execute(
                    sa.delete(workspaces_table).where(workspaces_table.c.id == harbor)
                )
                await session.commit()
            await _cleanup(north, mina, rowan)

    run_db(exercise())


def test_revoked_admin_loses_access_on_subsequent_settings_request() -> None:
    """UX-016: a revoked member's next protected request gets the typed
    ``membership_revoked`` session-invalidation code, not a page-local
    ``PermissionDenied`` — see `backend.shared.errors.SessionInvalidError`
    and `require_active_session` for why these are different in kind."""
    workspace_id = uuid.uuid4()
    acting_admin_user_id = uuid.uuid4()
    revoked_admin_user_id = uuid.uuid4()
    run_db(_seed_admin_pair(workspace_id, acting_admin_user_id, revoked_admin_user_id))

    try:
        client = TestClient(create_app())
        revoked_before = client.get(
            f"/api/workspaces/{workspace_id}/settings",
            headers=_auth_headers(revoked_admin_user_id, workspace_id),
        )
        assert revoked_before.status_code == 200

        revoked = client.delete(
            f"/api/workspaces/{workspace_id}/members/{revoked_admin_user_id}",
            headers=_auth_headers(acting_admin_user_id, workspace_id),
        )
        assert revoked.status_code == 204

        revoked_after = client.get(
            f"/api/workspaces/{workspace_id}/settings",
            headers=_auth_headers(revoked_admin_user_id, workspace_id),
        )
        assert revoked_after.status_code == 401
        assert revoked_after.json() == {
            "code": "membership_revoked",
            "detail": "Membership in this Workspace was revoked.",
            "other_workspaces": [],
        }
    finally:
        run_db(_cleanup(workspace_id, acting_admin_user_id, revoked_admin_user_id))


def test_patch_nonexistent_member_returns_404() -> None:
    workspace_id = uuid.uuid4()
    admin_user_id = uuid.uuid4()
    member_user_id = uuid.uuid4()
    run_db(_seed(workspace_id, admin_user_id, member_user_id))

    try:
        client = TestClient(create_app())
        response = client.patch(
            f"/api/workspaces/{workspace_id}/members/{uuid.uuid4()}",
            headers=_auth_headers(admin_user_id, workspace_id),
            json={"role": "viewer"},
        )

        assert response.status_code == 404
        assert response.json() == {"detail": "Member not found"}
        assert run_db(_fetch_member_role(workspace_id, admin_user_id)) == "admin"
        assert run_db(_fetch_member_role(workspace_id, member_user_id)) == "member"
    finally:
        run_db(_cleanup(workspace_id))


def test_delete_nonexistent_member_returns_404() -> None:
    workspace_id = uuid.uuid4()
    admin_user_id = uuid.uuid4()
    member_user_id = uuid.uuid4()
    run_db(_seed(workspace_id, admin_user_id, member_user_id))

    try:
        client = TestClient(create_app())
        response = client.delete(
            f"/api/workspaces/{workspace_id}/members/{uuid.uuid4()}",
            headers=_auth_headers(admin_user_id, workspace_id),
        )

        assert response.status_code == 404
        assert response.json() == {"detail": "Member not found"}
        assert run_db(_fetch_member_role(workspace_id, admin_user_id)) == "admin"
        assert run_db(_fetch_member_role(workspace_id, member_user_id)) == "member"
    finally:
        run_db(_cleanup(workspace_id))


def test_admin_can_read_workspace_audit_log_with_retention_filtering() -> None:
    workspace_id = uuid.uuid4()
    admin_user_id = uuid.uuid4()
    member_user_id = uuid.uuid4()
    run_db(_seed(workspace_id, admin_user_id, member_user_id))

    now = datetime.now(UTC)
    in_window_older = now - timedelta(days=20)
    in_window_newer = now - timedelta(hours=2)
    expired = now - timedelta(days=366)

    try:
        run_db(
            _insert_audit_entry(
                workspace_id,
                actor_user_id=admin_user_id,
                event_type="workspace.member_revoked",
                target_type="workspace_member",
                target_id="member-1",
                payload={"role": "member"},
                created_at=in_window_older,
            )
        )
        run_db(
            _insert_audit_entry(
                workspace_id,
                actor_user_id=member_user_id,
                event_type="connection.deleted",
                target_type="connection",
                target_id="conn-2",
                payload={"name": "Warehouse"},
                created_at=in_window_newer,
            )
        )
        run_db(
            _insert_audit_entry(
                workspace_id,
                actor_user_id=admin_user_id,
                event_type="connection.created",
                target_type="connection",
                target_id="conn-old",
                payload={"name": "Legacy"},
                created_at=expired,
            )
        )

        client = TestClient(create_app())
        response = client.get(
            f"/api/workspaces/{workspace_id}/audit-log",
            headers=_auth_headers(admin_user_id, workspace_id),
        )

        assert response.status_code == 200
        body = response.json()
        assert body["next_before_id"] is None
        assert [item["event_type"] for item in body["items"]] == [
            "connection.deleted",
            "workspace.member_revoked",
        ]
        assert body["items"][0]["target_type"] == "connection"
        assert body["items"][0]["target_id"] == "conn-2"
        assert body["items"][0]["actor_user_id"] == str(member_user_id)
        assert body["items"][0]["actor_email"] == "member@acme.com"
        assert body["items"][0]["actor_display_name"] == "Member User"
        assert body["items"][0]["payload"] == {"name": "Warehouse"}
        assert body["items"][1]["actor_user_id"] == str(admin_user_id)
        assert body["items"][1]["actor_email"] == "admin@acme.com"
        assert body["items"][1]["actor_display_name"] == "Admin User"
    finally:
        run_db(_cleanup(workspace_id))


def test_audit_log_returns_403_for_non_admin_members() -> None:
    workspace_id = uuid.uuid4()
    admin_user_id = uuid.uuid4()
    member_user_id = uuid.uuid4()
    run_db(_seed(workspace_id, admin_user_id, member_user_id))

    try:
        client = TestClient(create_app())
        response = client.get(
            f"/api/workspaces/{workspace_id}/audit-log",
            headers=_auth_headers(member_user_id, workspace_id),
        )

        assert response.status_code == 403
        assert response.json() == {
            "code": "PermissionDenied",
            "detail": "Missing capability: view_audit_log",
        }
    finally:
        run_db(_cleanup(workspace_id))


def test_audit_log_paginates_without_cross_workspace_leakage() -> None:
    workspace_id = uuid.uuid4()
    other_workspace_id = uuid.uuid4()
    admin_user_id = uuid.uuid4()
    member_user_id = uuid.uuid4()
    run_db(_seed(workspace_id, admin_user_id, member_user_id))
    run_db(
        _insert_workspace(
            other_workspace_id,
            name="Other Corp",
            slug="other-corp",
        )
    )

    now = datetime.now(UTC)

    try:
        run_db(
            _insert_audit_entry(
                workspace_id,
                actor_user_id=admin_user_id,
                event_type="workspace.member_role_changed",
                target_type="workspace_member",
                target_id="member-1",
                created_at=now - timedelta(hours=4),
                payload={"new_role": "viewer"},
            )
        )
        run_db(
            _insert_audit_entry(
                workspace_id,
                actor_user_id=member_user_id,
                event_type="connection.deleted",
                target_type="connection",
                target_id="conn-2",
                created_at=now - timedelta(hours=3),
                payload={"name": "Warehouse"},
            )
        )
        run_db(
            _insert_audit_entry(
                workspace_id,
                actor_user_id=None,
                event_type="workspace.snapshot_generated",
                target_type="workspace",
                target_id=str(workspace_id),
                created_at=now - timedelta(hours=2),
                payload={"source": "system"},
            )
        )
        run_db(
            _insert_audit_entry(
                other_workspace_id,
                actor_user_id=admin_user_id,
                event_type="workspace.member_revoked",
                target_type="workspace_member",
                target_id="member-x",
                created_at=now - timedelta(hours=1),
                payload={"role": "member"},
            )
        )

        client = TestClient(create_app())
        first_page = client.get(
            f"/api/workspaces/{workspace_id}/audit-log?limit=2",
            headers=_auth_headers(admin_user_id, workspace_id),
        )

        assert first_page.status_code == 200
        first_body = first_page.json()
        assert [item["event_type"] for item in first_body["items"]] == [
            "workspace.snapshot_generated",
            "connection.deleted",
        ]
        assert first_body["items"][0]["actor_user_id"] is None
        assert first_body["items"][0]["actor_email"] is None
        assert first_body["items"][0]["actor_display_name"] is None
        assert first_body["next_before_id"] == first_body["items"][-1]["id"]

        second_page = client.get(
            (
                f"/api/workspaces/{workspace_id}/audit-log"
                f"?limit=2&before_id={first_body['next_before_id']}"
            ),
            headers=_auth_headers(admin_user_id, workspace_id),
        )

        assert second_page.status_code == 200
        second_body = second_page.json()
        assert [item["event_type"] for item in second_body["items"]] == [
            "workspace.member_role_changed"
        ]
        assert second_body["next_before_id"] is None
    finally:
        run_db(_cleanup(workspace_id))
        run_db(_cleanup(other_workspace_id, admin_user_id, member_user_id))


def test_admin_can_export_workspace_audit_log_as_csv() -> None:
    workspace_id = uuid.uuid4()
    admin_user_id = uuid.uuid4()
    member_user_id = uuid.uuid4()
    run_db(_seed(workspace_id, admin_user_id, member_user_id))

    now = datetime.now(UTC)
    in_window = now - timedelta(days=30)
    null_actor = now - timedelta(days=5)
    expired = now - timedelta(days=366)

    try:
        run_db(
            _insert_audit_entry(
                workspace_id,
                actor_user_id=admin_user_id,
                event_type="workspace.member_revoked",
                target_type="workspace_member",
                target_id="member-1",
                payload={"role": "member"},
                created_at=in_window,
            )
        )
        run_db(
            _insert_audit_entry(
                workspace_id,
                actor_user_id=None,
                event_type="workspace.snapshot_generated",
                target_type="workspace",
                target_id=str(workspace_id),
                payload={"source": "system"},
                created_at=null_actor,
            )
        )
        run_db(
            _insert_audit_entry(
                workspace_id,
                actor_user_id=member_user_id,
                event_type="connection.created",
                target_type="connection",
                target_id="conn-old",
                payload={"name": "Legacy"},
                created_at=expired,
            )
        )

        client = TestClient(create_app())
        response = client.get(
            f"/api/workspaces/{workspace_id}/audit-log/export",
            headers=_auth_headers(admin_user_id, workspace_id),
        )

        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/csv")
        assert (
            response.headers["content-disposition"]
            == f'attachment; filename="workspace-audit-log-{workspace_id}.csv"'
        )

        rows = list(csv.DictReader(io.StringIO(response.text)))
        assert [row["event_type"] for row in rows] == [
            "workspace.snapshot_generated",
            "workspace.member_revoked",
        ]
        assert rows[0]["actor_user_id"] == ""
        assert rows[0]["actor_email"] == ""
        assert rows[0]["actor_display_name"] == ""
        assert rows[0]["payload"] == '{"source":"system"}'
        assert rows[1]["actor_user_id"] == str(admin_user_id)
        assert rows[1]["actor_email"] == "admin@acme.com"
        assert rows[1]["actor_display_name"] == "Admin User"
        assert rows[1]["payload"] == '{"role":"member"}'
        assert "conn-old" not in response.text
    finally:
        run_db(_cleanup(workspace_id))


def test_admin_export_treats_display_names_as_text_without_altering_json() -> None:
    workspace, admin, member = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    run_db(_seed(workspace, admin, member))

    async def set_name() -> None:
        async with metadata_session() as db:
            await db.execute(
                text("UPDATE users SET display_name = :name WHERE id = :id"),
                {"name": "+Regional team", "id": admin},
            )
            await db.commit()

    try:
        run_db(set_name())
        run_db(
            _insert_audit_entry(
                workspace,
                actor_user_id=admin,
                event_type="workspace.member_revoked",
                target_type="workspace_member",
                target_id="=5",
                created_at=datetime.now(UTC),
            )
        )
        client = TestClient(create_app())
        url = f"/api/workspaces/{workspace}/audit-log"
        headers = _auth_headers(admin, workspace)
        original = client.get(url, headers=headers).json()["items"][0]
        assert original["actor_display_name"] == "+Regional team"
        download = client.get(url + "/export", headers=headers)
        assert download.status_code == 200
        row = next(csv.DictReader(io.StringIO(download.text)))
        assert row["actor_display_name"] == "'+Regional team"
        assert row["target_id"] == "'=5"
    finally:
        run_db(_cleanup(workspace, admin, member))


def test_audit_log_export_returns_403_for_non_admin_members() -> None:
    workspace_id = uuid.uuid4()
    admin_user_id = uuid.uuid4()
    member_user_id = uuid.uuid4()
    run_db(_seed(workspace_id, admin_user_id, member_user_id))

    try:
        client = TestClient(create_app())
        response = client.get(
            f"/api/workspaces/{workspace_id}/audit-log/export",
            headers=_auth_headers(member_user_id, workspace_id),
        )

        assert response.status_code == 403
        assert response.json() == {
            "code": "PermissionDenied",
            "detail": "Missing capability: view_audit_log",
        }
    finally:
        run_db(_cleanup(workspace_id))


# --- PATCH /workspaces/{id} tagging ---


async def _seed_viewer(
    workspace_id: uuid.UUID,
    admin_user_id: uuid.UUID,
    viewer_user_id: uuid.UUID,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Acme Corp', 'acme-corp', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, :display_name, 'x')"
            ),
            {
                "id": admin_user_id,
                "email": "admin@acme.com",
                "display_name": "Admin User",
            },
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, :display_name, 'x')"
            ),
            {
                "id": viewer_user_id,
                "email": "viewer@acme.com",
                "display_name": "Viewer User",
            },
        )
        await session.execute(
            text(
                "INSERT INTO workspace_members (workspace_id, user_id, role)"
                " VALUES (:workspace_id, :user_id, 'admin')"
            ),
            {"workspace_id": workspace_id, "user_id": admin_user_id},
        )
        await session.execute(
            text(
                "INSERT INTO workspace_members (workspace_id, user_id, role)"
                " VALUES (:workspace_id, :user_id, 'viewer')"
            ),
            {"workspace_id": workspace_id, "user_id": viewer_user_id},
        )
        await session.commit()


async def _fetch_workspace_tagging(workspace_id: uuid.UUID) -> str | None:
    async with metadata_session() as session:
        row = await session.execute(
            sa.select(workspaces_table.c.tagging).where(
                workspaces_table.c.id == workspace_id
            )
        )
    return row.scalar_one_or_none()


def test_admin_can_patch_workspace_tagging() -> None:
    workspace_id = uuid.uuid4()
    admin_user_id = uuid.uuid4()
    member_user_id = uuid.uuid4()
    run_db(_seed(workspace_id, admin_user_id, member_user_id))

    try:
        client = TestClient(create_app())
        response = client.patch(
            f"/api/workspaces/{workspace_id}",
            headers=_auth_headers(admin_user_id, workspace_id),
            json={"tagging": "external"},
        )

        assert response.status_code == 200
        body = response.json()
        assert body["id"] == str(workspace_id)
        assert body["tagging"] == "external"
        assert run_db(_fetch_workspace_tagging(workspace_id)) == "external"
    finally:
        run_db(_cleanup(workspace_id))


def test_member_cannot_patch_workspace_tagging() -> None:
    workspace_id = uuid.uuid4()
    admin_user_id = uuid.uuid4()
    member_user_id = uuid.uuid4()
    run_db(_seed(workspace_id, admin_user_id, member_user_id))

    try:
        client = TestClient(create_app())
        response = client.patch(
            f"/api/workspaces/{workspace_id}",
            headers=_auth_headers(member_user_id, workspace_id),
            json={"tagging": "external"},
        )

        assert response.status_code == 403
        assert run_db(_fetch_workspace_tagging(workspace_id)) == "internal"
    finally:
        run_db(_cleanup(workspace_id))


def test_viewer_cannot_patch_workspace_tagging() -> None:
    workspace_id = uuid.uuid4()
    admin_user_id = uuid.uuid4()
    viewer_user_id = uuid.uuid4()
    run_db(_seed_viewer(workspace_id, admin_user_id, viewer_user_id))

    try:
        client = TestClient(create_app())
        response = client.patch(
            f"/api/workspaces/{workspace_id}",
            headers=_auth_headers(viewer_user_id, workspace_id),
            json={"tagging": "external"},
        )

        assert response.status_code == 403
        assert run_db(_fetch_workspace_tagging(workspace_id)) == "internal"
    finally:
        run_db(
            _cleanup_viewer(workspace_id, admin_user_id, viewer_user_id)
        )


async def _cleanup_viewer(
    workspace_id: uuid.UUID,
    admin_user_id: uuid.UUID,
    viewer_user_id: uuid.UUID,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM audit_log_entries WHERE workspace_id = :id"),
            {"id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM workspace_members WHERE workspace_id = :id"),
            {"id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM users WHERE id = :id"),
            {"id": admin_user_id},
        )
        await session.execute(
            text("DELETE FROM users WHERE id = :id"),
            {"id": viewer_user_id},
        )
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :id"),
            {"id": workspace_id},
        )
        await session.commit()


def test_patch_workspace_tagging_with_invalid_value_returns_422() -> None:
    workspace_id = uuid.uuid4()
    admin_user_id = uuid.uuid4()
    member_user_id = uuid.uuid4()
    run_db(_seed(workspace_id, admin_user_id, member_user_id))

    try:
        client = TestClient(create_app())
        response = client.patch(
            f"/api/workspaces/{workspace_id}",
            headers=_auth_headers(admin_user_id, workspace_id),
            json={"tagging": "dogfooding"},
        )

        assert response.status_code == 422
    finally:
        run_db(_cleanup(workspace_id))


def test_patch_workspace_tagging_writes_audit_log_entry() -> None:
    workspace_id = uuid.uuid4()
    admin_user_id = uuid.uuid4()
    member_user_id = uuid.uuid4()
    run_db(_seed(workspace_id, admin_user_id, member_user_id))

    try:
        client = TestClient(create_app())
        response = client.patch(
            f"/api/workspaces/{workspace_id}",
            headers=_auth_headers(admin_user_id, workspace_id),
            json={"tagging": "external"},
        )

        assert response.status_code == 200

        entries = run_db(list_audit_log_for_workspace(workspace_id))
        assert [e.event_type for e in entries] == ["workspace.tagging_changed"]
        entry = entries[0]
        assert entry.actor_user_id == admin_user_id
        assert entry.target_type == "workspace"
        assert entry.target_id == str(workspace_id)
        assert entry.payload["previous_tagging"] == "internal"
        assert entry.payload["new_tagging"] == "external"
    finally:
        run_db(_cleanup(workspace_id))
