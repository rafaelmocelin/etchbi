from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.api.app import create_app
from backend.auth.passwords import hash_password, verify_password
from backend.models.schema import invitations_table
from backend.permissions.resolver import Capability, Role, has_capability
from backend.shared.config import get_settings
from backend.shared.db import get_engine, metadata_session
from backend.storage.audit_log import list_for_workspace as list_audit_log_for_workspace


def _expected_capabilities(role: str) -> list[str]:
    """UX-006 Slice A: session/login/accept bodies now carry the resolved
    capability set. Computed from `resolver.py`'s own matrix — never a
    second, hand-copied list — so this test cannot itself drift from the
    canonical source.
    """
    return sorted(
        capability.value
        for capability in Capability
        if has_capability(Role(role), capability)
    )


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
                " VALUES (:id, 'Acme Corp', 'acme-corp', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Admin User', 'x')"
            ),
            {"id": user_id, "email": "admin@acme.com"},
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


async def _cleanup_workspace(
    workspace_id: uuid.UUID,
    *user_ids: uuid.UUID,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM audit_log_entries WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM invitations WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM workspace_members WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        for user_id in user_ids:
            await session.execute(
                text("DELETE FROM users WHERE id = :user_id"),
                {"user_id": user_id},
            )
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.commit()


async def _fetch_invitation(workspace_id: uuid.UUID) -> dict[str, object] | None:
    async with metadata_session() as session:
        row = await session.execute(
            sa.select(
                invitations_table.c.id,
                invitations_table.c.email,
                invitations_table.c.role,
                invitations_table.c.token_hash,
                invitations_table.c.invited_by,
                invitations_table.c.expires_at,
                invitations_table.c.accepted_at,
                invitations_table.c.revoked_at,
            ).where(invitations_table.c.workspace_id == workspace_id)
        )
        invitation = row.mappings().one_or_none()
    return dict(invitation) if invitation is not None else None


async def _count_invitations(workspace_id: uuid.UUID) -> int:
    async with metadata_session() as session:
        row = await session.execute(
            sa.select(sa.func.count())
            .select_from(invitations_table)
            .where(invitations_table.c.workspace_id == workspace_id)
        )
    return int(row.scalar_one())


async def _fetch_user_by_email(email: str) -> dict[str, object] | None:
    async with metadata_session() as session:
        row = await session.execute(
            text(
                "SELECT id, email, display_name, hashed_password"
                " FROM users WHERE lower(email) = :email"
            ),
            {"email": email.lower()},
        )
        user = row.mappings().one_or_none()
    return dict(user) if user is not None else None


async def _fetch_workspace_membership(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
) -> dict[str, object] | None:
    async with metadata_session() as session:
        row = await session.execute(
            text(
                "SELECT workspace_id, user_id, role"
                " FROM workspace_members"
                " WHERE workspace_id = :workspace_id AND user_id = :user_id"
            ),
            {"workspace_id": workspace_id, "user_id": user_id},
        )
        membership = row.mappings().one_or_none()
    return dict(membership) if membership is not None else None


async def _count_workspace_memberships(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
) -> int:
    async with metadata_session() as session:
        row = await session.execute(
            text(
                "SELECT COUNT(*) FROM workspace_members"
                " WHERE workspace_id = :workspace_id AND user_id = :user_id"
            ),
            {"workspace_id": workspace_id, "user_id": user_id},
        )
    return int(row.scalar_one())


async def _count_users_by_email(email: str) -> int:
    async with metadata_session() as session:
        row = await session.execute(
            text("SELECT COUNT(*) FROM users WHERE lower(email) = :email"),
            {"email": email.lower()},
        )
    return int(row.scalar_one())


async def _expire_invitation(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            sa.update(invitations_table)
            .where(invitations_table.c.workspace_id == workspace_id)
            .values(expires_at=datetime.now(UTC) - timedelta(minutes=1))
        )
        await session.commit()


async def _revoke_invitation(invitation_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            sa.update(invitations_table)
            .where(invitations_table.c.id == invitation_id)
            .values(revoked_at=datetime.now(UTC))
        )
        await session.commit()


def _auth_headers(user_id: uuid.UUID, workspace_id: uuid.UUID) -> dict[str, str]:
    return {
        "x-user-id": str(user_id),
        "x-workspace-id": str(workspace_id),
    }


def test_admin_can_create_invitation_link_without_storing_raw_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A private HTTP upstream serves a different public HTTPS address.
    public_url = "https://team.example.test"
    monkeypatch.setattr(get_settings(), "etchbi_public_app_url", public_url)
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))

    try:
        client = TestClient(create_app())

        response = client.post(
            f"/api/workspaces/{workspace_id}/invitations",
            headers=_auth_headers(user_id, workspace_id),
            json={
                "email": "invitee@example.com",
                "role": "member",
                "expires_in_days": 7,
            },
        )

        assert response.status_code == 201
        body = response.json()
        assert body["email"] == "invitee@example.com"
        assert body["role"] == "member"
        assert body["invite_url"].partition("?")[0] == f"{public_url}/accept-invite"
        assert body["id"]
        assert body["created_at"]
        assert body["expires_at"]

        raw_token = parse_qs(urlparse(body["invite_url"]).query)["token"][0]
        invitation = run_db(_fetch_invitation(workspace_id))

        assert invitation is not None
        assert invitation["email"] == "invitee@example.com"
        assert invitation["role"] == "member"
        assert invitation["accepted_at"] is None
        assert invitation["revoked_at"] is None
        assert invitation["invited_by"] == user_id
        assert invitation["token_hash"] != raw_token

        entries = run_db(list_audit_log_for_workspace(workspace_id))
        assert [entry.event_type for entry in entries] == [
            "workspace.invitation_created"
        ]
        assert entries[0].actor_user_id == user_id
        assert entries[0].target_type == "invitation"
        assert entries[0].target_id == body["id"]
    finally:
        run_db(_cleanup_workspace(workspace_id, user_id))


