from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.api.app import create_app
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


async def _seed(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    workspace_name: str,
    user_email: str,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, :name, 'test', 'internal')"
            ),
            {"id": workspace_id, "name": workspace_name},
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Test', 'x')"
            ),
            {"id": user_id, "email": user_email},
        )
        await session.execute(
            text(
                "INSERT INTO workspace_members (workspace_id, user_id, role)"
                " VALUES (:wid, :uid, 'admin')"
            ),
            {"wid": workspace_id, "uid": user_id},
        )
        await session.commit()


async def _cleanup(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :id"),
            {"id": workspace_id},
        )
        await session.commit()


def test_me_returns_workspace_name_and_email() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, "Acme Corp", "admin@acme.com"))
    try:
        client = TestClient(create_app())
        response = client.get(
            f"/api/workspaces/{workspace_id}/me",
            headers={
                "x-workspace-id": str(workspace_id),
                "x-user-id": str(user_id),
            },
        )
        assert response.status_code == 200
        body = response.json()
        assert body["workspace_name"] == "Acme Corp"
        assert body["user_email"] == "admin@acme.com"
    finally:
        run_db(_cleanup(workspace_id))


def test_me_returns_401_for_unknown_user() -> None:
    """UX-016: headers claiming an identity with no backing User row are a
    session-validity failure (`session_invalid`), not a page-local resource
    404 — see `require_active_session` / `resolve_session_context`."""
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    client = TestClient(create_app())
    response = client.get(
        f"/api/workspaces/{workspace_id}/me",
        headers={
            "x-workspace-id": str(workspace_id),
            "x-user-id": str(user_id),
        },
    )
    assert response.status_code == 401
    assert response.json() == {
        "code": "session_invalid",
        "detail": "Session user no longer exists.",
        "other_workspaces": [],
    }


def test_me_returns_401_without_auth_headers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A local .env may define bootstrap ids, which the auth middleware uses as
    # a fallback auth context. Blank them so this test behaves like CI/prod.
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()
    try:
        workspace_id = uuid.uuid4()
        client = TestClient(create_app())
        response = client.get(f"/api/workspaces/{workspace_id}/me")
        assert response.status_code == 401
    finally:
        get_settings.cache_clear()