"""UX-004 — authenticated invitation acceptance and multi-Workspace switching.

These tests cover the API, storage and session behavior.

Three new surfaces, all under `/api/auth`:

- `GET /memberships` — every Workspace the signed-in User actually belongs
  to, with role and an `is_current` flag. A direct query
  (`storage.workspaces.list_memberships_for_user`), not a reuse of
  `SessionContext.other_memberships` — see that function's docstring for
  why (it deliberately excludes the current Workspace; this endpoint's
  contract does not).
- `POST /switch-workspace` — revalidates membership in the target Workspace
  server-side via the SAME `resolve_session_context` resolver `/session`
  uses, rotates the signed cookie, and returns the identical
  `SessionResponse` shape. A rejected switch (non-member/revoked/gone
  Workspace) must NOT clear the caller's existing, still-valid cookie —
  that is `WorkspaceSwitchDenied`'s entire reason to exist as a type
  distinct from `SessionInvalidError`.
- `POST /invitations/accept-authenticated` — derives identity from the
  session (never the request body), verifies the invitation's normalized
  email matches, and converges on the exact same atomic storage command
  (`storage.invitations._accept_invitation_atomic`) the signed-out paths
  use.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable
from http.cookies import SimpleCookie
from urllib.parse import parse_qs, urlparse

import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.api.app import create_app
from backend.auth.session_cookie import (
    SessionData,
    decode_session_cookie,
    encode_session_cookie,
)
from backend.models.schema import (
    audit_log_entries_table,
    invitations_table,
    workspace_members_table,
)
from backend.permissions.resolver import Capability, Role, has_capability
from backend.shared.config import get_settings
from backend.shared.db import get_engine, metadata_session
from backend.storage.invitations import (
    AcceptedInvitation,
    accept_for_authenticated_user,
)

TEST_SESSION_SECRET = "test-session-secret-ux-004"


def run_db[T](awaitable: Awaitable[T]) -> T:
    async def runner() -> T:
        get_engine.cache_clear()
        try:
            return await awaitable
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    return asyncio.run(runner())


def _expected_capabilities(role: str) -> list[str]:
    return sorted(
        capability.value
        for capability in Capability
        if has_capability(Role(role), capability)
    )


def _auth_headers(user_id: uuid.UUID, workspace_id: uuid.UUID) -> dict[str, str]:
    return {
        "x-workspace-id": str(workspace_id),
        "x-user-id": str(user_id),
    }


async def _insert_workspace(workspace_id: uuid.UUID, *, name: str) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, :name, :slug, 'internal')"
            ),
            {"id": workspace_id, "name": name, "slug": f"ws-{workspace_id.hex[:10]}"},
        )
        await session.commit()


async def _insert_user(user_id: uuid.UUID, *, email: str) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Test User', 'x')"
            ),
            {"id": user_id, "email": email},
        )
        await session.commit()


async def _insert_membership(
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
            {"workspace_id": workspace_id, "user_id": user_id, "role": role},
        )
        await session.commit()


async def _delete_membership(workspace_id: uuid.UUID, user_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            sa.delete(workspace_members_table).where(
                workspace_members_table.c.workspace_id == workspace_id,
                workspace_members_table.c.user_id == user_id,
            )
        )
        await session.commit()


async def _count_memberships(workspace_id: uuid.UUID, user_id: uuid.UUID) -> int:
    async with metadata_session() as session:
        row = await session.execute(
            sa.select(sa.func.count()).where(
                workspace_members_table.c.workspace_id == workspace_id,
                workspace_members_table.c.user_id == user_id,
            )
        )
        return int(row.scalar_one())


async def _fetch_invitation_state(invitation_id: uuid.UUID) -> dict[str, object]:
    async with metadata_session() as session:
        row = await session.execute(
            sa.select(
                invitations_table.c.accepted_at,
                invitations_table.c.revoked_at,
            ).where(invitations_table.c.id == invitation_id)
        )
        return dict(row.mappings().one())


async def _fetch_acceptance_audit_entries(
    invitation_id: uuid.UUID,
) -> list[dict[str, object]]:
    # `target_type`/`target_id` alone are not unique to acceptance — the
    # `workspace.invitation_created` audit row from the same invitation
    # shares both, so filter by `event_type` too.
    async with metadata_session() as session:
        rows = await session.execute(
            sa.select(
                audit_log_entries_table.c.actor_user_id,
                audit_log_entries_table.c.event_type,
                audit_log_entries_table.c.payload,
            ).where(
                audit_log_entries_table.c.target_type == "invitation",
                audit_log_entries_table.c.target_id == str(invitation_id),
                audit_log_entries_table.c.event_type == "workspace.invitation_accepted",
            )
        )
        return [dict(r) for r in rows.mappings().all()]


async def _cleanup(
    *, workspace_ids: list[uuid.UUID], user_ids: list[uuid.UUID]
) -> None:
    async with metadata_session() as session:
        for workspace_id in workspace_ids:
            await session.execute(
                text("DELETE FROM audit_log_entries WHERE workspace_id = :id"),
                {"id": workspace_id},
            )
            await session.execute(
                text("DELETE FROM invitations WHERE workspace_id = :id"),
                {"id": workspace_id},
            )
            await session.execute(
                text("DELETE FROM workspace_members WHERE workspace_id = :id"),
                {"id": workspace_id},
            )
        for user_id in user_ids:
            await session.execute(
                text("DELETE FROM users WHERE id = :id"),
                {"id": user_id},
            )
        for workspace_id in workspace_ids:
            await session.execute(
                text("DELETE FROM workspaces WHERE id = :id"),
                {"id": workspace_id},
            )
        await session.commit()


def _create_invitation(
    client: TestClient,
    workspace_id: uuid.UUID,
    admin_id: uuid.UUID,
    *,
    email: str,
    role: str = "member",
) -> tuple[uuid.UUID, str]:
    created = client.post(
        f"/api/workspaces/{workspace_id}/invitations",
        headers=_auth_headers(admin_id, workspace_id),
        json={"email": email, "role": role, "expires_in_days": 7},
    )
    assert created.status_code == 201, created.text
    raw_token = parse_qs(urlparse(created.json()["invite_url"]).query)["token"][0]
    return uuid.UUID(created.json()["id"]), raw_token


# ---------------------------------------------------------------------------
# Authenticated acceptance
# ---------------------------------------------------------------------------


def test_authenticated_matching_user_accepts_and_becomes_active() -> None:
    workspace_a = uuid.uuid4()
    workspace_b = uuid.uuid4()
    admin_b = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_insert_workspace(workspace_a, name="Home Co"))
    run_db(_insert_workspace(workspace_b, name="Target Co"))
    run_db(_insert_user(admin_b, email="admin-b@example.com"))
    run_db(_insert_user(user_id, email="shared-user@example.com"))
    run_db(_insert_membership(workspace_a, user_id, role="admin"))
    run_db(_insert_membership(workspace_b, admin_b, role="admin"))

    try:
        client = TestClient(create_app())
        invitation_id, raw_token = _create_invitation(
            client, workspace_b, admin_b, email="shared-user@example.com", role="member"
        )

        response = client.post(
            "/api/auth/invitations/accept-authenticated",
            headers=_auth_headers(user_id, workspace_a),
            json={"token": raw_token},
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["capabilities_version"]
        del body["capabilities_version"]
        assert body == {
            "user_id": str(user_id),
            "workspace_id": str(workspace_b),
            "workspace_name": "Target Co",
            "user_email": "shared-user@example.com",
            "role": "member",
            "capabilities": _expected_capabilities("member"),
        }
        assert "etchbi_session=" in response.headers["set-cookie"]

        assert run_db(_count_memberships(workspace_b, user_id)) == 1
        invitation_state = run_db(_fetch_invitation_state(invitation_id))
        assert invitation_state["accepted_at"] is not None
        assert invitation_state["revoked_at"] is None

        entries = run_db(_fetch_acceptance_audit_entries(invitation_id))
        assert len(entries) == 1
        assert entries[0]["actor_user_id"] == user_id
        assert entries[0]["event_type"] == "workspace.invitation_accepted"
        # Non-disclosure: never place the raw invitation token in an audit
        # payload (UX-004 item 7 / the mirrored `test_pins_api.py` idiom).
        assert raw_token not in str(entries[0]["payload"])
        assert raw_token not in str(response.content)
    finally:
        run_db(
            _cleanup(
                workspace_ids=[workspace_a, workspace_b],
                user_ids=[admin_b, user_id],
            )
        )


def test_authenticated_mismatched_email_cannot_consume_invitation() -> None:
    workspace_a = uuid.uuid4()
    workspace_b = uuid.uuid4()
    admin_b = uuid.uuid4()
    signed_in_user = uuid.uuid4()
    run_db(_insert_workspace(workspace_a, name="Home Co"))
    run_db(_insert_workspace(workspace_b, name="Target Co"))
    run_db(_insert_user(admin_b, email="admin-b2@example.com"))
    run_db(_insert_user(signed_in_user, email="wrong-person@example.com"))
    run_db(_insert_membership(workspace_a, signed_in_user, role="admin"))
    run_db(_insert_membership(workspace_b, admin_b, role="admin"))

    try:
        client = TestClient(create_app())
        invitation_id, raw_token = _create_invitation(
            client, workspace_b, admin_b, email="intended-recipient@example.com"
        )

        response = client.post(
            "/api/auth/invitations/accept-authenticated",
            headers=_auth_headers(signed_in_user, workspace_a),
            json={"token": raw_token},
        )

        assert response.status_code == 403
        assert response.json()["code"] == "InvitationEmailMismatch"

        assert run_db(_count_memberships(workspace_b, signed_in_user)) == 0
        invitation_state = run_db(_fetch_invitation_state(invitation_id))
        assert invitation_state["accepted_at"] is None
    finally:
        run_db(
            _cleanup(
                workspace_ids=[workspace_a, workspace_b],
                user_ids=[admin_b, signed_in_user],
            )
        )


def test_authenticated_acceptance_rejects_already_member_of_target_workspace() -> None:
    workspace_a = uuid.uuid4()
    workspace_b = uuid.uuid4()
    admin_b = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_insert_workspace(workspace_a, name="Home Co"))
    run_db(_insert_workspace(workspace_b, name="Target Co"))
    run_db(_insert_user(admin_b, email="admin-b3@example.com"))
    run_db(_insert_user(user_id, email="already-member@example.com"))
    run_db(_insert_membership(workspace_a, user_id, role="admin"))
    run_db(_insert_membership(workspace_b, admin_b, role="admin"))
    # Already a member of B through some other path (e.g. added directly).
    run_db(_insert_membership(workspace_b, user_id, role="viewer"))

    try:
        client = TestClient(create_app())
        invitation_id, raw_token = _create_invitation(
            client, workspace_b, admin_b, email="already-member@example.com"
        )

        response = client.post(
            "/api/auth/invitations/accept-authenticated",
            headers=_auth_headers(user_id, workspace_a),
            json={"token": raw_token},
        )

        assert response.status_code == 409
        assert response.json()["code"] == "InvitationAlreadyMember"

        # The pre-existing "viewer" membership is untouched, not overwritten
        # with the invitation's "member" role.
        assert run_db(_count_memberships(workspace_b, user_id)) == 1
        invitation_state = run_db(_fetch_invitation_state(invitation_id))
        assert invitation_state["accepted_at"] is None
    finally:
        run_db(
            _cleanup(
                workspace_ids=[workspace_a, workspace_b],
                user_ids=[admin_b, user_id],
            )
        )


def test_repeated_authenticated_acceptance_is_idempotent() -> None:
    workspace_a = uuid.uuid4()
    workspace_b = uuid.uuid4()
    admin_b = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_insert_workspace(workspace_a, name="Home Co"))
    run_db(_insert_workspace(workspace_b, name="Target Co"))
    run_db(_insert_user(admin_b, email="admin-b4@example.com"))
    run_db(_insert_user(user_id, email="retry-user@example.com"))
    run_db(_insert_membership(workspace_a, user_id, role="admin"))
    run_db(_insert_membership(workspace_b, admin_b, role="admin"))

    try:
        client = TestClient(create_app())
        invitation_id, raw_token = _create_invitation(
            client, workspace_b, admin_b, email="retry-user@example.com"
        )

        first = client.post(
            "/api/auth/invitations/accept-authenticated",
            headers=_auth_headers(user_id, workspace_a),
            json={"token": raw_token},
        )
        assert first.status_code == 200

        second = client.post(
            "/api/auth/invitations/accept-authenticated",
            headers=_auth_headers(user_id, workspace_a),
            json={"token": raw_token},
        )
        assert second.status_code == 200
        second_body = second.json()
        del second_body["capabilities_version"]
        first_body = first.json()
        del first_body["capabilities_version"]
        assert second_body == first_body

        assert run_db(_count_memberships(workspace_b, user_id)) == 1
        entries = run_db(_fetch_acceptance_audit_entries(invitation_id))
        assert len(entries) == 1
    finally:
        run_db(
            _cleanup(
                workspace_ids=[workspace_a, workspace_b],
                user_ids=[admin_b, user_id],
            )
        )


def test_concurrent_authenticated_acceptance_produces_exactly_one_membership() -> None:
    """The FOR UPDATE lock on the invitation row is what makes this safe:
    the second concurrent call blocks until the first commits, then takes
    the idempotent-replay branch rather than racing a second INSERT."""
    workspace_a = uuid.uuid4()
    workspace_b = uuid.uuid4()
    admin_b = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_insert_workspace(workspace_a, name="Home Co"))
    run_db(_insert_workspace(workspace_b, name="Target Co"))
    run_db(_insert_user(admin_b, email="admin-b5@example.com"))
    run_db(_insert_user(user_id, email="concurrent-user@example.com"))
    run_db(_insert_membership(workspace_a, user_id, role="admin"))
    run_db(_insert_membership(workspace_b, admin_b, role="admin"))

    try:
        client = TestClient(create_app())
        invitation_id, raw_token = _create_invitation(
            client, workspace_b, admin_b, email="concurrent-user@example.com"
        )

        async def _race() -> tuple[AcceptedInvitation, AcceptedInvitation]:
            get_engine.cache_clear()
            try:
                return await asyncio.gather(
                    accept_for_authenticated_user(
                        raw_token,
                        user_id=user_id,
                        user_email="concurrent-user@example.com",
                    ),
                    accept_for_authenticated_user(
                        raw_token,
                        user_id=user_id,
                        user_email="concurrent-user@example.com",
                    ),
                )
            finally:
                await get_engine().dispose()
                get_engine.cache_clear()

        first, second = asyncio.run(_race())
        assert first.workspace_id == workspace_b
        assert second.workspace_id == workspace_b

        assert run_db(_count_memberships(workspace_b, user_id)) == 1
        entries = run_db(_fetch_acceptance_audit_entries(invitation_id))
        assert len(entries) == 1
    finally:
        run_db(
            _cleanup(
                workspace_ids=[workspace_a, workspace_b],
                user_ids=[admin_b, user_id],
            )
        )


# ---------------------------------------------------------------------------
# Membership list
# ---------------------------------------------------------------------------


def test_membership_list_returns_only_actual_memberships_with_current_flag() -> None:
    workspace_a = uuid.uuid4()
    workspace_b = uuid.uuid4()
    workspace_c = uuid.uuid4()  # user is NOT a member here.
    user_id = uuid.uuid4()
    other_user = uuid.uuid4()
    run_db(_insert_workspace(workspace_a, name="Alpha Co"))
    run_db(_insert_workspace(workspace_b, name="Beta Co"))
    run_db(_insert_workspace(workspace_c, name="Gamma Co"))
    run_db(_insert_user(user_id, email="multi-member@example.com"))
    run_db(_insert_user(other_user, email="other@example.com"))
    run_db(_insert_membership(workspace_a, user_id, role="admin"))
    run_db(_insert_membership(workspace_b, user_id, role="viewer"))
    run_db(_insert_membership(workspace_c, other_user, role="admin"))

    try:
        client = TestClient(create_app())
        response = client.get(
            "/api/auth/memberships",
            headers=_auth_headers(user_id, workspace_a),
        )

        assert response.status_code == 200
        body = sorted(response.json(), key=lambda m: m["workspace_name"])
        assert body == [
            {
                "workspace_id": str(workspace_a),
                "workspace_name": "Alpha Co",
                "role": "admin",
                "is_current": True,
            },
            {
                "workspace_id": str(workspace_b),
                "workspace_name": "Beta Co",
                "role": "viewer",
                "is_current": False,
            },
        ]
    finally:
        run_db(
            _cleanup(
                workspace_ids=[workspace_a, workspace_b, workspace_c],
                user_ids=[user_id, other_user],
            )
        )


# ---------------------------------------------------------------------------
# Switch
# ---------------------------------------------------------------------------


def test_switch_moves_active_workspace_and_returns_session_shape() -> None:
    workspace_a = uuid.uuid4()
    workspace_b = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_insert_workspace(workspace_a, name="Alpha Co"))
    run_db(_insert_workspace(workspace_b, name="Beta Co"))
    run_db(_insert_user(user_id, email="switcher@example.com"))
    run_db(_insert_membership(workspace_a, user_id, role="admin"))
    run_db(_insert_membership(workspace_b, user_id, role="viewer"))

    try:
        client = TestClient(create_app())
        response = client.post(
            "/api/auth/switch-workspace",
            headers=_auth_headers(user_id, workspace_a),
            json={"workspace_id": str(workspace_b)},
        )

        assert response.status_code == 200
        body = response.json()
        del body["capabilities_version"]
        assert body == {
            "user_id": str(user_id),
            "workspace_id": str(workspace_b),
            "workspace_name": "Beta Co",
            "user_email": "switcher@example.com",
            "role": "viewer",
            "capabilities": _expected_capabilities("viewer"),
        }
        assert "etchbi_session=" in response.headers["set-cookie"]
    finally:
        run_db(_cleanup(workspace_ids=[workspace_a, workspace_b], user_ids=[user_id]))


def test_production_spoofed_headers_cannot_mint_switch_cookie(monkeypatch) -> None:
    monkeypatch.setenv("ETCHBI_ENVIRONMENT", "production")
    monkeypatch.setenv("ETCHBI_SESSION_SECRET", "production-test-session-secret")
    monkeypatch.setenv("KMS_MASTER_KEY", "f" * 64)
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()

    target_workspace = uuid.uuid4()
    victim_user = uuid.uuid4()
    run_db(_insert_workspace(target_workspace, name="Victim Co"))
    run_db(_insert_user(victim_user, email="victim@example.com"))
    run_db(_insert_membership(target_workspace, victim_user, role="admin"))

    try:
        client = TestClient(create_app())
        response = client.post(
            "/api/auth/switch-workspace",
            headers=_auth_headers(victim_user, uuid.uuid4()),
            json={"workspace_id": str(target_workspace)},
        )

        assert response.status_code == 401
        assert response.json()["code"] == "session_invalid"
        deleted_cookie = SimpleCookie()
        deleted_cookie.load(response.headers.get("set-cookie", ""))
        session_cookie = deleted_cookie["etchbi_session"]
        assert session_cookie.value == ""
        assert session_cookie["max-age"] == "0"
        assert client.cookies.get("etchbi_session") is None
    finally:
        run_db(_cleanup(workspace_ids=[target_workspace], user_ids=[victim_user]))
        get_settings.cache_clear()


def test_switch_rejects_non_member_workspace_with_stable_code() -> None:
    workspace_a = uuid.uuid4()
    workspace_other = uuid.uuid4()
    other_admin = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_insert_workspace(workspace_a, name="Alpha Co"))
    run_db(_insert_workspace(workspace_other, name="Not Mine Co"))
    run_db(_insert_user(other_admin, email="not-mine-admin@example.com"))
    run_db(_insert_user(user_id, email="no-access@example.com"))
    run_db(_insert_membership(workspace_a, user_id, role="admin"))
    run_db(_insert_membership(workspace_other, other_admin, role="admin"))

    try:
        client = TestClient(create_app())
        response = client.post(
            "/api/auth/switch-workspace",
            headers=_auth_headers(user_id, workspace_a),
            json={"workspace_id": str(workspace_other)},
        )

        assert response.status_code == 403
        assert response.json()["code"] == "membership_revoked"

        # The caller's own, still-valid session was NOT torn down by the
        # rejected switch attempt.
        still_valid = client.get(
            "/api/auth/session",
            headers=_auth_headers(user_id, workspace_a),
        )
        assert still_valid.status_code == 200
        assert still_valid.json()["workspace_id"] == str(workspace_a)
    finally:
        run_db(
            _cleanup(
                workspace_ids=[workspace_a, workspace_other],
                user_ids=[other_admin, user_id],
            )
        )


def test_switch_rejects_revoked_membership_with_stable_code() -> None:
    workspace_a = uuid.uuid4()
    workspace_b = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_insert_workspace(workspace_a, name="Alpha Co"))
    run_db(_insert_workspace(workspace_b, name="Beta Co"))
    run_db(_insert_user(user_id, email="revoked-switcher@example.com"))
    run_db(_insert_membership(workspace_a, user_id, role="admin"))
    run_db(_insert_membership(workspace_b, user_id, role="viewer"))
    run_db(_delete_membership(workspace_b, user_id))

    try:
        client = TestClient(create_app())
        response = client.post(
            "/api/auth/switch-workspace",
            headers=_auth_headers(user_id, workspace_a),
            json={"workspace_id": str(workspace_b)},
        )

        assert response.status_code == 403
        assert response.json()["code"] == "membership_revoked"
    finally:
        run_db(_cleanup(workspace_ids=[workspace_a, workspace_b], user_ids=[user_id]))


def test_switch_rejects_workspace_that_does_not_exist_with_stable_code() -> None:
    workspace_a = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_insert_workspace(workspace_a, name="Alpha Co"))
    run_db(_insert_user(user_id, email="lonely-switcher@example.com"))
    run_db(_insert_membership(workspace_a, user_id, role="admin"))

    try:
        client = TestClient(create_app())
        response = client.post(
            "/api/auth/switch-workspace",
            headers=_auth_headers(user_id, workspace_a),
            json={"workspace_id": str(uuid.uuid4())},
        )

        assert response.status_code == 404
        assert response.json()["code"] == "workspace_unavailable"
    finally:
        run_db(_cleanup(workspace_ids=[workspace_a], user_ids=[user_id]))


def test_switch_rejects_malformed_workspace_id() -> None:
    workspace_a = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_insert_workspace(workspace_a, name="Alpha Co"))
    run_db(_insert_user(user_id, email="malformed-switcher@example.com"))
    run_db(_insert_membership(workspace_a, user_id, role="admin"))

    try:
        client = TestClient(create_app())
        response = client.post(
            "/api/auth/switch-workspace",
            headers=_auth_headers(user_id, workspace_a),
            json={"workspace_id": "not-a-uuid"},
        )

        assert response.status_code == 422
    finally:
        run_db(_cleanup(workspace_ids=[workspace_a], user_ids=[user_id]))


def test_switch_rotates_cookie_and_old_cookie_cannot_authorize_new_workspace(
    monkeypatch,
) -> None:
    """Prove rotation, not assume it: capture the raw cookie strings before
    and after switching, decode both, and use each cookie value directly
    against `require_workspace_scope`-guarded routes for BOTH Workspaces."""
    monkeypatch.setenv("ETCHBI_SESSION_SECRET", TEST_SESSION_SECRET)
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()

    workspace_a = uuid.uuid4()
    workspace_b = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_insert_workspace(workspace_a, name="Alpha Co"))
    run_db(_insert_workspace(workspace_b, name="Beta Co"))
    run_db(_insert_user(user_id, email="rotator@example.com"))
    run_db(_insert_membership(workspace_a, user_id, role="admin"))
    run_db(_insert_membership(workspace_b, user_id, role="viewer"))

    try:
        client = TestClient(create_app())
        old_cookie = encode_session_cookie(
            SessionData(user_id=user_id, workspace_id=workspace_a),
            secret=TEST_SESSION_SECRET,
        )
        client.cookies.set("etchbi_session", old_cookie)

        switch_response = client.post(
            "/api/auth/switch-workspace",
            json={"workspace_id": str(workspace_b)},
        )
        assert switch_response.status_code == 200
        # Parsed directly from the Set-Cookie header rather than the
        # client's cookie jar: the jar can hold two same-named entries with
        # differing domain/path attributes (one from our explicit `.set()`,
        # one from the server's Set-Cookie), which raises `CookieConflict`
        # on `.get()`. The raw header is unambiguous.
        set_cookie_header = switch_response.headers["set-cookie"]
        new_cookie = set_cookie_header.split("etchbi_session=", 1)[1].split(";", 1)[0]

        # 1. Genuine rotation: the cookie value actually changed.
        assert new_cookie is not None
        assert new_cookie != old_cookie

        # 2. Each decodes to what it claims.
        old_decoded = decode_session_cookie(old_cookie, secret=TEST_SESSION_SECRET)
        new_decoded = decode_session_cookie(new_cookie, secret=TEST_SESSION_SECRET)
        assert old_decoded.workspace_id == workspace_a
        assert new_decoded.workspace_id == workspace_b
        assert old_decoded.user_id == user_id
        assert new_decoded.user_id == user_id
        assert old_decoded.issued_at == new_decoded.issued_at
        assert old_decoded.session_id == new_decoded.session_id

        # 3. The OLD cookie cannot authorize the NEW Workspace B.
        old_cookie_client = TestClient(create_app())
        old_cookie_client.cookies.set("etchbi_session", old_cookie)
        rejected = old_cookie_client.get(f"/api/workspaces/{workspace_b}/me")
        assert rejected.status_code == 403

        # 4. The NEW cookie cannot authorize the (now previous) Workspace A.
        new_cookie_client = TestClient(create_app())
        new_cookie_client.cookies.set("etchbi_session", new_cookie)
        rejected_reverse = new_cookie_client.get(f"/api/workspaces/{workspace_a}/me")
        assert rejected_reverse.status_code == 403

        # 5. Each cookie DOES still authorize the Workspace it actually
        #    names — rotation is "which Workspace is active now", not a
        #    revocation of the untouched membership in A.
        old_cookie_still_works = old_cookie_client.get(
            f"/api/workspaces/{workspace_a}/me"
        )
        assert old_cookie_still_works.status_code == 200
        new_cookie_works = new_cookie_client.get(f"/api/workspaces/{workspace_b}/me")
        assert new_cookie_works.status_code == 200

        # Sign-out in B covers the same browser's earlier view of A.
        assert new_cookie_client.post("/api/auth/logout").status_code == 204
        ended = old_cookie_client.post(
            "/api/auth/switch-workspace", json={"workspace_id": str(workspace_b)}
        )
        assert ended.status_code == 401
        assert ended.json()["code"] == "session_invalid"
    finally:
        run_db(_cleanup(workspace_ids=[workspace_a, workspace_b], user_ids=[user_id]))
        get_settings.cache_clear()