def test_new_user_can_accept_invitation_and_receive_session_cookie(monkeypatch) -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    monkeypatch.setenv("ETCHBI_ENVIRONMENT", "dev")
    monkeypatch.setenv("ETCHBI_SESSION_SECRET", "test-session-secret")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))

    created_user_id: uuid.UUID | None = None
    try:
        client = TestClient(create_app())
        created = client.post(
            f"/api/workspaces/{workspace_id}/invitations",
            headers=_auth_headers(user_id, workspace_id),
            json={
                "email": "invitee@example.com",
                "role": "member",
                "expires_in_days": 7,
            },
        )
        assert created.status_code == 201
        raw_token = parse_qs(urlparse(created.json()["invite_url"]).query)["token"][0]

        accepted = client.post(
            "/api/auth/invitations/accept",
            json={
                "token": raw_token,
                "display_name": "Invited User",
                "password": "correct-password",
            },
        )

        assert accepted.status_code == 200
        assert accepted.json()["workspace_id"] == str(workspace_id)
        assert accepted.json()["user_email"] == "invitee@example.com"
        assert accepted.json()["user_id"]
        assert "etchbi_session=" in accepted.headers["set-cookie"]

        created_user = run_db(_fetch_user_by_email("invitee@example.com"))
        assert created_user is not None
        created_user_id = uuid.UUID(str(created_user["id"]))
        assert created_user["display_name"] == "Invited User"
        assert verify_password(
            "correct-password", str(created_user["hashed_password"])
        )

        membership = run_db(_fetch_workspace_membership(workspace_id, created_user_id))
        assert membership is not None
        assert membership["role"] == "member"

        invitation = run_db(_fetch_invitation(workspace_id))
        assert invitation is not None
        assert invitation["accepted_at"] is not None
        assert invitation["revoked_at"] is None

        session_response = client.get("/api/auth/session")
        assert session_response.status_code == 200
        session_body = session_response.json()
        # UX-006 Slice A: session bodies now also carry workspace_name/role/
        # capabilities/capabilities_version (docs/adr/0011). Assert the
        # version marker is present and non-empty rather than pinning its
        # value, and check the rest field-by-field for readability.
        assert session_body["capabilities_version"]
        del session_body["capabilities_version"]
        assert session_body == {
            "user_id": str(created_user_id),
            "workspace_id": str(workspace_id),
            "workspace_name": "Acme Corp",
            "user_email": "invitee@example.com",
            "role": "member",
            "capabilities": _expected_capabilities("member"),
        }

        me_response = client.get(f"/api/workspaces/{workspace_id}/me")
        assert me_response.status_code == 200
        assert me_response.json() == {
            "workspace_name": "Acme Corp",
            "user_email": "invitee@example.com",
        }

        entries = run_db(list_audit_log_for_workspace(workspace_id))
        assert [entry.event_type for entry in entries] == [
            "workspace.invitation_accepted",
            "workspace.invitation_created",
        ]
        assert entries[0].actor_user_id == created_user_id
        assert entries[0].target_type == "invitation"
        assert entries[0].target_id == created.json()["id"]
    finally:
        cleanup_user_ids = (
            (user_id,)
            if created_user_id is None
            else (user_id, created_user_id)
        )
        run_db(_cleanup_workspace(workspace_id, *cleanup_user_ids))
        get_settings.cache_clear()


