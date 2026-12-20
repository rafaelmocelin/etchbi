from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Awaitable

from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.api.app import create_app
from backend.query.connection_validator import ValidationResult, ValidationStatus
from backend.shared.config import get_settings
from backend.shared.db import get_engine, metadata_session
from backend.storage.audit_log import list_for_workspace as list_audit_log_for_workspace
from backend.storage.audit_log import record as record_audit_event
from backend.storage.connections import ConnectionDraft
from backend.storage.connections import create as create_connection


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
                " VALUES (:id, 'Connections', 'connections', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Connections User', 'x')"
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


async def _seed_additional_workspace_member(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    role: str,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Connections User', 'x')"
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


async def _cleanup_workspace_member(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM audit_log_entries WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM connections WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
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


def _configure_dev_master_key(monkeypatch) -> None:
    monkeypatch.setenv(
        "KMS_MASTER_KEY",
        "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
    )
    get_settings.cache_clear()


async def _insert_dataset(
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


async def _insert_dataset_grant(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    can_chat: bool,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO dataset_members (
                    dataset_id, user_id, workspace_id, can_view, can_chat
                ) VALUES (
                    :dataset_id, :user_id, :workspace_id, true, :can_chat
                )
                """
            ),
            {
                "dataset_id": dataset_id,
                "user_id": user_id,
                "workspace_id": workspace_id,
                "can_chat": can_chat,
            },
        )
        await session.commit()


async def _insert_conversation(workspace_id: uuid.UUID, dataset_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO conversations (id, workspace_id, dataset_id, title)
                VALUES (:id, :workspace_id, :dataset_id, 'Revenue thread')
                """
            ),
            {
                "id": uuid.uuid4(),
                "workspace_id": workspace_id,
                "dataset_id": dataset_id,
            },
        )
        await session.commit()


async def _insert_pin(workspace_id: uuid.UUID, dataset_id: uuid.UUID) -> uuid.UUID:
    pin_id = uuid.uuid4()
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO pins (
                    id, workspace_id, dataset_id, title, original_question, sql,
                    widget_catalog_version, skill_version, time_reference_mode
                ) VALUES (
                    :id, :workspace_id, :dataset_id, 'Revenue', 'How much revenue?',
                    'SELECT 1', 'v1', 'v1', 'relative'
                )
                """
            ),
            {
                "id": pin_id,
                "workspace_id": workspace_id,
                "dataset_id": dataset_id,
            },
        )
        await session.commit()
    return pin_id


async def _pin_refresh_started_at(pin_id: uuid.UUID) -> object | None:
    async with metadata_session() as session:
        result = await session.execute(
            text("SELECT last_refresh_started_at FROM pins WHERE id = :pin_id"),
            {"pin_id": pin_id},
        )
        return result.scalar_one_or_none()


async def _delete_refresh_jobs_for_pins(pin_ids: list[uuid.UUID]) -> None:
    if not pin_ids:
        return
    async with metadata_session() as session:
        await session.execute(
            text(
                "DELETE FROM jobs WHERE kind = 'refresh_pin' "
                "AND (payload->>'pin_id') = ANY(:pin_ids)"
            ),
            {"pin_ids": [str(pin_id) for pin_id in pin_ids]},
        )
        await session.commit()


async def _insert_dashboard(workspace_id: uuid.UUID, dataset_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO dashboards (id, workspace_id, dataset_id, title, visibility)
                VALUES (:id, :workspace_id, :dataset_id, 'Revenue', 'dataset')
                """
            ),
            {
                "id": uuid.uuid4(),
                "workspace_id": workspace_id,
                "dataset_id": dataset_id,
            },
        )
        await session.commit()


