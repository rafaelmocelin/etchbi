from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.api.app import create_app
from backend.auth.passwords import hash_password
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


async def _seed_member(
    *,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    email: str,
    password: str,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, :name, :slug, 'internal')"
            ),
            {
                "id": workspace_id,
                "name": "Acme Corp",
                "slug": f"workspace-{workspace_id.hex[:8]}",
            },
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Member User', :hashed_password)"
            ),
            {
                "id": user_id,
                "email": email,
                "hashed_password": hash_password(password),
            },
        )
        await session.execute(
            text(
                "INSERT INTO workspace_members (workspace_id, user_id, role)"
                " VALUES (:workspace_id, :user_id, 'member')"
            ),
            {"workspace_id": workspace_id, "user_id": user_id},
        )
        await session.commit()


async def _cleanup_member(workspace_id: uuid.UUID, user_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM workspace_members WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM users WHERE id = :user_id"),
            {"user_id": user_id},
        )
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.commit()


def test_login_sets_cookie_and_allows_followup_cookie_auth(monkeypatch) -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    monkeypatch.setenv("ETCHBI_ENVIRONMENT", "dev")
    monkeypatch.setenv("ETCHBI_SESSION_SECRET", "test-session-secret")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()
    run_db(
        _seed_member(
            workspace_id=workspace_id,
            user_id=user_id,
            email="member@example.com",
            password="correct-password",
        )
    )

    try:
        client = TestClient(create_app())

        login_response = client.post(
            "/api/auth/login",
            json={"email": "member@example.com", "password": "correct-password"},
        )

        # UX-006 Slice A: `/login` and `/session` both now carry
        # `workspace_name`, `role`, `capabilities`, and `capabilities_version`
        # alongside the original three fields — a deliberate contract change
        # (docs/adr/0011-ux-remediation-contracts.md, "Capability delivery"),
        # so this equality is widened rather than narrowed to a subset check.
        expected_body = {
            "user_id": str(user_id),
            "workspace_id": str(workspace_id),
            "workspace_name": "Acme Corp",
            "user_email": "member@example.com",
            "role": "member",
            "capabilities": [
                "chat_dataset",
                "dashboard_edit",
                "dashboard_view",
                "pin_create",
                "view_connections",
                "view_dataset",
            ],
        }

        assert login_response.status_code == 200
        login_body = login_response.json()
        capabilities_version = login_body.pop("capabilities_version")
        login_body["capabilities"] = sorted(login_body["capabilities"])
        assert login_body == expected_body
        assert isinstance(capabilities_version, str) and capabilities_version
        assert "etchbi_session=" in login_response.headers["set-cookie"]
        assert "HttpOnly" in login_response.headers["set-cookie"]
        assert "Path=/" in login_response.headers["set-cookie"]
        assert "SameSite=lax" in login_response.headers["set-cookie"]

        session_response = client.get("/api/auth/session")

        assert session_response.status_code == 200
        session_body = session_response.json()
        session_capabilities_version = session_body.pop("capabilities_version")
        session_body["capabilities"] = sorted(session_body["capabilities"])
        assert session_body == expected_body
        # Stable across the login-vs-hydrate round trip for the same,
        # unchanged membership — see `capabilities_version`'s docstring.
        assert session_capabilities_version == capabilities_version

        me_response = client.get(f"/api/workspaces/{workspace_id}/me")

        assert me_response.status_code == 200
        assert me_response.json() == {
            "workspace_name": "Acme Corp",
            "user_email": "member@example.com",
        }
    finally:
        run_db(_cleanup_member(workspace_id, user_id))
        get_settings.cache_clear()


@pytest.mark.parametrize(
    ("stored", "submitted"),
    [
        ("correct-password", "wrong-password"),
        pytest.param("", "", id="empty-password-from-legacy-invitation"),
    ],
)
def test_login_rejects_invalid_password(
    monkeypatch, stored: str, submitted: str
) -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    email = f"{user_id}@example.test"
    monkeypatch.setenv("ETCHBI_SESSION_SECRET", "test-session-secret")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()
    run_db(
        _seed_member(
            workspace_id=workspace_id,
            user_id=user_id,
            email=email,
            password=stored,
        )
    )

    try:
        client = TestClient(create_app())

        response = client.post(
            "/api/auth/login",
            json={"email": email, "password": submitted},
        )

        assert response.status_code == 401
        assert response.json() == {"detail": "Invalid email or password"}
        assert "set-cookie" not in response.headers
    finally:
        run_db(_cleanup_member(workspace_id, user_id))
        get_settings.cache_clear()


def test_login_sets_secure_cookie_outside_dev(monkeypatch) -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    monkeypatch.setenv("ETCHBI_ENVIRONMENT", "production")
    monkeypatch.setenv("ETCHBI_SESSION_SECRET", "test-session-secret")
    monkeypatch.setenv("KMS_MASTER_KEY", "f" * 64)
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()
    run_db(
        _seed_member(
            workspace_id=workspace_id,
            user_id=user_id,
            email="member@example.com",
            password="correct-password",
        )
    )

    try:
        client = TestClient(create_app())

        response = client.post(
            "/api/auth/login",
            json={"email": "member@example.com", "password": "correct-password"},
        )

        assert response.status_code == 200
        assert "Secure" in response.headers["set-cookie"]
    finally:
        run_db(_cleanup_member(workspace_id, user_id))
        get_settings.cache_clear()


def test_logout_clears_cookie_and_session_route_becomes_unauthorized(
    monkeypatch,
) -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    monkeypatch.setenv("ETCHBI_SESSION_SECRET", "test-session-secret")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()
    run_db(
        _seed_member(
            workspace_id=workspace_id,
            user_id=user_id,
            email="member@example.com",
            password="correct-password",
        )
    )

    try:
        client = TestClient(create_app())
        login_response = client.post(
            "/api/auth/login",
            json={"email": "member@example.com", "password": "correct-password"},
        )
        assert login_response.status_code == 200

        logout_response = client.post("/api/auth/logout")

        assert logout_response.status_code == 204
        assert "etchbi_session=" in logout_response.headers["set-cookie"]
        assert "Max-Age=0" in logout_response.headers["set-cookie"]

        session_response = client.get("/api/auth/session")
        assert session_response.status_code == 401
        assert session_response.json() == {"detail": "Not authenticated"}
    finally:
        run_db(_cleanup_member(workspace_id, user_id))
        get_settings.cache_clear()