def test_create_invitation_rejects_duplicate_pending_email_per_workspace() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))

    try:
        client = TestClient(create_app())
        payload = {
            "email": "invitee@example.com",
            "role": "member",
            "expires_in_days": 7,
        }

        created = client.post(
            f"/api/workspaces/{workspace_id}/invitations",
            headers=_auth_headers(user_id, workspace_id),
            json=payload,
        )
        assert created.status_code == 201

        duplicate = client.post(
            f"/api/workspaces/{workspace_id}/invitations",
            headers=_auth_headers(user_id, workspace_id),
            json={**payload, "email": "INVITEE@example.com"},
        )

        assert duplicate.status_code == 409
        assert duplicate.json() == {
            "code": "DuplicatePendingInvitation",
            "detail": "A pending invitation already exists for that email.",
        }
        assert run_db(_count_invitations(workspace_id)) == 1
    finally:
        run_db(_cleanup_workspace(workspace_id, user_id))


def test_accept_invitation_rejects_invalid_token() -> None:
    client = TestClient(create_app())

    response = client.post(
        "/api/auth/invitations/accept",
        json={
            "token": "not-a-real-token",
            "display_name": "Invited User",
            "password": "correct-password",
        },
    )

    assert response.status_code == 404
    assert response.json() == {
        "code": "InvalidInvitationToken",
        "detail": "Invitation token is invalid.",
    }
    assert run_db(_count_users_by_email("invitee@example.com")) == 0


def test_accept_invitation_rejects_empty_display_name() -> None:
    client = TestClient(create_app())

    response = client.post(
        "/api/auth/invitations/accept",
        json={
            "token": "any-token",
            "display_name": "   ",
            "password": "correct-password",
        },
    )

    assert response.status_code == 422
    body = response.json()
    assert any("display_name" in str(detail["loc"]) for detail in body["detail"])


def test_accept_invitation_rejects_expired_token_without_creating_user() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))

    try:
        client = TestClient(create_app())
        created = client.post(
            f"/api/workspaces/{workspace_id}/invitations",
            headers=_auth_headers(user_id, workspace_id),
            json={
                "email": "expired@example.com",
                "role": "viewer",
                "expires_in_days": 7,
            },
        )
        assert created.status_code == 201
        raw_token = parse_qs(urlparse(created.json()["invite_url"]).query)["token"][0]
        run_db(_expire_invitation(workspace_id))

        response = client.post(
            "/api/auth/invitations/accept",
            json={
                "token": raw_token,
                "display_name": "Expired Invitee",
                "password": "correct-password",
            },
        )

        assert response.status_code == 410
        assert response.json() == {
            "code": "InvitationExpired",
            "detail": "Invitation has expired.",
        }
        assert run_db(_count_users_by_email("expired@example.com")) == 0

        invitation = run_db(_fetch_invitation(workspace_id))
        assert invitation is not None
        assert invitation["accepted_at"] is None
    finally:
        run_db(_cleanup_workspace(workspace_id, user_id))