async def _insert_job(*, dataset_id: uuid.UUID, state: str = "pending") -> uuid.UUID:
    """A queued/claimed job whose JSONB payload references a Dataset — jobs
    carry no FK to Connection/Dataset, so a connection delete would orphan
    (not cascade-delete) this row.
    """
    job_id = uuid.uuid4()
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO jobs (id, kind, payload, state, max_attempts, run_after)
                VALUES (
                    :id, 'profile_dataset', CAST(:payload AS jsonb), :state, 3,
                    CURRENT_TIMESTAMP
                )
                """
            ),
            {
                "id": job_id,
                "payload": json.dumps({"dataset_id": str(dataset_id)}),
                "state": state,
            },
        )
        await session.commit()
    return job_id


async def _delete_jobs(job_ids: list[uuid.UUID]) -> None:
    if not job_ids:
        return
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM jobs WHERE id = ANY(:ids)"),
            {"ids": job_ids},
        )
        await session.commit()


async def _row_exists(table: str, row_id: uuid.UUID) -> bool:
    async with metadata_session() as session:
        result = await session.execute(
            text(f"SELECT 1 FROM {table} WHERE id = :id"),  # noqa: S608
            {"id": row_id},
        )
        return result.scalar_one_or_none() is not None


async def _select_ids(table: str, column: str, value: uuid.UUID) -> list[uuid.UUID]:
    async with metadata_session() as session:
        result = await session.execute(
            text(f"SELECT id FROM {table} WHERE {column} = :value"),  # noqa: S608
            {"value": value},
        )
        return list(result.scalars())


def test_post_and_get_connections_persist_and_audit(monkeypatch) -> None:
    _configure_dev_master_key(monkeypatch)
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    try:
        import backend.api.routes.connections as connections_route

        class StubValidator:
            async def validate(self, target) -> ValidationResult:
                return ValidationResult(status=ValidationStatus.OK)

        monkeypatch.setattr(
            connections_route,
            "build_connection_validator",
            lambda: StubValidator(),
        )

        client = TestClient(create_app())
        payload = {
            "name": "Warehouse",
            "host": "warehouse.internal",
            "port": 5432,
            "database_name": "analytics",
            "username": "readonly",
            "password": "super-secret",
        }

        created = client.post(
            f"/api/workspaces/{workspace_id}/connections",
            headers=_auth_headers(user_id, workspace_id),
            json=payload,
        )

        assert created.status_code == 201
        assert created.json()["name"] == "Warehouse"
        assert "password" not in created.json()

        listed = client.get(
            f"/api/workspaces/{workspace_id}/connections",
            headers=_auth_headers(user_id, workspace_id),
        )

        assert listed.status_code == 200
        assert [item["name"] for item in listed.json()] == ["Warehouse"]

        entries = run_db(list_audit_log_for_workspace(workspace_id))
        assert [entry.event_type for entry in entries] == ["connection.created"]
    finally:
        run_db(_cleanup_workspace_member(workspace_id, user_id))


def test_post_connections_rejects_read_write_role(monkeypatch) -> None:
    _configure_dev_master_key(monkeypatch)
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    try:
        import backend.api.routes.connections as connections_route

        class StubValidator:
            async def validate(self, target) -> ValidationResult:
                return ValidationResult(status=ValidationStatus.READ_WRITE_ROLE)

        monkeypatch.setattr(
            connections_route,
            "build_connection_validator",
            lambda: StubValidator(),
        )

        client = TestClient(create_app())
        response = client.post(
            f"/api/workspaces/{workspace_id}/connections",
            headers=_auth_headers(user_id, workspace_id),
            json={
                "name": "Warehouse",
                "host": "warehouse.internal",
                "port": 5432,
                "database_name": "analytics",
                "username": "writer",
                "password": "super-secret",
            },
        )

        assert response.status_code == 400
        assert response.json()["code"] == "ReadOnlyRoleRequired"
    finally:
        run_db(_cleanup_workspace_member(workspace_id, user_id))


def test_connection_probe_endpoint_surfaces_readable_schemas(monkeypatch) -> None:
    """The ``/{connection_id}/test`` re-probe surfaces ``readable_schemas``
    on the response, and the cached row it writes via ``save_health`` never
    exposes it — there is nothing to migrate because nothing is persisted.
    """
    _configure_dev_master_key(monkeypatch)
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    try:
        connection = run_db(
            create_connection(
                workspace_id,
                ConnectionDraft(
                    name="Warehouse",
                    host="warehouse.internal",
                    port=5432,
                    database_name="analytics",
                    username="readonly",
                    password="super-secret",
                ),
            )
        )

        import backend.api.routes.connections as connections_route
        from backend.query.connection_health import (
            ConnectionHealthStatus,
            HealthVerdict,
        )

        class StubProber:
            async def probe(self, target: object) -> HealthVerdict:
                del target
                return HealthVerdict(
                    ok=True,
                    health=ConnectionHealthStatus.OK,
                    latency_ms=42,
                    server_version="16.2",
                    is_read_only=True,
                    table_count=7,
                    readable_schemas=("gold", "public"),
                )

        monkeypatch.setattr(
            connections_route,
            "build_connection_health_prober",
            lambda: StubProber(),
        )

        client = TestClient(create_app())
        response = client.post(
            f"/api/workspaces/{workspace_id}/connections/{connection.id}/test",
            headers=_auth_headers(user_id, workspace_id),
        )

        assert response.status_code == 200
        assert response.json()["readable_schemas"] == ["gold", "public"]
        assert response.json()["table_count"] == 7

        listed = client.get(
            f"/api/workspaces/{workspace_id}/connections",
            headers=_auth_headers(user_id, workspace_id),
        )
        assert listed.status_code == 200
        # save_health's cache round-trip only ever wrote health/latency/
        # server_version/error fields; readable_schemas was never one of
        # them and the connection list response confirms it isn't leaking
        # in from anywhere else either.
        assert "readable_schemas" not in listed.json()[0]
    finally:
        run_db(_cleanup_workspace_member(workspace_id, user_id))


def test_member_can_list_but_cannot_create_connections(monkeypatch) -> None:
    _configure_dev_master_key(monkeypatch)
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="member"))
    try:
        run_db(
            create_connection(
                workspace_id,
                ConnectionDraft(
                    name="Warehouse",
                    host="warehouse.internal",
                    port=5432,
                    database_name="analytics",
                    username="readonly",
                    password="super-secret",
                ),
            )
        )

        client = TestClient(create_app())

        listed = client.get(
            f"/api/workspaces/{workspace_id}/connections",
            headers=_auth_headers(user_id, workspace_id),
        )
        denied = client.post(
            f"/api/workspaces/{workspace_id}/connections",
            headers=_auth_headers(user_id, workspace_id),
            json={
                "name": "Other",
                "host": "other.internal",
                "port": 5432,
                "database_name": "analytics",
                "username": "readonly",
                "password": "super-secret",
            },
        )

        assert listed.status_code == 200
        assert [item["name"] for item in listed.json()] == ["Warehouse"]
        assert denied.status_code == 403
    finally:
        run_db(_cleanup_workspace_member(workspace_id, user_id))


def test_connection_detail_renders_without_touching_the_customer_database(
    monkeypatch,
) -> None:
    """The page this endpoint backs exists to explain a *broken* connection.

    If it needed the customer database to answer, it would fail exactly when
    it matters, so the guard here is blunt: any attempt to open an asyncpg
    connection during the request fails the test.
    """
    _configure_dev_master_key(monkeypatch)
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    try:
        created = run_db(
            create_connection(
                workspace_id,
                ConnectionDraft(
                    name="Warehouse",
                    host="warehouse.internal",
                    port=5432,
                    database_name="analytics",
                    username="readonly",
                    password="super-secret",
                ),
            )
        )

        import asyncpg  # type: ignore[import-untyped]

        real_connect = asyncpg.connect

        async def _guarded_connect(*args, **kwargs):
            # EtchBI's own metadata store is asyncpg too, so the guard has to
            # name the customer host rather than ban connecting outright.
            if kwargs.get("host") == "warehouse.internal":
                raise AssertionError(
                    "connection detail opened a socket to the customer database"
                )
            return await real_connect(*args, **kwargs)

        monkeypatch.setattr(asyncpg, "connect", _guarded_connect)

        client = TestClient(create_app())
        response = client.get(
            f"/api/workspaces/{workspace_id}/connections/{created.id}",
            headers=_auth_headers(user_id, workspace_id),
        )

        assert response.status_code == 200
        body = response.json()
        assert body["connection"]["name"] == "Warehouse"
        assert body["datasets"] == []
        assert body["blast_radius"] == {
            "dataset_count": 0,
            "dashboard_count": 0,
            "pin_count": 0,
            "failed_pin_refresh_count": 0,
        }
        # A never-probed connection reports an honest empty history rather
        # than an invented run of successes.
        assert body["probes"]["total_probes"] == 0
        assert body["probes"]["failing_since"] is None
        assert body["probes"]["consecutive_failures"] == 0
        assert len(body["probes"]["buckets"]) > 0
        assert body["credentials_updated_at"] is None
        assert "password" not in body["connection"]
        # Seeded through the storage layer, which writes no audit row — so an
        # empty feed here is the honest answer, not a swallowed error. The
        # audit-backed path is asserted below.
        assert body["activity"] == []
    finally:
        run_db(_cleanup_workspace_member(workspace_id, user_id))


def test_connection_detail_filters_datasets_and_reports_effective_chat_grants(
    monkeypatch,
) -> None:
    _configure_dev_master_key(monkeypatch)
    workspace_id = uuid.uuid4()
    admin_user_id = uuid.uuid4()
    member_user_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, admin_user_id, role="admin"))
    run_db(
        _seed_additional_workspace_member(
            workspace_id,
            member_user_id,
            role="member",
        )
    )
    try:
        created = run_db(
            create_connection(
                workspace_id,
                ConnectionDraft(
                    name="Warehouse",
                    host="warehouse.internal",
                    port=5432,
                    database_name="analytics",
                    username="readonly",
                    password="super-secret",
                ),
            )
        )
        visible_dataset_id = uuid.uuid4()
        hidden_dataset_id = uuid.uuid4()
        run_db(
            _insert_dataset(
                workspace_id,
                created.id,
                visible_dataset_id,
                table_name="orders",
            )
        )
        run_db(
            _insert_dataset(
                workspace_id,
                created.id,
                hidden_dataset_id,
                table_name="customers",
            )
        )
        run_db(
            _insert_dataset_grant(
                workspace_id,
                visible_dataset_id,
                member_user_id,
                can_chat=False,
            )
        )

        client = TestClient(create_app())
        member_response = client.get(
            f"/api/workspaces/{workspace_id}/connections/{created.id}",
            headers=_auth_headers(member_user_id, workspace_id),
        )
        admin_response = client.get(
            f"/api/workspaces/{workspace_id}/connections/{created.id}",
            headers=_auth_headers(admin_user_id, workspace_id),
        )

        assert member_response.status_code == 200
        assert [item["id"] for item in member_response.json()["datasets"]] == [
            str(visible_dataset_id)
        ]
        assert member_response.json()["datasets"][0]["can_chat"] is False
        assert member_response.json()["blast_radius"]["dataset_count"] == 1
        assert member_response.json()["connection"]["dataset_count"] == 1

        assert admin_response.status_code == 200
        assert {item["id"] for item in admin_response.json()["datasets"]} == {
            str(visible_dataset_id),
            str(hidden_dataset_id),
        }
        assert all(
            item["can_chat"] is True for item in admin_response.json()["datasets"]
        )
        assert admin_response.json()["connection"]["dataset_count"] == 2
    finally:
        run_db(_cleanup_workspace_member(workspace_id, admin_user_id))
        run_db(_cleanup_workspace_member(workspace_id, member_user_id))


def test_connection_detail_surfaces_credential_rotation_from_the_audit_log(
    monkeypatch,
) -> None:
    """A rotation that broke a connection has to stay visible.

    It is also what lets the verdict tell a network failure from an auth one,
    so it is read from the append-only audit log rather than a mutable column.
    """
    _configure_dev_master_key(monkeypatch)
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    try:
        created = run_db(
            create_connection(
                workspace_id,
                ConnectionDraft(
                    name="Warehouse",
                    host="warehouse.internal",
                    port=5432,
                    database_name="analytics",
                    username="readonly",
                    password="super-secret",
                ),
            )
        )
        run_db(
            record_audit_event(
                workspace_id=workspace_id,
                actor_user_id=user_id,
                event_type="connection.credentials_rotated",
                target_type="connection",
                target_id=str(created.id),
                payload={"name": "Warehouse"},
            )
        )

        client = TestClient(create_app())
        response = client.get(
            f"/api/workspaces/{workspace_id}/connections/{created.id}",
            headers=_auth_headers(user_id, workspace_id),
        )

        assert response.status_code == 200
        body = response.json()
        assert body["credentials_updated_at"] is not None
        assert "Credentials updated" in [
            event["headline"] for event in body["activity"]
        ]
    finally:
        run_db(_cleanup_workspace_member(workspace_id, user_id))


def test_refresh_pins_queues_one_job_per_live_pin(monkeypatch) -> None:
    """The page's "Refresh all" reports jobs queued, not success.

    The refresh itself is the worker's job, so the endpoint's only promise is
    that it enqueued — a connection with nothing on it honestly queues zero
    rather than reporting a refresh that never happened.
    """
    _configure_dev_master_key(monkeypatch)
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    try:
        created = run_db(
            create_connection(
                workspace_id,
                ConnectionDraft(
                    name="Warehouse",
                    host="warehouse.internal",
                    port=5432,
                    database_name="analytics",
                    username="readonly",
                    password="super-secret",
                ),
            )
        )
        client = TestClient(create_app())

        empty = client.post(
            f"/api/workspaces/{workspace_id}/connections/{created.id}/refresh-pins",
            headers=_auth_headers(user_id, workspace_id),
        )
        missing = client.post(
            f"/api/workspaces/{workspace_id}/connections/{uuid.uuid4()}/refresh-pins",
            headers=_auth_headers(user_id, workspace_id),
        )

        assert empty.status_code == 202
        assert empty.json() == {"queued": 0}
        assert missing.status_code == 404
    finally:
        run_db(_cleanup_workspace_member(workspace_id, user_id))


def test_refresh_pins_intersects_member_dataset_grants(monkeypatch) -> None:
    """Bulk and per-row refresh cannot cross a Member's Dataset boundary."""
    _configure_dev_master_key(monkeypatch)
    workspace_id = uuid.uuid4()
    member_id = uuid.uuid4()
    pin_ids: list[uuid.UUID] = []
    run_db(_seed_workspace_member(workspace_id, member_id, role="member"))
    try:
        created = run_db(
            create_connection(
                workspace_id,
                ConnectionDraft(
                    name="Warehouse",
                    host="warehouse.internal",
                    port=5432,
                    database_name="analytics",
                    username="readonly",
                    password="super-secret",
                ),
            )
        )
        visible_dataset_id = uuid.uuid4()
        hidden_dataset_id = uuid.uuid4()
        run_db(_insert_dataset(workspace_id, created.id, visible_dataset_id))
        run_db(
            _insert_dataset(
                workspace_id,
                created.id,
                hidden_dataset_id,
                table_name="hidden_orders",
            )
        )
        run_db(
            _insert_dataset_grant(
                workspace_id,
                visible_dataset_id,
                member_id,
                can_chat=False,
            )
        )
        visible_pin_id = run_db(_insert_pin(workspace_id, visible_dataset_id))
        hidden_pin_id = run_db(_insert_pin(workspace_id, hidden_dataset_id))
        pin_ids.extend([visible_pin_id, hidden_pin_id])

        client = TestClient(create_app())
        direct_hidden = client.post(
            f"/api/workspaces/{workspace_id}/connections/{created.id}/refresh-pins",
            params={"dataset_id": str(hidden_dataset_id)},
            headers=_auth_headers(member_id, workspace_id),
        )
        bulk = client.post(
            f"/api/workspaces/{workspace_id}/connections/{created.id}/refresh-pins",
            headers=_auth_headers(member_id, workspace_id),
        )

        assert direct_hidden.status_code == 403
        assert bulk.status_code == 202
        assert bulk.json() == {"queued": 1}
        assert run_db(_pin_refresh_started_at(visible_pin_id)) is not None
        assert run_db(_pin_refresh_started_at(hidden_pin_id)) is None
    finally:
        run_db(_delete_refresh_jobs_for_pins(pin_ids))
        run_db(_cleanup_workspace_member(workspace_id, member_id))


