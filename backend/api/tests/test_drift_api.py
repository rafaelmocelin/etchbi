"""Tests for drift API endpoints — behaviors 11-14."""
from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Awaitable
from datetime import UTC, datetime

from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.api.app import create_app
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


# ── Seed helpers ──────────────────────────────────────────────────────────────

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
                " VALUES (:id, 'Drift API', :slug, 'internal')"
            ),
            {"id": workspace_id, "slug": f"drift-api-{workspace_id.hex[:8]}"},
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Drift User', 'x')"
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
                "INSERT INTO connections"
                " (id, workspace_id, name, host, port, database_name, username,"
                "  password_ciphertext, password_nonce, password_key_version)"
                " VALUES (:id, :ws, 'W', 'db', 5432, 'etchbi', 'r', :ct, :nonce, 'v1')"
            ),
            {
                "id": connection_id,
                "ws": workspace_id,
                "ct": b"ct",
                "nonce": b"n",
            },
        )
        await session.commit()


async def _seed_dataset(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    connection_id: uuid.UUID,
    *,
    drift_summary: dict[str, object] | None = None,
    drift_detected_at: datetime | None = None,
    semantic_layer: dict[str, object] | None = None,
    profiling: dict[str, object] | None = None,
) -> None:
    layer = semantic_layer or {
        "version": 1,
        "columns": [
            {"name": "id", "description": "Primary key"},
            {
                "name": "legacy_col",
                "description": "Old column",
                "drift_status": "destructive",
            },
        ],
    }
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO datasets (
                    id, workspace_id, connection_id, schema_name, table_name,
                    kind, configurator_state,
                    profiling, semantic_layer, drift_summary, drift_detected_at
                ) VALUES (
                    :id, :workspace_id, :connection_id, 'public', 'orders',
                    'table', 'ready',
                    CAST(:profiling AS jsonb),
                    CAST(:semantic_layer AS jsonb),
                    CAST(:drift_summary AS jsonb),
                    :drift_detected_at
                )
                """
            ),
            {
                "id": dataset_id,
                "workspace_id": workspace_id,
                "connection_id": connection_id,
                "semantic_layer": json.dumps(layer),
                "profiling": json.dumps(profiling or {}),
                "drift_summary": json.dumps(drift_summary) if drift_summary else None,
                "drift_detected_at": drift_detected_at,
            },
        )
        await session.commit()


async def _cleanup(workspace_id: uuid.UUID, user_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        for table in ("audit_log_entries", "datasets", "connections",
                      "workspace_members"):
            await session.execute(
                text(f"DELETE FROM {table} WHERE workspace_id = :ws"),  # noqa: S608
                {"ws": workspace_id},
            )
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM users WHERE id = :uid"),
            {"uid": user_id},
        )
        await session.commit()


def _auth(user_id: uuid.UUID, workspace_id: uuid.UUID) -> dict[str, str]:
    return {"x-user-id": str(user_id), "x-workspace-id": str(workspace_id)}


# ── Behavior 11: GET /drift returns stored report ─────────────────────────────

def test_get_drift_returns_stored_report() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    connection_id = uuid.uuid4()

    drift_summary = {
        "additive": ["email"],
        "modifying": ["amount"],
        "destructive": ["legacy_col"],
    }
    drift_detected_at = datetime(2026, 5, 18, 10, 0, 0, tzinfo=UTC)

    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    run_db(_seed_connection(workspace_id, connection_id))
    run_db(
        _seed_dataset(
            workspace_id,
            dataset_id,
            connection_id,
            drift_summary=drift_summary,  # type: ignore[arg-type]
            drift_detected_at=drift_detected_at,
        )
    )

    try:
        client = TestClient(create_app())
        resp = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/drift",
            headers=_auth(user_id, workspace_id),
        )

        assert resp.status_code == 200
        body = resp.json()
        assert body["additive"] == ["email"]
        assert body["modifying"] == ["amount"]
        assert body["destructive"] == ["legacy_col"]
        assert "checked_at" in body
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_get_drift_hides_first_snapshot_when_additive_is_the_whole_schema() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    connection_id = uuid.uuid4()

    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    run_db(_seed_connection(workspace_id, connection_id))
    run_db(
        _seed_dataset(
            workspace_id,
            dataset_id,
            connection_id,
            drift_summary={
                "additive": ["id", "date", "sessions"],
                "modifying": [],
                "destructive": [],
            },
            drift_detected_at=datetime(2026, 9, 5, 0, 0, 15, tzinfo=UTC),
            profiling={
                "columns": [
                    {"name": "id"},
                    {"name": "date"},
                    {"name": "sessions"},
                ]
            },
        )
    )

    try:
        client = TestClient(create_app())
        resp = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/drift",
            headers=_auth(user_id, workspace_id),
        )
        assert resp.status_code == 200
        assert resp.json()["additive"] == []
        assert resp.json()["modifying"] == []
        assert resp.json()["destructive"] == []
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_post_accept_clears_stored_drift_summary() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    connection_id = uuid.uuid4()

    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    run_db(_seed_connection(workspace_id, connection_id))
    run_db(
        _seed_dataset(
            workspace_id,
            dataset_id,
            connection_id,
            drift_summary={
                "additive": ["email"],
                "modifying": [],
                "destructive": [],
            },
            drift_detected_at=datetime(2026, 9, 5, 0, 0, 15, tzinfo=UTC),
        )
    )

    try:
        client = TestClient(create_app())
        resp = client.post(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/drift/accept",
            headers=_auth(user_id, workspace_id),
        )
        assert resp.status_code == 200
        get_resp = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/drift",
            headers=_auth(user_id, workspace_id),
        )
        assert get_resp.json()["additive"] == []
    finally:
        run_db(_cleanup(workspace_id, user_id))


# ── Behavior 12: GET /drift → 403 for member ─────────────────────────────────

def test_get_drift_returns_403_for_member_role() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    connection_id = uuid.uuid4()

    run_db(_seed_workspace_member(workspace_id, user_id, role="member"))
    run_db(_seed_connection(workspace_id, connection_id))
    run_db(_seed_dataset(workspace_id, dataset_id, connection_id))

    try:
        client = TestClient(create_app())
        resp = client.get(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/drift",
            headers=_auth(user_id, workspace_id),
        )

        assert resp.status_code == 403
    finally:
        run_db(_cleanup(workspace_id, user_id))


# ── Behavior 13: POST /dismiss clears drift_status on named column ────────────

def test_post_dismiss_clears_drift_status_on_named_column() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    connection_id = uuid.uuid4()

    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    run_db(_seed_connection(workspace_id, connection_id))
    run_db(_seed_dataset(workspace_id, dataset_id, connection_id))

    try:
        client = TestClient(create_app())
        resp = client.post(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/drift/dismiss",
            headers=_auth(user_id, workspace_id),
            json={"column": "legacy_col", "change_type": "destructive"},
        )

        assert resp.status_code == 200
        body = resp.json()
        columns = {c["name"]: c for c in body["semantic_layer"]["columns"]}
        assert "drift_status" not in columns["legacy_col"]
        assert columns["legacy_col"]["description"] == "Old column"
    finally:
        run_db(_cleanup(workspace_id, user_id))


# ── Behavior 14: POST /dismiss → 403 for member ──────────────────────────────

def test_post_dismiss_returns_403_for_member_role() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    connection_id = uuid.uuid4()

    run_db(_seed_workspace_member(workspace_id, user_id, role="member"))
    run_db(_seed_connection(workspace_id, connection_id))
    run_db(_seed_dataset(workspace_id, dataset_id, connection_id))

    try:
        client = TestClient(create_app())
        resp = client.post(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/drift/dismiss",
            headers=_auth(user_id, workspace_id),
            json={"column": "legacy_col", "change_type": "destructive"},
        )

        assert resp.status_code == 403
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_manual_check_updates_profile_and_rejects_a_stale_review() -> None:
    from unittest.mock import AsyncMock, patch

    from backend.query.adapters.profile import ColumnProfile, ProfilingResult
    from backend.shared.errors import CustomerDBQueryError

    workspace, user, dataset, connection = [uuid.uuid4() for _ in range(4)]
    run_db(_seed_workspace_member(workspace, user, role="admin"))
    run_db(_seed_connection(workspace, connection))
    run_db(
        _seed_dataset(
            workspace,
            dataset,
            connection,
            profiling={"columns": [{"name": "old", "data_type": "integer"}]},
        )
    )
    path = f"/api/workspaces/{workspace}/datasets/{dataset}/drift"
    headers = _auth(user, workspace)
    sample = ProfilingResult(
        1,
        1,
        [ColumnProfile("new", "integer", 0, 1, [], None, None)],
        [],
        "2026-12-16T00:00:00Z",
    )
    try:
        client = TestClient(create_app())
        with patch(
            "backend.query.adapters.postgresql.PostgreSQL.profile",
            new=AsyncMock(return_value=sample),
        ) as profile:
            first = client.post(path + "/check", headers=headers)
            assert first.status_code == 200
            assert first.json()["destructive"] == ["old"]
            assert first.json()["additive"] == ["new"]
            second = client.post(path + "/check", headers=headers).json()
            assert second["checked_at"] != first.json()["checked_at"]
            stale = {"checked_at": first.json()["checked_at"]}
            assert (
                client.post(path + "/accept", headers=headers, params=stale).status_code
                == 409
            )
            assert (
                client.post(
                    path + "/dismiss",
                    headers=headers,
                    params=stale,
                    json={"column": "old", "change_type": "destructive"},
                ).status_code
                == 409
            )
            profile.side_effect = CustomerDBQueryError(
                "do not show internal query details"
            )
            failed = client.post(path + "/check", headers=headers)
            assert failed.status_code == 502 and "internal query" not in failed.text
            assert client.get(path, headers=headers).json() == second
            accepted = client.post(
                path + "/accept",
                headers=headers,
                params={"checked_at": second["checked_at"]},
            )
            assert accepted.status_code == 200
            assert accepted.json()["configurator_state"] == "clarifying"
            assert not client.get(path, headers=headers).json()["destructive"]
    finally:
        run_db(_cleanup(workspace, user))


def test_manual_check_requires_an_admin() -> None:
    workspace, user, dataset, connection = [uuid.uuid4() for _ in range(4)]
    run_db(_seed_workspace_member(workspace, user, role="member"))
    run_db(_seed_connection(workspace, connection))
    run_db(_seed_dataset(workspace, dataset, connection))
    try:
        client = TestClient(create_app())
        result = client.post(
            f"/api/workspaces/{workspace}/datasets/{dataset}/drift/check",
            headers=_auth(user, workspace),
        )
        assert result.status_code == 403
    finally:
        run_db(_cleanup(workspace, user))