def test_accept_invitation_rejects_already_used_token_without_duplicate_user() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))

    accepted_user_id: uuid.UUID | None = None
    try:
        client = TestClient(create_app())
        created = client.post(
            f"/api/workspaces/{workspace_id}/invitations",
            headers=_auth_headers(user_id, workspace_id),
            json={
                "email": "accepted@example.com",
                "role": "member",
                "expires_in_days": 7,
            },
        )
        assert created.status_code == 201
        raw_token = parse_qs(urlparse(created.json()["invite_url"]).query)["token"][0]

        first = client.post(
            "/api/auth/invitations/accept",
            json={
                "token": raw_token,
                "display_name": "Accepted Invitee",
                "password": "correct-password",
            },
        )
        assert first.status_code == 200
        accepted_user_id = uuid.UUID(first.json()["user_id"])

        second = client.post(
            "/api/auth/invitations/accept",
            json={
                "token": raw_token,
                "display_name": "Accepted Invitee Again",
                "password": "new-password",
            },
        )

        assert second.status_code == 409
        assert second.json() == {
            "code": "InvitationAlreadyAccepted",
            "detail": "Invitation has already been accepted.",
        }
        assert run_db(_count_users_by_email("accepted@example.com")) == 1
    finally:
        cleanup_user_ids = (
            (user_id,)
            if accepted_user_id is None
            else (user_id, accepted_user_id)
        )
        run_db(_cleanup_workspace(workspace_id, *cleanup_user_ids))


def test_accept_invitation_rejects_revoked_token_without_creating_user() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))

    try:
        client = TestClient(create_app())
        created = client.post(
            f"/api/workspaces/{workspace_id}/invitations",
            headers=_auth_headers(user_id, workspace_id),
            json={
                "email": "revoked@example.com",
                "role": "viewer",
                "expires_in_days": 7,
            },
        )
        assert created.status_code == 201
        raw_token = parse_qs(urlparse(created.json()["invite_url"]).query)["token"][0]
        run_db(_revoke_invitation(uuid.UUID(created.json()["id"])))

        response = client.post(
            "/api/auth/invitations/accept",
            json={
                "token": raw_token,
                "display_name": "Revoked Invitee",
                "password": "correct-password",
            },
        )

        assert response.status_code == 409
        assert response.json() == {
            "code": "InvitationRevoked",
            "detail": "Invitation has been revoked.",
        }
        assert run_db(_count_users_by_email("revoked@example.com")) == 0

        invitation = run_db(_fetch_invitation(workspace_id))
        assert invitation is not None
        assert invitation["accepted_at"] is None
    finally:
        run_db(_cleanup_workspace(workspace_id, user_id))


def test_accept_invitation_rejects_already_registered_email() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))

    # Create a user account that matches the invitation email beforehand.
    async def _seed_existing_user(email: str) -> uuid.UUID:
        uid = uuid.uuid4()
        async with metadata_session() as session:
            await session.execute(
                text(
                    "INSERT INTO users (id, email, display_name, hashed_password)"
                    " VALUES (:id, :email, :display_name, :hashed_password)"
                ),
                {
                    "id": uid,
                    "email": email,
                    "display_name": "Existing User",
                    "hashed_password": "some-hash",
                },
            )
            await session.commit()
        return uid

    existing_user_id = run_db(_seed_existing_user("already-registered@example.com"))

    try:
        client = TestClient(create_app())
        created = client.post(
            f"/api/workspaces/{workspace_id}/invitations",
            headers=_auth_headers(user_id, workspace_id),
            json={
                "email": "already-registered@example.com",
                "role": "member",
                "expires_in_days": 7,
            },
        )
        assert created.status_code == 201
        raw_token = parse_qs(urlparse(created.json()["invite_url"]).query)["token"][0]

        response = client.post(
            "/api/auth/invitations/accept",
            json={
                "token": raw_token,
                "display_name": "Should Not Create",
                "password": "correct-password",
            },
        )

        assert response.status_code == 409
        assert response.json() == {
            "code": "InvitationEmailAlreadyRegistered",
            "detail": "An account already exists for this invited email.",
        }
        assert run_db(_count_users_by_email("already-registered@example.com")) == 1

        invitation = run_db(_fetch_invitation(workspace_id))
        assert invitation is not None
        assert invitation["accepted_at"] is None
    finally:
        run_db(_cleanup_workspace(workspace_id, user_id, existing_user_id))