def test_connection_detail_404s_for_another_workspaces_connection(monkeypatch) -> None:
    """ "Gone" and "your session is dead" are deliberately different answers.

    The old page collapsed "gone", "not yours" and a dropped request into one
    string ("Connection not found."), so a lapsed session told the user their
    database had been deleted. Keeping them distinct is the point.

    UX-016 sharpened the second answer from a plain 403 to a typed 401. Asking
    for a Workspace you hold no membership in is a *session* condition, not a
    capability one, so it now raises `SessionInvalidError` and the frontend
    runs recovery instead of rendering a page-local "refused". 403 has not
    disappeared — it is still what an ACTIVE member whose role lacks the
    capability receives (see
    api/tests/test_membership_revoked_denials_api.py, which pins both halves).

    Note this branch is only reachable via the explicit-header auth path used
    here, where the claimed Workspace and the path agree by construction. With
    a real signed cookie the Workspace comes from the cookie, so a mismatched
    path is refused by `require_workspace_scope` before this ever runs — which
    means in production, arriving here genuinely does mean the session's own
    Workspace membership is gone.
    """
    _configure_dev_master_key(monkeypatch)
    workspace_id = uuid.uuid4()
    other_workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    other_user_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    run_db(_seed_workspace_member(other_workspace_id, other_user_id, role="admin"))
    try:
        created = run_db(
            create_connection(
                other_workspace_id,
                ConnectionDraft(
                    name="Elsewhere",
                    host="elsewhere.internal",
                    port=5432,
                    database_name="analytics",
                    username="readonly",
                    password="super-secret",
                ),
            )
        )
        client = TestClient(create_app())

        # Same workspace scope, connection belongs to another workspace: gone.
        missing = client.get(
            f"/api/workspaces/{workspace_id}/connections/{created.id}",
            headers=_auth_headers(user_id, workspace_id),
        )
        # A workspace the caller holds no membership in: a dead session,
        # not "not found" and not a capability denial.
        refused = client.get(
            f"/api/workspaces/{other_workspace_id}/connections/{created.id}",
            headers=_auth_headers(user_id, other_workspace_id),
        )

        assert missing.status_code == 404
        assert refused.status_code == 401
        assert refused.json()["code"] == "membership_revoked"
    finally:
        run_db(_cleanup_workspace_member(workspace_id, user_id))
        run_db(_cleanup_workspace_member(other_workspace_id, other_user_id))


