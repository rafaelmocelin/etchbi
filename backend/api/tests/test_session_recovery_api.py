"""UX-016 — revalidate membership and recover revoked sessions.

The defect: the signed cookie carries User/Workspace ids, `AuthContextMiddleware`
trusts them as an identity claim, and `GET /api/auth/session` checked only that
the User row still existed — never that the User still had an ACTIVE membership
in the signed Workspace. A revoked member kept a working-looking session and
only discovered revocation through scattered 403s from individual endpoints.

The fix is one resolver, `backend.auth.session_context.resolve_session_context`,
used by both `GET /api/auth/session` and the new `require_active_session`
FastAPI dependency (`backend.api.middleware.auth`), so the two call sites can
never independently disagree about what a valid session is. Failures carry a
machine-readable `code` (`session_invalid` / `membership_revoked` /
`workspace_unavailable`) at 401 — deliberately distinct from this codebase's
capability-denial 403 (`PermissionDenied`) and its resource non-enumeration 404
convention; see `backend.shared.errors.SessionInvalidError` for the reasoning.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.api.app import create_app
from backend.auth.passwords import hash_password
from backend.auth.session_cookie import SessionData, encode_session_cookie
from backend.models.schema import workspace_members_table
from backend.shared.config import get_settings
from backend.shared.db import get_engine, metadata_session
from backend.storage.audit_log import list_for_workspace


def run_db[T](awaitable: Awaitable[T]) -> T:
    async def runner() -> T:
        get_engine.cache_clear()
        try:
            return await awaitable
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    return asyncio.run(runner())


def _auth_headers(user_id: uuid.UUID, workspace_id: uuid.UUID) -> dict[str, str]:
    return {
        "x-workspace-id": str(workspace_id),
        "x-user-id": str(user_id),
    }


async def _insert_workspace(
    workspace_id: uuid.UUID,
    *,
    name: str = "Acme Corp",
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, :name, :slug, 'internal')"
            ),
            {"id": workspace_id, "name": name, "slug": f"ws-{workspace_id.hex[:8]}"},
        )
        await session.commit()


async def _insert_user(
    user_id: uuid.UUID,
    *,
    email: str,
    password: str = "x",
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Test User', :hashed_password)"
            ),
            {
                "id": user_id,
                "email": email,
                "hashed_password": hash_password(password),
            },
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


# ---------------------------------------------------------------------------
# The core defect: revoked membership fails /session and a protected call,
# with a typed code, and performs no mutation — for Admin, Member, and Viewer.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("role", ["admin", "member", "viewer"])
def test_revoked_membership_fails_session_and_protected_call_with_typed_code(
    role: str,
) -> None:
    workspace_id = uuid.uuid4()
    acting_admin_id = uuid.uuid4()
    revoked_user_id = uuid.uuid4()
    run_db(_insert_workspace(workspace_id))
    run_db(_insert_user(acting_admin_id, email="acting-admin@acme.com"))
    run_db(_insert_user(revoked_user_id, email=f"revoked-{role}@acme.com"))
    run_db(_insert_membership(workspace_id, acting_admin_id, role="admin"))
    run_db(_insert_membership(workspace_id, revoked_user_id, role=role))

    try:
        client = TestClient(create_app())

        # Before revocation: both /session and a protected call succeed.
        before_session = client.get(
            "/api/auth/session",
            headers=_auth_headers(revoked_user_id, workspace_id),
        )
        assert before_session.status_code == 200
        before_me = client.get(
            f"/api/workspaces/{workspace_id}/me",
            headers=_auth_headers(revoked_user_id, workspace_id),
        )
        assert before_me.status_code == 200

        # Revoke.
        revoke_response = client.delete(
            f"/api/workspaces/{workspace_id}/members/{revoked_user_id}",
            headers=_auth_headers(acting_admin_id, workspace_id),
        )
        assert revoke_response.status_code == 204

        # After: /session fails with the typed code.
        after_session = client.get(
            "/api/auth/session",
            headers=_auth_headers(revoked_user_id, workspace_id),
        )
        assert after_session.status_code == 401
        assert after_session.json()["code"] == "membership_revoked"

        # After: a protected call fails with the same typed code.
        after_me = client.get(
            f"/api/workspaces/{workspace_id}/me",
            headers=_auth_headers(revoked_user_id, workspace_id),
        )
        assert after_me.status_code == 401
        assert after_me.json()["code"] == "membership_revoked"

        # No protected mutation occurs: a PATCH attempt as the revoked user
        # is rejected, and the workspace's tagging is untouched.
        mutation_attempt = client.patch(
            f"/api/workspaces/{workspace_id}",
            headers=_auth_headers(revoked_user_id, workspace_id),
            json={"tagging": "external"},
        )
        assert mutation_attempt.status_code == 401
        assert mutation_attempt.json()["code"] == "membership_revoked"

        async def _fetch_tagging() -> str | None:
            async with metadata_session() as session:
                row = await session.execute(
                    text("SELECT tagging FROM workspaces WHERE id = :id"),
                    {"id": workspace_id},
                )
                return row.scalar_one_or_none()

        assert run_db(_fetch_tagging()) == "internal"
    finally:
        run_db(
            _cleanup(
                workspace_ids=[workspace_id],
                user_ids=[acting_admin_id, revoked_user_id],
            )
        )


# ---------------------------------------------------------------------------
# Role downgrade takes effect on the next request, with no re-login.
# ---------------------------------------------------------------------------


def test_role_downgrade_reflected_on_next_request_without_relogin() -> None:
    workspace_id = uuid.uuid4()
    acting_admin_id = uuid.uuid4()
    downgraded_user_id = uuid.uuid4()
    run_db(_insert_workspace(workspace_id))
    run_db(_insert_user(acting_admin_id, email="acting-admin-2@acme.com"))
    run_db(_insert_user(downgraded_user_id, email="downgraded@acme.com"))
    run_db(_insert_membership(workspace_id, acting_admin_id, role="admin"))
    run_db(_insert_membership(workspace_id, downgraded_user_id, role="admin"))

    try:
        client = TestClient(create_app())

        before = client.get(
            f"/api/workspaces/{workspace_id}/settings",
            headers=_auth_headers(downgraded_user_id, workspace_id),
        )
        assert before.status_code == 200

        downgrade = client.patch(
            f"/api/workspaces/{workspace_id}/members/{downgraded_user_id}",
            headers=_auth_headers(acting_admin_id, workspace_id),
            json={"role": "viewer"},
        )
        assert downgrade.status_code == 200

        after = client.get(
            f"/api/workspaces/{workspace_id}/settings",
            headers=_auth_headers(downgraded_user_id, workspace_id),
        )
        assert after.status_code == 403
        assert after.json() == {
            "code": "PermissionDenied",
            "detail": "Missing capability: manage_workspace",
        }
    finally:
        run_db(
            _cleanup(
                workspace_ids=[workspace_id],
                user_ids=[acting_admin_id, downgraded_user_id],
            )
        )


# ---------------------------------------------------------------------------
# Revoked from one Workspace, still a member of another: the response
# supplies the facts for a future chooser (UX-004), not just a dead end.
# ---------------------------------------------------------------------------


def test_revoked_from_one_workspace_still_member_of_another_is_distinguishable() -> (
    None
):
    revoked_workspace_id = uuid.uuid4()
    other_workspace_id = uuid.uuid4()
    acting_admin_id = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_insert_workspace(revoked_workspace_id, name="Acme Corp"))
    run_db(_insert_workspace(other_workspace_id, name="Other Corp"))
    run_db(_insert_user(acting_admin_id, email="acting-admin-3@acme.com"))
    run_db(_insert_user(user_id, email="multi-workspace@acme.com"))
    run_db(_insert_membership(revoked_workspace_id, acting_admin_id, role="admin"))
    run_db(_insert_membership(revoked_workspace_id, user_id, role="member"))
    run_db(_insert_membership(other_workspace_id, user_id, role="viewer"))

    try:
        client = TestClient(create_app())

        revoke_response = client.delete(
            f"/api/workspaces/{revoked_workspace_id}/members/{user_id}",
            headers=_auth_headers(acting_admin_id, revoked_workspace_id),
        )
        assert revoke_response.status_code == 204

        session_response = client.get(
            "/api/auth/session",
            headers=_auth_headers(user_id, revoked_workspace_id),
        )
        assert session_response.status_code == 401
        body = session_response.json()
        assert body["code"] == "membership_revoked"
        assert body["other_workspaces"] == [
            {
                "workspace_id": str(other_workspace_id),
                "workspace_name": "Other Corp",
                "role": "viewer",
            }
        ]
    finally:
        run_db(
            _cleanup(
                workspace_ids=[revoked_workspace_id, other_workspace_id],
                user_ids=[acting_admin_id, user_id],
            )
        )


def test_workspace_unavailable_reports_other_memberships_and_clears_the_cookie() -> (
    None
):
    """Pins today's behavior for the third, currently unreachable code.

    No production path deletes a `workspaces` row, so `workspace_unavailable`
    cannot fire in-product today — it exists for a stale or forged cookie
    naming a Workspace that is not there. It shipped with no coverage, which
    is worth closing precisely because the branch is invisible: the next
    person to add Workspace deletion will make it live.

    It also records a known sharp edge rather than leaving it undiscovered.
    The session cookie is Workspace-bound and the shared 401 handler clears
    it for EVERY invalidation code, so a user whose signed Workspace vanished
    is fully signed out even though they hold valid memberships elsewhere.
    The response carries `other_workspaces` so recovery can name them, but
    until UX-004 ships a switch endpoint that can rotate the cookie, the only
    route back is a full re-login. That is the accepted trade for not leaving
    a cookie alive that points at nothing.
    """
    missing_workspace_id = uuid.uuid4()
    other_workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_insert_workspace(other_workspace_id, name="Still A Member"))
    run_db(_insert_user(user_id, email="orphaned-workspace@acme.com"))
    run_db(_insert_membership(other_workspace_id, user_id, role="member"))

    try:
        response = TestClient(create_app()).get(
            "/api/auth/session",
            headers=_auth_headers(user_id, missing_workspace_id),
        )

        assert response.status_code == 401
        body = response.json()
        assert body["code"] == "workspace_unavailable"
        assert body["other_workspaces"] == [
            {
                "workspace_id": str(other_workspace_id),
                "workspace_name": "Still A Member",
                "role": "member",
            }
        ]
        # Signed out entirely despite a valid membership elsewhere — the
        # documented trade-off above, asserted so a future change to it is
        # a deliberate decision rather than an accident.
        assert "session" in response.headers.get("set-cookie", "")
    finally:
        run_db(
            _cleanup(
                workspace_ids=[other_workspace_id],
                user_ids=[user_id],
            )
        )


# ---------------------------------------------------------------------------
# Terminal invalidation clears the cookie so it cannot be replayed.
# ---------------------------------------------------------------------------


def test_terminal_invalidation_clears_the_session_cookie(monkeypatch) -> None:
    workspace_id = uuid.uuid4()
    acting_admin_id = uuid.uuid4()
    revoked_user_id = uuid.uuid4()
    monkeypatch.setenv("ETCHBI_SESSION_SECRET", "test-session-secret")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()
    run_db(_insert_workspace(workspace_id))
    run_db(_insert_user(acting_admin_id, email="acting-admin-4@acme.com"))
    run_db(_insert_user(revoked_user_id, email="cookie-revoked@acme.com"))
    run_db(_insert_membership(workspace_id, acting_admin_id, role="admin"))
    run_db(_insert_membership(workspace_id, revoked_user_id, role="member"))

    try:
        client = TestClient(create_app())
        cookie = encode_session_cookie(
            SessionData(user_id=revoked_user_id, workspace_id=workspace_id),
            secret="test-session-secret",
        )
        client.cookies.set("etchbi_session", cookie)

        run_db(_delete_membership(workspace_id, revoked_user_id))

        response = client.get("/api/auth/session")
        assert response.status_code == 401
        assert response.json()["code"] == "membership_revoked"

        set_cookie = response.headers["set-cookie"]
        assert "etchbi_session=" in set_cookie
        assert "Max-Age=0" in set_cookie
    finally:
        run_db(
            _cleanup(
                workspace_ids=[workspace_id],
                user_ids=[acting_admin_id, revoked_user_id],
            )
        )
        get_settings.cache_clear()


# ---------------------------------------------------------------------------
# Public share routes must not be dragged into authenticated recovery.
# ---------------------------------------------------------------------------


def test_public_share_route_ignores_an_invalid_session_cookie(monkeypatch) -> None:
    """A revoked user's cookie riding along on a public-share request must
    never surface `membership_revoked` (or any session-recovery response) on
    that route — `AuthContextMiddleware` never even extracts an identity for
    `/api/public/dashboards/...` (see `_is_public_dashboard_path`), so this
    router has zero code paths that call `resolve_session_context`. The same
    cookie, replayed against a real protected route, still correctly fails.
    """
    workspace_id = uuid.uuid4()
    acting_admin_id = uuid.uuid4()
    revoked_user_id = uuid.uuid4()
    monkeypatch.setenv("ETCHBI_SESSION_SECRET", "test-session-secret")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()
    run_db(_insert_workspace(workspace_id))
    run_db(_insert_user(acting_admin_id, email="acting-admin-5@acme.com"))
    run_db(_insert_user(revoked_user_id, email="public-share-revoked@acme.com"))
    run_db(_insert_membership(workspace_id, acting_admin_id, role="admin"))
    run_db(_insert_membership(workspace_id, revoked_user_id, role="member"))
    run_db(_delete_membership(workspace_id, revoked_user_id))

    try:
        client = TestClient(create_app())
        cookie = encode_session_cookie(
            SessionData(user_id=revoked_user_id, workspace_id=workspace_id),
            secret="test-session-secret",
        )
        client.cookies.set("etchbi_session", cookie)

        # An arbitrary (non-existent) share token: the point is not whether
        # this particular dashboard exists, it's that the response is the
        # public router's own stable non-enumerating 404 — never our 401
        # session-invalidation shape — regardless of the attached cookie.
        public_response = client.get(
            f"/api/public/dashboards/{uuid.uuid4().hex}"
        )
        assert public_response.status_code == 404
        assert "code" not in public_response.json() or (
            public_response.json().get("code") != "membership_revoked"
        )

        # The same cookie, against a real protected route, still fails.
        protected_response = client.get(f"/api/workspaces/{workspace_id}/me")
        assert protected_response.status_code == 401
        assert protected_response.json()["code"] == "membership_revoked"
    finally:
        run_db(
            _cleanup(
                workspace_ids=[workspace_id],
                user_ids=[acting_admin_id, revoked_user_id],
            )
        )
        get_settings.cache_clear()


# ---------------------------------------------------------------------------
# The session-invalidation audit event never carries cookie/session material.
# ---------------------------------------------------------------------------


def test_session_invalidation_audit_event_excludes_cookie_and_session_material(
    monkeypatch,
) -> None:
    workspace_id = uuid.uuid4()
    acting_admin_id = uuid.uuid4()
    revoked_user_id = uuid.uuid4()
    monkeypatch.setenv("ETCHBI_SESSION_SECRET", "test-session-secret")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()
    run_db(_insert_workspace(workspace_id))
    run_db(_insert_user(acting_admin_id, email="acting-admin-6@acme.com"))
    run_db(_insert_user(revoked_user_id, email="audited-revoked@acme.com"))
    run_db(_insert_membership(workspace_id, acting_admin_id, role="admin"))
    run_db(_insert_membership(workspace_id, revoked_user_id, role="member"))

    try:
        client = TestClient(create_app())
        cookie = encode_session_cookie(
            SessionData(user_id=revoked_user_id, workspace_id=workspace_id),
            secret="test-session-secret",
        )
        client.cookies.set("etchbi_session", cookie)

        run_db(_delete_membership(workspace_id, revoked_user_id))

        response = client.get("/api/auth/session")
        assert response.status_code == 401

        entries = run_db(list_for_workspace(workspace_id))
        session_entries = [
            entry for entry in entries if entry.event_type == "session.invalidated"
        ]
        assert len(session_entries) == 1
        entry = session_entries[0]
        assert entry.actor_user_id == revoked_user_id
        assert entry.target_type == "session"
        assert entry.target_id == str(revoked_user_id)
        assert entry.payload == {"reason": "membership_revoked"}

        # Non-disclosure: the entry (and its serialized form, in case a
        # future change nests something unexpected into the payload) must
        # never contain the raw cookie value or any substring of the
        # session secret used to sign it.
        serialized_entry = (
            f"{entry.event_type}|{entry.target_type}|{entry.target_id}|"
            f"{entry.payload}"
        )
        assert cookie not in serialized_entry
        assert "test-session-secret" not in serialized_entry
    finally:
        run_db(
            _cleanup(
                workspace_ids=[workspace_id],
                user_ids=[acting_admin_id, revoked_user_id],
            )
        )
        get_settings.cache_clear()


def test_new_membership_does_not_reactivate_a_previous_browser_login(
    monkeypatch,
) -> None:
    monkeypatch.setenv("ETCHBI_SESSION_SECRET", "test-membership-secret")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()
    first, second, user = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    login = {"email": f"{user}@example.test", "password": "synthetic-only"}
    run_db(_insert_workspace(first))
    run_db(_insert_workspace(second, name="Other"))
    run_db(_insert_user(user, **login))
    run_db(_insert_membership(first, user, role="member"))
    run_db(_insert_membership(second, user, role="viewer"))
    app = create_app()
    try:
        with TestClient(app) as browser:
            signed_in = browser.post("/api/auth/login", json=login)
            assert signed_in.json()["workspace_id"] == str(first)
            previous = signed_in.cookies["etchbi_session"]
            original = encode_session_cookie(
                SessionData(user_id=user, workspace_id=first),
                secret="test-membership-secret",
            )
            switched = browser.post(
                "/api/auth/switch-workspace", json={"workspace_id": str(second)}
            )
            assert switched.status_code == 200
            run_db(_delete_membership(first, user))
            run_db(_insert_membership(first, user, role="viewer"))
            assert browser.get("/api/auth/session").json()["workspace_id"] == str(
                second
            )
            # Reuse a pre-upgrade cookie and a real signed-in session. Neither
            # may read, connect an assistant or rotate into a fresh session.
            for cookie in (original, previous):
                for method, uri, args in [
                    ("GET", "/api/auth/session", None),
                    ("GET", "/api/auth/mcp-tokens", None),
                    ("POST", "/api/auth/mcp-tokens", {"access": "read"}),
                    ("GET", f"/api/workspaces/{first}/datasets", None),
                    (
                        "POST",
                        "/api/auth/switch-workspace",
                        {"workspace_id": str(first)},
                    ),
                ]:
                    browser.cookies.clear()
                    browser.cookies.set("etchbi_session", cookie)
                    denied = browser.request(method, uri, json=args)
                    assert denied.status_code == 401, (uri, denied.status_code)
                    assert "Max-Age=0" in denied.headers["set-cookie"]
                # A stale browser cookie must not prevent a fresh password login.
                browser.cookies.clear()
                browser.cookies.set("etchbi_session", cookie)
                fresh = browser.post("/api/auth/login", json=login)
                assert fresh.status_code == 200
                assert fresh.json()["role"] == "viewer"
                assert browser.get("/api/auth/session").status_code == 200
                rejoin = browser.post(
                    "/api/auth/switch-workspace", json={"workspace_id": str(first)}
                )
                assert rejoin.json()["workspace_id"] == str(first)
                assert browser.get("/api/auth/session").status_code == 200
    finally:
        get_settings.cache_clear()
        run_db(_cleanup(workspace_ids=[first, second], user_ids=[user]))