def test_existing_user_can_accept_invitation_and_receive_session_cookie(
    monkeypatch,
) -> None:
    workspace_id = uuid.uuid4()
    admin_user_id = uuid.uuid4()
    existing_user_id = uuid.uuid4()
    monkeypatch.setenv("ETCHBI_ENVIRONMENT", "dev")
    monkeypatch.setenv("ETCHBI_SESSION_SECRET", "test-session-secret")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()
    run_db(_seed_workspace_member(workspace_id, admin_user_id, role="admin"))

    async def _seed_existing_user(email: str, password: str) -> None:
        async with metadata_session() as session:
            await session.execute(
                text(
                    "INSERT INTO users (id, email, display_name, hashed_password)"
                    " VALUES (:id, :email, :display_name, :hashed_password)"
                ),
                {
                    "id": existing_user_id,
                    "email": email,
                    "display_name": "Existing User",
                    "hashed_password": hash_password(password),
                },
            )
            await session.commit()

    run_db(_seed_existing_user("already-registered@example.com", "correct-password"))

    try:
        client = TestClient(create_app())
        created = client.post(
            f"/api/workspaces/{workspace_id}/invitations",
            headers=_auth_headers(admin_user_id, workspace_id),
            json={
                "email": "already-registered@example.com",
                "role": "member",
                "expires_in_days": 7,
            },
        )
        assert created.status_code == 201
        raw_token = parse_qs(urlparse(created.json()["invite_url"]).query)["token"][0]

        accepted = client.post(
            "/api/auth/invitations/accept",
            json={
                "token": raw_token,
                "existing_account": True,
                "password": "correct-password",
            },
        )

        assert accepted.status_code == 200
        accepted_body = accepted.json()
        assert accepted_body["capabilities_version"]
        del accepted_body["capabilities_version"]
        assert accepted_body == {
            "user_id": str(existing_user_id),
            "workspace_id": str(workspace_id),
            "workspace_name": "Acme Corp",
            "user_email": "already-registered@example.com",
            "role": "member",
            "capabilities": _expected_capabilities("member"),
        }
        assert "etchbi_session=" in accepted.headers["set-cookie"]
        assert run_db(_count_users_by_email("already-registered@example.com")) == 1

        membership = run_db(_fetch_workspace_membership(workspace_id, existing_user_id))
        assert membership is not None
        assert membership["role"] == "member"
        assert run_db(_count_workspace_memberships(workspace_id, existing_user_id)) == 1

        invitation = run_db(_fetch_invitation(workspace_id))
        assert invitation is not None
        assert invitation["accepted_at"] is not None
        assert invitation["revoked_at"] is None

        session_response = client.get("/api/auth/session")
        assert session_response.status_code == 200
        session_body = session_response.json()
        assert session_body["capabilities_version"]
        del session_body["capabilities_version"]
        assert session_body == {
            "user_id": str(existing_user_id),
            "workspace_id": str(workspace_id),
            "workspace_name": "Acme Corp",
            "user_email": "already-registered@example.com",
            "role": "member",
            "capabilities": _expected_capabilities("member"),
        }

        me_response = client.get(f"/api/workspaces/{workspace_id}/me")
        assert me_response.status_code == 200
        assert me_response.json() == {
            "workspace_name": "Acme Corp",
            "user_email": "already-registered@example.com",
        }
    finally:
        run_db(_cleanup_workspace(workspace_id, admin_user_id, existing_user_id))
        get_settings.cache_clear()


def test_existing_user_invitation_rejects_bad_password() -> None:
    workspace_id = uuid.uuid4()
    admin_user_id = uuid.uuid4()
    existing_user_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, admin_user_id, role="admin"))

    async def _seed_existing_user(email: str, password: str) -> None:
        async with metadata_session() as session:
            await session.execute(
                text(
                    "INSERT INTO users (id, email, display_name, hashed_password)"
                    " VALUES (:id, :email, :display_name, :hashed_password)"
                ),
                {
                    "id": existing_user_id,
                    "email": email,
                    "display_name": "Existing User",
                    "hashed_password": hash_password(password),
                },
            )
            await session.commit()

    run_db(_seed_existing_user("existing@example.com", "correct-password"))

    try:
        client = TestClient(create_app())
        created = client.post(
            f"/api/workspaces/{workspace_id}/invitations",
            headers=_auth_headers(admin_user_id, workspace_id),
            json={
                "email": "existing@example.com",
                "role": "viewer",
                "expires_in_days": 7,
            },
        )
        assert created.status_code == 201
        raw_token = parse_qs(urlparse(created.json()["invite_url"]).query)["token"][0]

        rejected = client.post(
            "/api/auth/invitations/accept",
            json={
                "token": raw_token,
                "existing_account": True,
                "password": "wrong-password",
            },
        )

        assert rejected.status_code == 401
        assert rejected.json() == {"detail": "Invalid email or password"}
        assert run_db(_count_users_by_email("existing@example.com")) == 1
        assert run_db(_count_workspace_memberships(workspace_id, existing_user_id)) == 0

        invitation = run_db(_fetch_invitation(workspace_id))
        assert invitation is not None
        assert invitation["accepted_at"] is None
        assert invitation["revoked_at"] is None
    finally:
        run_db(_cleanup_workspace(workspace_id, admin_user_id, existing_user_id))