def test_relation_columns_endpoint_returns_catalog_columns(monkeypatch) -> None:
    _configure_dev_master_key(monkeypatch)
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    try:
        created = run_db(
            create_connection(
                workspace_id,
                ConnectionDraft(
                    name="Warehouse",
                    host="warehouse.internal",
                    port=5432,
                    database_name="analytics",
                    username="readonly",
                    password="super-secret",
                ),
            )
        )

        import backend.api.routes.connections as connections_route
        from backend.query.schema_browser import Column

        captured: dict[str, object] = {}

        async def _stub_list_columns(
            workspace_id_arg, connection_id_arg, schema_name, table_name
        ):
            captured["schema_name"] = schema_name
            captured["table_name"] = table_name
            return [
                Column(
                    name="order_id",
                    data_type="uuid",
                    is_nullable=False,
                    column_default=None,
                ),
                Column(
                    name="shipped_at",
                    data_type="timestamp with time zone",
                    is_nullable=True,
                    column_default=None,
                ),
            ]

        monkeypatch.setattr(connections_route, "list_columns", _stub_list_columns)

        client = TestClient(create_app())
        response = client.get(
            f"/api/workspaces/{workspace_id}/connections/{created.id}"
            "/schema/public/shipments",
            headers=_auth_headers(user_id, workspace_id),
        )
        missing = client.get(
            f"/api/workspaces/{workspace_id}/connections/{uuid.uuid4()}"
            "/schema/public/shipments",
            headers=_auth_headers(user_id, workspace_id),
        )

        assert response.status_code == 200
        assert response.json() == {
            "columns": [
                {"name": "order_id", "data_type": "uuid", "is_nullable": False},
                {
                    "name": "shipped_at",
                    "data_type": "timestamp with time zone",
                    "is_nullable": True,
                },
            ]
        }
        assert captured == {"schema_name": "public", "table_name": "shipments"}
        assert missing.status_code == 404
    finally:
        run_db(_cleanup_workspace_member(workspace_id, user_id))


