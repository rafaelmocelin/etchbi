from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Awaitable
from pathlib import Path
from typing import TypedDict, cast

from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.api.app import create_app
from backend.shared.db import get_engine, metadata_session


class WidgetFixture(TypedDict):
    widget: str
    name: str
    spec: dict[str, object]


class WidgetFixtures(TypedDict):
    valid: list[WidgetFixture]
    invalid: list[WidgetFixture]


FIXTURES_PATH = Path(__file__).resolve().parents[3] / "shared" / "widget-fixtures.json"
FIXTURES = cast(WidgetFixtures, json.loads(FIXTURES_PATH.read_text()))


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
                " VALUES (:id, 'Widget Catalog', 'widget-catalog', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Widget Catalog User', 'x')"
            ),
            {"id": user_id, "email": f"{user_id}@example.com"},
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


async def _cleanup_workspace_member(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM workspace_members WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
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


def _valid_specs_by_widget() -> dict[str, list[dict[str, object]]]:
    specs: dict[str, list[dict[str, object]]] = {}
    for fixture in FIXTURES["valid"]:
        specs.setdefault(fixture["widget"], []).append(fixture["spec"])
    return specs


def test_get_widget_catalog_returns_one_valid_sample_per_widget_type_for_admin(
) -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    try:
        client = TestClient(create_app())

        response = client.get(
            f"/api/workspaces/{workspace_id}/widget-catalog",
            headers=_auth_headers(user_id, workspace_id),
        )

        assert response.status_code == 200

        payload = response.json()
        assert isinstance(payload, list)
        assert len(payload) == 7

        valid_specs_by_widget = _valid_specs_by_widget()
        widgets = [spec["widget"] for spec in payload]

        assert sorted(widgets) == sorted(valid_specs_by_widget)
        assert len(set(widgets)) == 7

        for spec in payload:
            widget = spec["widget"]
            assert spec in valid_specs_by_widget[widget]
    finally:
        run_db(_cleanup_workspace_member(workspace_id, user_id))


def test_get_widget_catalog_returns_403_for_member_role() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="member"))
    try:
        client = TestClient(create_app())

        response = client.get(
            f"/api/workspaces/{workspace_id}/widget-catalog",
            headers=_auth_headers(user_id, workspace_id),
        )

        assert response.status_code == 403
        assert response.json() == {
            "code": "PermissionDenied",
            "detail": "Missing capability: manage_datasets",
        }
    finally:
        run_db(_cleanup_workspace_member(workspace_id, user_id))