def test_existing_user_already_in_workspace_accepts_invitation_cleanly(
    monkeypatch,
) -> None:
    workspace_id = uuid.uuid4()
    admin_user_id = uuid.uuid4()
    existing_user_id = uuid.uuid4()
    monkeypatch.setenv("ETCHBI_ENVIRONMENT", "dev")
    monkeypatch.setenv("ETCHBI_SESSION_SECRET", "test-session-secret")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()
    run_db(_seed_workspace_member(workspace_id, admin_user_id, role="admin"))

    async def _seed_existing_member(email: str, password: str) -> None:
        async with metadata_session() as session:
            await session.execute(
                text(
                    "INSERT INTO users (id, email, display_name, hashed_password)"
                    " VALUES (:id, :email, :display_name, :hashed_password)"
                ),
                {
                    "id": existing_user_id,
                    "email": email,
                    "display_name": "Existing Member",
                    "hashed_password": hash_password(password),
                },
            )
            await session.execute(
                text(
                    "INSERT INTO workspace_members (workspace_id, user_id, role)"
                    " VALUES (:workspace_id, :user_id, :role)"
                ),
                {
                    "workspace_id": workspace_id,
                    "user_id": existing_user_id,
                    "role": "viewer",
                },
            )
            await session.commit()

    run_db(_seed_existing_member("member@example.com", "correct-password"))

    try:
        client = TestClient(create_app())
        created = client.post(
            f"/api/workspaces/{workspace_id}/invitations",
            headers=_auth_headers(admin_user_id, workspace_id),
            json={
                "email": "member@example.com",
                "role": "member",
                "expires_in_days": 7,
            },
        )
        assert created.status_code == 201
        raw_token = parse_qs(urlparse(created.json()["invite_url"]).query)["token"][0]

        accepted = client.post(
            "/api/auth/invitations/accept",
            json={
                "token": raw_token,
                "existing_account": True,
                "password": "correct-password",
            },
        )

        assert accepted.status_code == 200
        accepted_body = accepted.json()
        assert accepted_body["capabilities_version"]
        del accepted_body["capabilities_version"]
        # The invitation's role ("member") never applies to an ALREADY active
        # membership — the existing "viewer" row is untouched, and the
        # session body must reflect the actual DB role, not the invite's.
        assert accepted_body == {
            "user_id": str(existing_user_id),
            "workspace_id": str(workspace_id),
            "workspace_name": "Acme Corp",
            "user_email": "member@example.com",
            "role": "viewer",
            "capabilities": _expected_capabilities("viewer"),
        }
        assert run_db(_count_users_by_email("member@example.com")) == 1
        assert run_db(_count_workspace_memberships(workspace_id, existing_user_id)) == 1

        membership = run_db(_fetch_workspace_membership(workspace_id, existing_user_id))
        assert membership is not None
        assert membership["role"] == "viewer"

        invitation = run_db(_fetch_invitation(workspace_id))
        assert invitation is not None
        assert invitation["accepted_at"] is not None
        assert invitation["revoked_at"] is None

        session_response = client.get("/api/auth/session")
        assert session_response.status_code == 200
        session_body = session_response.json()
        assert session_body["capabilities_version"]
        del session_body["capabilities_version"]
        assert session_body == {
            "user_id": str(existing_user_id),
            "workspace_id": str(workspace_id),
            "workspace_name": "Acme Corp",
            "user_email": "member@example.com",
            "role": "viewer",
            "capabilities": _expected_capabilities("viewer"),
        }
    finally:
        run_db(_cleanup_workspace(workspace_id, admin_user_id, existing_user_id))
        get_settings.cache_clear()