def test_delete_and_privilege_snippet_endpoints_work(monkeypatch) -> None:
    _configure_dev_master_key(monkeypatch)
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    try:
        created = run_db(
            create_connection(
                workspace_id,
                ConnectionDraft(
                    name="Warehouse",
                    host="warehouse.internal",
                    port=5432,
                    database_name="analytics",
                    username="readonly",
                    password="super-secret",
                ),
            )
        )
        client = TestClient(create_app())

        snippet = client.get(
            (
                f"/api/workspaces/{workspace_id}/connections/privilege-snippet"
                "?database_name=analytics&role_name=etchbi_readonly"
            ),
            headers=_auth_headers(user_id, workspace_id),
        )
        deleted = client.delete(
            f"/api/workspaces/{workspace_id}/connections/{created.id}",
            headers=_auth_headers(user_id, workspace_id),
        )

        assert snippet.status_code == 200
        assert "etchbi_readonly" in snippet.json()["sql"]
        assert "analytics" in snippet.json()["sql"]
        assert deleted.status_code == 204

        entries = run_db(list_audit_log_for_workspace(workspace_id))
        assert [entry.event_type for entry in entries] == ["connection.deleted"]
    finally:
        run_db(_cleanup_workspace_member(workspace_id, user_id))


def test_removal_impact_matches_seeded_storage_exactly(monkeypatch) -> None:
    _configure_dev_master_key(monkeypatch)
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    job_ids: list[uuid.UUID] = []
    try:
        created = run_db(
            create_connection(
                workspace_id,
                ConnectionDraft(
                    name="Warehouse",
                    host="warehouse.internal",
                    port=5432,
                    database_name="analytics",
                    username="readonly",
                    password="super-secret",
                ),
            )
        )
        dataset_id = uuid.uuid4()
        run_db(_insert_dataset(workspace_id, created.id, dataset_id))
        run_db(_insert_conversation(workspace_id, dataset_id))
        run_db(_insert_pin(workspace_id, dataset_id))
        run_db(_insert_dashboard(workspace_id, dataset_id))
        job_ids.append(run_db(_insert_job(dataset_id=dataset_id)))

        client = TestClient(create_app())
        response = client.get(
            f"/api/workspaces/{workspace_id}/connections/{created.id}/removal-impact",
            headers=_auth_headers(user_id, workspace_id),
        )

        assert response.status_code == 200
        assert response.json() == {
            "connection_id": str(created.id),
            "dataset_count": 1,
            "conversation_count": 1,
            "pin_count": 1,
            "dashboard_count": 1,
            "active_job_count": 1,
            "has_dependents": True,
        }
    finally:
        run_db(_delete_jobs(job_ids))
        run_db(_cleanup_workspace_member(workspace_id, user_id))


