"""UX-006 Slice A — session hydration carries role, capabilities, and a
version marker, generated from the ONE canonical capability matrix in
`backend.permissions.resolver`, never a hand-maintained copy.

These tests assert against `resolver.py`'s own `Capability` enum and
`has_capability` — not a pasted list — so the test itself cannot drift from
the backend authorization matrix either.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.api.app import create_app
from backend.permissions.resolver import Capability, Role, has_capability
from backend.shared.config import get_settings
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


def _auth_headers(user_id: uuid.UUID, workspace_id: uuid.UUID) -> dict[str, str]:
    return {
        "x-workspace-id": str(workspace_id),
        "x-user-id": str(user_id),
    }


async def _insert_workspace(
    workspace_id: uuid.UUID, *, name: str = "Acme Corp"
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
    workspace_id: uuid.UUID, user_id: uuid.UUID, *, role: str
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


async def _cleanup(
    *, workspace_ids: list[uuid.UUID], user_ids: list[uuid.UUID]
) -> None:
    async with metadata_session() as session:
        for workspace_id in workspace_ids:
            await session.execute(
                text("DELETE FROM workspace_members WHERE workspace_id = :id"),
                {"id": workspace_id},
            )
        for user_id in user_ids:
            await session.execute(
                text("DELETE FROM users WHERE id = :id"), {"id": user_id}
            )
        for workspace_id in workspace_ids:
            await session.execute(
                text("DELETE FROM workspaces WHERE id = :id"), {"id": workspace_id}
            )
        await session.commit()


# ---------------------------------------------------------------------------
# Admin / Member / Viewer each get exactly the capability set the resolver's
# own matrix grants their role — not a copy-pasted list in this test.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("role", ["admin", "member", "viewer"])
def test_session_exposes_role_and_matrix_derived_capabilities(role: str) -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_insert_workspace(workspace_id))
    run_db(_insert_user(user_id, email=f"{role}@acme.com"))
    run_db(_insert_membership(workspace_id, user_id, role=role))

    try:
        response = TestClient(create_app()).get(
            "/api/auth/session",
            headers=_auth_headers(user_id, workspace_id),
        )

        assert response.status_code == 200
        body = response.json()
        assert body["role"] == role

        expected = {
            capability.value
            for capability in Capability
            if has_capability(Role(role), capability)
        }
        assert set(body["capabilities"]) == expected
        assert isinstance(body["capabilities_version"], str)
        assert body["capabilities_version"] != ""
        assert body["workspace_id"] == str(workspace_id)
        assert body["workspace_name"] == "Acme Corp"
    finally:
        run_db(_cleanup(workspace_ids=[workspace_id], user_ids=[user_id]))


# ---------------------------------------------------------------------------
# Drift guard: if a Capability enum member is ever added without also being
# granted to Admin in the matrix, this fails — Admin is defined (in
# resolver.py's own comment) to carry every capability, so its serialized
# session body is a complete enumeration of the wire contract.
# ---------------------------------------------------------------------------


def test_admin_session_capabilities_cover_every_capability_enum_member() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_insert_workspace(workspace_id))
    run_db(_insert_user(user_id, email="admin-drift@acme.com"))
    run_db(_insert_membership(workspace_id, user_id, role="admin"))

    try:
        response = TestClient(create_app()).get(
            "/api/auth/session",
            headers=_auth_headers(user_id, workspace_id),
        )

        assert response.status_code == 200
        body = response.json()
        assert set(body["capabilities"]) == {c.value for c in Capability}
    finally:
        run_db(_cleanup(workspace_ids=[workspace_id], user_ids=[user_id]))


# ---------------------------------------------------------------------------
# The version marker is stable across identical requests and changes when
# the effective capability set changes (role downgrade), with no re-login.
# ---------------------------------------------------------------------------


def test_capabilities_version_stable_across_identical_requests() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_insert_workspace(workspace_id))
    run_db(_insert_user(user_id, email="stable@acme.com"))
    run_db(_insert_membership(workspace_id, user_id, role="member"))

    try:
        client = TestClient(create_app())
        headers = _auth_headers(user_id, workspace_id)

        first = client.get("/api/auth/session", headers=headers)
        second = client.get("/api/auth/session", headers=headers)

        assert first.status_code == second.status_code == 200
        assert (
            first.json()["capabilities_version"]
            == second.json()["capabilities_version"]
        )
    finally:
        run_db(_cleanup(workspace_ids=[workspace_id], user_ids=[user_id]))


def test_capabilities_version_changes_on_role_downgrade_without_relogin() -> None:
    workspace_id = uuid.uuid4()
    acting_admin_id = uuid.uuid4()
    downgraded_user_id = uuid.uuid4()
    run_db(_insert_workspace(workspace_id))
    run_db(_insert_user(acting_admin_id, email="acting-admin-caps@acme.com"))
    run_db(_insert_user(downgraded_user_id, email="downgraded-caps@acme.com"))
    run_db(_insert_membership(workspace_id, acting_admin_id, role="admin"))
    run_db(_insert_membership(workspace_id, downgraded_user_id, role="admin"))

    try:
        client = TestClient(create_app())

        before = client.get(
            "/api/auth/session",
            headers=_auth_headers(downgraded_user_id, workspace_id),
        )
        assert before.status_code == 200
        before_body = before.json()
        assert before_body["role"] == "admin"

        downgrade = client.patch(
            f"/api/workspaces/{workspace_id}/members/{downgraded_user_id}",
            headers=_auth_headers(acting_admin_id, workspace_id),
            json={"role": "viewer"},
        )
        assert downgrade.status_code == 200

        after = client.get(
            "/api/auth/session",
            headers=_auth_headers(downgraded_user_id, workspace_id),
        )
        assert after.status_code == 200
        after_body = after.json()
        assert after_body["role"] == "viewer"
        assert after_body["capabilities_version"] != before_body["capabilities_version"]
        assert set(after_body["capabilities"]) != set(before_body["capabilities"])
        assert set(after_body["capabilities"]) == {
            capability.value
            for capability in Capability
            if has_capability(Role.VIEWER, capability)
        }
    finally:
        run_db(
            _cleanup(
                workspace_ids=[workspace_id],
                user_ids=[acting_admin_id, downgraded_user_id],
            )
        )


# ---------------------------------------------------------------------------
# Login and session hydration must agree on shape — one client-side type,
# not two subtly different bodies for the same actor.
# ---------------------------------------------------------------------------


def test_login_response_matches_session_response_shape(monkeypatch) -> None:
    from backend.auth.passwords import hash_password

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    monkeypatch.setenv("ETCHBI_SESSION_SECRET", "test-session-secret")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()
    run_db(_insert_workspace(workspace_id))

    async def _seed_password_user() -> None:
        async with metadata_session() as session:
            await session.execute(
                text(
                    "INSERT INTO users (id, email, display_name, hashed_password)"
                    " VALUES (:id, :email, 'Login User', :hashed_password)"
                ),
                {
                    "id": user_id,
                    "email": "login-shape@acme.com",
                    "hashed_password": hash_password("correct-password"),
                },
            )
            await session.commit()

    run_db(_seed_password_user())
    run_db(_insert_membership(workspace_id, user_id, role="member"))

    try:
        client = TestClient(create_app())
        login_response = client.post(
            "/api/auth/login",
            json={"email": "login-shape@acme.com", "password": "correct-password"},
        )
        assert login_response.status_code == 200
        login_body = login_response.json()

        session_response = client.get("/api/auth/session")
        assert session_response.status_code == 200
        session_body = session_response.json()

        assert login_body.keys() == session_body.keys()
        assert login_body["role"] == session_body["role"] == "member"
        assert set(login_body["capabilities"]) == set(session_body["capabilities"])
        assert (
            login_body["capabilities_version"]
            == session_body["capabilities_version"]
        )
    finally:
        run_db(_cleanup(workspace_ids=[workspace_id], user_ids=[user_id]))
        get_settings.cache_clear()
