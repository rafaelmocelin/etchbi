from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable
from datetime import UTC, datetime

from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.api.app import create_app
from backend.models.skill_loader import (
    LATEST_SKILL_VERSIONS,
    SUPPORTED_SKILL_VERSIONS,
)
from backend.reports.persist import default_pin_skill_version
from backend.shared.db import get_engine, metadata_session
from backend.widgets.registry import CATALOG_VERSION

# What a pin written today is stamped with, so a skill bump does not need this
# file edited to keep asserting "the current version".
CURRENT_PIN_SKILL_VERSION = default_pin_skill_version()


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
                " VALUES (:id, 'Versions Test', :slug, 'internal')"
            ),
            {"id": workspace_id, "slug": f"workspace-{workspace_id.hex[:8]}"},
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Versions User', 'x')"
            ),
            {"id": user_id, "email": f"{user_id}@example.com"},
        )
        await session.execute(
            text(
                "INSERT INTO workspace_members (workspace_id, user_id, role)"
                " VALUES (:workspace_id, :user_id, :role)"
            ),
            {"workspace_id": workspace_id, "user_id": user_id, "role": role},
        )
        await session.commit()


async def _seed_connection(workspace_id: uuid.UUID, connection_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO connections (
                    id, workspace_id, name, host, port,
                    database_name, username,
                    password_ciphertext, password_nonce, password_key_version
                ) VALUES (
                    :id, :workspace_id, 'Warehouse', 'warehouse.internal', 5432,
                    'analytics', 'readonly',
                    :ciphertext, :nonce, 'v1'
                )
                """
            ),
            {
                "id": connection_id,
                "workspace_id": workspace_id,
                "ciphertext": b"ciphertext",
                "nonce": b"nonce",
            },
        )
        await session.commit()


async def _seed_dataset(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    dataset_id: uuid.UUID,
    *,
    table_name: str = "orders",
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO datasets (
                    id, workspace_id, connection_id, schema_name, table_name, kind
                ) VALUES (
                    :id, :workspace_id, :connection_id, 'sales', :table_name, 'table'
                )
                """
            ),
            {
                "id": dataset_id,
                "workspace_id": workspace_id,
                "connection_id": connection_id,
                "table_name": table_name,
            },
        )
        await session.commit()


async def _seed_pin(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    pin_id: uuid.UUID,
    *,
    skill_version: str = CURRENT_PIN_SKILL_VERSION,
    soft_deleted: bool = False,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO pins (
                    id, workspace_id, dataset_id,
                    title, original_question, sql,
                    widget_spec, widget_catalog_version, skill_version,
                    time_reference_mode, soft_deleted_at
                ) VALUES (
                    :id, :workspace_id, :dataset_id,
                    'Revenue last 30d', 'What was revenue last 30d?',
                    'SELECT SUM(total) FROM orders',
                    '{"widget": "single_number", "version": 1}'::jsonb,
                    'v1', :skill_version, 'rolling',
                    :soft_deleted_at
                )
                """
            ),
            {
                "id": pin_id,
                "workspace_id": workspace_id,
                "dataset_id": dataset_id,
                "skill_version": skill_version,
                "soft_deleted_at": datetime.now(UTC) if soft_deleted else None,
            },
        )
        await session.commit()


async def _cleanup(workspace_ids: list[uuid.UUID], user_ids: list[uuid.UUID]) -> None:
    async with metadata_session() as session:
        for workspace_id in workspace_ids:
            await session.execute(
                text("DELETE FROM pins WHERE workspace_id = :wid"),
                {"wid": workspace_id},
            )
            await session.execute(
                text("DELETE FROM datasets WHERE workspace_id = :wid"),
                {"wid": workspace_id},
            )
            await session.execute(
                text("DELETE FROM connections WHERE workspace_id = :wid"),
                {"wid": workspace_id},
            )
            await session.execute(
                text("DELETE FROM workspace_members WHERE workspace_id = :wid"),
                {"wid": workspace_id},
            )
        await session.execute(
            text("DELETE FROM workspaces WHERE id = ANY(:wids)"),
            {"wids": workspace_ids},
        )
        await session.execute(
            text("DELETE FROM users WHERE id = ANY(:uids)"),
            {"uids": user_ids},
        )
        await session.commit()


def test_get_versions_returns_skills_catalog_and_empty_stale_pins() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()

    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    try:
        client = TestClient(create_app())
        response = client.get(
            f"/api/workspaces/{workspace_id}/admin/versions",
            headers=_auth(user_id, workspace_id),
        )
        assert response.status_code == 200
        body = response.json()

        skill_roles = {s["role"] for s in body["skills"]}
        assert skill_roles == {"answer", "configurator"}

        analytics = next(s for s in body["skills"] if s["role"] == "answer")
        assert analytics["current_version"] == LATEST_SKILL_VERSIONS["answer"]
        assert sorted(analytics["available_versions"]) == sorted(
            SUPPORTED_SKILL_VERSIONS["answer"]
        )
        # Every version the page offers is one the loader can actually read, so a
        # registered-but-missing skill file cannot reach the version picker.
        assert analytics["current_version"] in analytics["available_versions"]

        # The version the page reports has to be the one the server would stamp on
        # a pin created right now. Asserting a literal here only recorded what the
        # constant said at the time, which is what let five hardcoded "v1" write
        # sites drift away from it unnoticed.
        assert body["widget_catalog"]["catalog_version"] == CATALOG_VERSION
        assert len(body["widget_catalog"]["widgets"]) == 7

        assert body["current_pin_skill_version"] == CURRENT_PIN_SKILL_VERSION
        assert body["stale_pins"] == []
    finally:
        run_db(_cleanup([workspace_id], [user_id]))


def test_get_versions_rejects_non_admin_members() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()

    run_db(_seed_workspace_member(workspace_id, user_id, role="member"))
    try:
        client = TestClient(create_app())
        response = client.get(
            f"/api/workspaces/{workspace_id}/admin/versions",
            headers=_auth(user_id, workspace_id),
        )
        assert response.status_code == 403
        assert response.json() == {
            "code": "PermissionDenied",
            "detail": "Missing capability: view_operations",
        }
    finally:
        run_db(_cleanup([workspace_id], [user_id]))


def test_get_versions_surfaces_stale_pins_and_excludes_current_and_deleted() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    stale_pin_id = uuid.uuid4()
    current_pin_id = uuid.uuid4()
    deleted_pin_id = uuid.uuid4()

    async def setup() -> None:
        await _seed_workspace_member(workspace_id, user_id, role="admin")
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(
            workspace_id, connection_id, dataset_id, table_name="orders"
        )
        await _seed_pin(
            workspace_id, dataset_id, stale_pin_id, skill_version="analytics-viz/v1"
        )
        await _seed_pin(
            workspace_id,
            dataset_id,
            current_pin_id,
            skill_version=CURRENT_PIN_SKILL_VERSION,
        )
        await _seed_pin(
            workspace_id,
            dataset_id,
            deleted_pin_id,
            skill_version="analytics-viz/v1",
            soft_deleted=True,
        )

    run_db(setup())
    try:
        client = TestClient(create_app())
        response = client.get(
            f"/api/workspaces/{workspace_id}/admin/versions",
            headers=_auth(user_id, workspace_id),
        )
        assert response.status_code == 200
        body = response.json()

        stale = body["stale_pins"]
        assert len(stale) == 1
        assert stale[0]["pin_id"] == str(stale_pin_id)
        assert stale[0]["dataset_name"] == "orders"
        assert stale[0]["skill_version"] == "analytics-viz/v1"
    finally:
        run_db(_cleanup([workspace_id], [user_id]))