def test_removal_impact_for_unknown_connection_is_404(monkeypatch) -> None:
    _configure_dev_master_key(monkeypatch)
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    try:
        client = TestClient(create_app())
        response = client.get(
            f"/api/workspaces/{workspace_id}/connections/{uuid.uuid4()}/removal-impact",
            headers=_auth_headers(user_id, workspace_id),
        )
        assert response.status_code == 404
    finally:
        run_db(_cleanup_workspace_member(workspace_id, user_id))


def test_delete_blocked_when_dependents_exist_and_deletes_nothing(
    monkeypatch,
) -> None:
    """The defect this guard closes: an ordinary DELETE used to hard-delete
    the Connection and let ON DELETE CASCADE take the whole descendant graph
    with it — Dataset, Conversation, Pin, and Dashboard all destroyed — while
    the confirmation dialog claimed only Datasets were affected. After the
    fix, DELETE must return 409 with the named machine-readable reason and
    every seeded row must still exist afterwards.
    """
    _configure_dev_master_key(monkeypatch)
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    job_ids: list[uuid.UUID] = []
    try:
        created = run_db(
            create_connection(
                workspace_id,
                ConnectionDraft(
                    name="Warehouse",
                    host="warehouse.internal",
                    port=5432,
                    database_name="analytics",
                    username="readonly",
                    password="super-secret",
                ),
            )
        )
        dataset_id = uuid.uuid4()
        run_db(_insert_dataset(workspace_id, created.id, dataset_id))
        run_db(_insert_conversation(workspace_id, dataset_id))
        run_db(_insert_pin(workspace_id, dataset_id))
        run_db(_insert_dashboard(workspace_id, dataset_id))
        job_ids.append(run_db(_insert_job(dataset_id=dataset_id)))

        client = TestClient(create_app())
        response = client.delete(
            f"/api/workspaces/{workspace_id}/connections/{created.id}",
            headers=_auth_headers(user_id, workspace_id),
        )

        assert response.status_code == 409
        body = response.json()["detail"]
        assert body["reason"] == "connection_has_dependents"
        assert body["dependents"] == {
            "dataset_count": 1,
            "conversation_count": 1,
            "pin_count": 1,
            "dashboard_count": 1,
            "active_job_count": 1,
        }

        # Nothing was deleted: the connection and every descendant survive.
        assert run_db(_row_exists("connections", created.id)) is True
        assert run_db(_row_exists("datasets", dataset_id)) is True
        conversation_ids = run_db(
            _select_ids("conversations", "dataset_id", dataset_id)
        )
        pin_ids = run_db(_select_ids("pins", "dataset_id", dataset_id))
        dashboard_ids = run_db(_select_ids("dashboards", "dataset_id", dataset_id))
        assert len(conversation_ids) == 1
        assert len(pin_ids) == 1
        assert len(dashboard_ids) == 1
    finally:
        run_db(_delete_jobs(job_ids))
        run_db(_cleanup_workspace_member(workspace_id, user_id))