def test_invitation_lookup_reports_existing_account_state() -> None:
    workspace_id = uuid.uuid4()
    admin_user_id = uuid.uuid4()
    existing_user_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, admin_user_id, role="admin"))

    async def _seed_existing_user(email: str) -> None:
        async with metadata_session() as session:
            await session.execute(
                text(
                    "INSERT INTO users (id, email, display_name, hashed_password)"
                    " VALUES (:id, :email, :display_name, :hashed_password)"
                ),
                {
                    "id": existing_user_id,
                    "email": email,
                    "display_name": "Existing User",
                    "hashed_password": hash_password("correct-password"),
                },
            )
            await session.commit()

    run_db(_seed_existing_user("lookup@example.com"))

    try:
        client = TestClient(create_app())
        created = client.post(
            f"/api/workspaces/{workspace_id}/invitations",
            headers=_auth_headers(admin_user_id, workspace_id),
            json={
                "email": "lookup@example.com",
                "role": "member",
                "expires_in_days": 7,
            },
        )
        assert created.status_code == 201
        raw_token = parse_qs(urlparse(created.json()["invite_url"]).query)["token"][0]

        looked_up = client.get(f"/api/auth/invitations/accept?token={raw_token}")

        assert looked_up.status_code == 200
        assert looked_up.json() == {
            "workspace_id": str(workspace_id),
            "workspace_name": "Acme Corp",
            "email": "lookup@example.com",
            "role": "member",
            "expires_at": looked_up.json()["expires_at"],
            "account_exists": True,
        }
    finally:
        run_db(_cleanup_workspace(workspace_id, admin_user_id, existing_user_id))


def test_admin_can_revoke_pending_invitation() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))

    try:
        client = TestClient(create_app())
        created = client.post(
            f"/api/workspaces/{workspace_id}/invitations",
            headers=_auth_headers(user_id, workspace_id),
            json={
                "email": "revoke-me@example.com",
                "role": "member",
                "expires_in_days": 7,
            },
        )
        assert created.status_code == 201
        invitation_id = created.json()["id"]

        revoked = client.delete(
            f"/api/workspaces/{workspace_id}/invitations/{invitation_id}",
            headers=_auth_headers(user_id, workspace_id),
        )

        assert revoked.status_code == 204
        assert revoked.text == ""

        listed = client.get(
            f"/api/workspaces/{workspace_id}/invitations",
            headers=_auth_headers(user_id, workspace_id),
        )
        assert listed.status_code == 200
        assert listed.json() == []

        invitation = run_db(_fetch_invitation(workspace_id))
        assert invitation is not None
        assert invitation["revoked_at"] is not None

        entries = run_db(list_audit_log_for_workspace(workspace_id))
        assert [entry.event_type for entry in entries] == [
            "workspace.invitation_revoked",
            "workspace.invitation_created",
        ]
        assert entries[0].target_id == invitation_id
    finally:
        run_db(_cleanup_workspace(workspace_id, user_id))


def test_admin_can_list_pending_invitations() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))

    try:
        client = TestClient(create_app())
        first = {
            "email": "first@example.com",
            "role": "viewer",
            "expires_in_days": 14,
        }
        second = {
            "email": "second@example.com",
            "role": "member",
            "expires_in_days": 30,
        }

        assert client.post(
            f"/api/workspaces/{workspace_id}/invitations",
            headers=_auth_headers(user_id, workspace_id),
            json=first,
        ).status_code == 201
        assert client.post(
            f"/api/workspaces/{workspace_id}/invitations",
            headers=_auth_headers(user_id, workspace_id),
            json=second,
        ).status_code == 201

        response = client.get(
            f"/api/workspaces/{workspace_id}/invitations",
            headers=_auth_headers(user_id, workspace_id),
        )

        assert response.status_code == 200
        body = response.json()
        assert [invitation["email"] for invitation in body] == [
            "second@example.com",
            "first@example.com",
        ]
        assert [invitation["role"] for invitation in body] == [
            "member",
            "viewer",
        ]
        assert all(invitation["id"] for invitation in body)
        assert all(invitation["created_at"] for invitation in body)
        assert all(invitation["expires_at"] for invitation in body)
        assert all("invite_url" not in invitation for invitation in body)
    finally:
        run_db(_cleanup_workspace(workspace_id, user_id))