def test_delete_succeeds_for_dependency_free_connection(monkeypatch) -> None:
    """Guard against over-blocking: a Connection with no Datasets at all
    must still hard-delete successfully.
    """
    _configure_dev_master_key(monkeypatch)
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    try:
        created = run_db(
            create_connection(
                workspace_id,
                ConnectionDraft(
                    name="Warehouse",
                    host="warehouse.internal",
                    port=5432,
                    database_name="analytics",
                    username="readonly",
                    password="super-secret",
                ),
            )
        )

        client = TestClient(create_app())
        response = client.delete(
            f"/api/workspaces/{workspace_id}/connections/{created.id}",
            headers=_auth_headers(user_id, workspace_id),
        )

        assert response.status_code == 204
        assert run_db(_row_exists("connections", created.id)) is False
    finally:
        run_db(_cleanup_workspace_member(workspace_id, user_id))


def test_blocked_removal_audit_has_no_credential_material(monkeypatch) -> None:
    _configure_dev_master_key(monkeypatch)
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    job_ids: list[uuid.UUID] = []
    try:
        created = run_db(
            create_connection(
                workspace_id,
                ConnectionDraft(
                    name="Warehouse",
                    host="warehouse-secret-host.internal",
                    port=5432,
                    database_name="analytics",
                    username="etchbi_reader",
                    password="super-secret-password",
                ),
            )
        )
        dataset_id = uuid.uuid4()
        run_db(_insert_dataset(workspace_id, created.id, dataset_id))
        run_db(_insert_pin(workspace_id, dataset_id))
        job_ids.append(run_db(_insert_job(dataset_id=dataset_id)))

        client = TestClient(create_app())
        response = client.delete(
            f"/api/workspaces/{workspace_id}/connections/{created.id}",
            headers=_auth_headers(user_id, workspace_id),
        )
        assert response.status_code == 409

        entries = run_db(list_audit_log_for_workspace(workspace_id))
        blocked = next(
            entry
            for entry in entries
            if entry.event_type == "connection.removal_blocked"
        )

        assert blocked.payload["reason"] == "connection_has_dependents"
        assert blocked.payload["dataset_count"] == 1
        assert blocked.payload["pin_count"] == 1
        assert blocked.payload["active_job_count"] == 1

        serialized_payload = json.dumps(blocked.payload)
        assert "warehouse-secret-host.internal" not in serialized_payload
        assert "etchbi_reader" not in serialized_payload
        assert "super-secret-password" not in serialized_payload
        assert "host" not in blocked.payload
        assert "username" not in blocked.payload
        assert "password" not in blocked.payload
        assert "database_name" not in blocked.payload
    finally:
        run_db(_delete_jobs(job_ids))
        run_db(_cleanup_workspace_member(workspace_id, user_id))


def test_starrocks_tls_policy_and_ca_validation(monkeypatch) -> None:
    from unittest.mock import AsyncMock

    from backend.api.routes import connections as routes

    _configure_dev_master_key(monkeypatch)
    workspace_id, user_id = uuid.uuid4(), uuid.uuid4()
    run_db(_seed_workspace_member(workspace_id, user_id, role="admin"))
    try:
        validator = AsyncMock()
        validator.validate.return_value = ValidationResult(status=ValidationStatus.OK)
        monkeypatch.setattr(routes, "build_connection_validator", lambda: validator)
        client = TestClient(create_app())
        endpoint = f"/api/workspaces/{workspace_id}/connections"
        headers = _auth_headers(user_id, workspace_id)
        draft = dict(
            name="Reader",
            host="db",
            database_name="core",
            username="reader",
            password="secret",
            port=9030,
            engine="starrocks",
            tls=True,
        )
        invalid = "-----BEGIN CERTIFICATE-----\nBAD\n-----END CERTIFICATE-----"
        for options in [
            {"tls_ca_pem": ""},
            {"tls_ca_pem": invalid},
            {"tls_ca_pem": "x" * 65537},
            {"tls_mode": "required", "tls_ca_pem": invalid},
            {"engine": "postgresql", "tls_mode": "required"},
        ]:
            response = client.post(endpoint, headers=headers, json={**draft, **options})
            assert response.status_code == 422
            assert "secret" not in response.text
        validator.validate.assert_not_awaited()
        created = client.post(
            endpoint, headers=headers, json={**draft, "tls_mode": "required"}
        )
        assert created.status_code == 201
        assert created.json()["tls_mode"] == "required"
        assert created.json()["tls"] is False
        assert validator.validate.await_args.args[0].tls_mode == "required"
    finally:
        run_db(_cleanup_workspace_member(workspace_id, user_id))
