from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from fastapi import Request
from pydantic import ValidationError

from backend.api.routes import connections as routes
from backend.query.connection_health import HealthVerdict, ProbeOutcome, build_verdict
from backend.query.connection_validator import ValidationResult, ValidationStatus
from backend.shared.errors import PermissionDenied
from backend.storage import audit_log
from backend.storage.connections import (
    EMPTY_CONNECTION_USAGE_STATS,
    StoredConnection,
    StoredConnectionSecret,
)


def _connection() -> StoredConnection:
    return StoredConnection(
        id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        name="Warehouse",
        host="db.example",
        port=9030,
        database_name="analytics",
        username="reader",
        is_sample=False,
        health_status="untested",
        health_latency_ms=None,
        health_checked_at=None,
        health_server_version=None,
        health_error_code=None,
        health_error_detail=None,
        created_at=datetime.now(UTC),
        engine="starrocks",
        tls=True,
    )


def _draft() -> dict[str, str | int]:
    return {
        "name": "Warehouse",
        "host": "db.example",
        "port": 9030,
        "database_name": "analytics",
        "username": "reader",
        "password": "secret",
    }


@pytest.mark.asyncio
async def test_starrocks_draft_uses_tls_by_default_and_saves_it(monkeypatch) -> None:
    connection = _connection()
    validator = AsyncMock()
    validator.validate.return_value = ValidationResult(status=ValidationStatus.OK)
    prober = AsyncMock()
    prober.probe.return_value = build_verdict(ProbeOutcome(ValidationStatus.OK, 10))
    monkeypatch.setattr(routes, "build_connection_validator", lambda: validator)
    monkeypatch.setattr(routes, "build_connection_health_prober", lambda: prober)
    create = AsyncMock(return_value=connection)
    monkeypatch.setattr(routes, "create", create)
    monkeypatch.setattr(audit_log, "record", AsyncMock())

    payload = routes.ConnectionCreateRequest.model_validate(
        {**_draft(), "engine": "starrocks"}
    )
    await routes.test_connection_draft(connection.workspace_id, payload)
    response = await routes.create_connection(
        connection.workspace_id, payload, Request({"type": "http"})
    )

    target = validator.validate.await_args.args[0]
    prober.probe.assert_awaited_once_with(target)
    assert target.engine == "starrocks" and target.tls is True
    assert create.await_args is not None
    stored_draft = create.await_args.args[1]
    assert stored_draft.engine == "starrocks" and stored_draft.tls is True
    assert response.engine == "starrocks" and response.tls is True
    assert "secret" not in response.model_dump_json()


@pytest.mark.asyncio
async def test_saved_probe_uses_starrocks_engine_and_tls_opt_out(monkeypatch) -> None:
    connection = replace(_connection(), tls=False)
    secret = StoredConnectionSecret(
        id=connection.id,
        workspace_id=connection.workspace_id,
        name=connection.name,
        host=connection.host,
        port=connection.port,
        database_name=connection.database_name,
        username=connection.username,
        password="secret",
        created_at=connection.created_at,
        engine=connection.engine,
        tls=connection.tls,
    )
    prober = AsyncMock()
    verdict = build_verdict(ProbeOutcome(ValidationStatus.OK, 10))
    prober.probe.return_value = verdict
    save_health = AsyncMock()
    monkeypatch.setattr(routes, "get_public", AsyncMock(return_value=connection))
    monkeypatch.setattr(routes, "get_connection", AsyncMock(return_value=secret))
    monkeypatch.setattr(routes, "build_connection_health_prober", lambda: prober)
    monkeypatch.setattr(routes, "save_health", save_health)

    response = await routes.test_connection(connection.workspace_id, connection.id)

    target = prober.probe.await_args.args[0]
    assert target.engine == "starrocks" and target.tls is False
    save_health.assert_awaited_once_with(
        connection.workspace_id,
        connection.id,
        verdict,
        expected_revision=secret.credential_revision,
    )
    assert response.ok


@pytest.mark.asyncio
async def test_file_connection_routes_hide_credentials_and_block_mutations(
    monkeypatch,
) -> None:
    connection = replace(
        _connection(), engine="file", tls=False, health_error_detail="internal reader"
    )
    workspace_id, connection_id = connection.workspace_id, connection.id
    request = Request({"type": "http"})
    monkeypatch.setattr(routes, "get_public", AsyncMock(return_value=connection))
    for method in (
        "get_connection",
        "update_credentials",
        "delete",
        "compute_removal_impact",
    ):
        monkeypatch.setattr(
            routes, method, AsyncMock(side_effect=AssertionError(method))
        )

    with pytest.raises(PermissionDenied):
        await routes.patch_connection(
            workspace_id,
            connection_id,
            routes.ConnectionUpdateRequest(host="another"),
            request,
        )
    with pytest.raises(PermissionDenied):
        await routes.delete_connection(workspace_id, connection_id, request)
    with pytest.raises(PermissionDenied):
        await routes.test_connection(workspace_id, connection_id)
    with pytest.raises(PermissionDenied):
        await routes.get_connection_schema(workspace_id, connection_id)

    response = routes.ConnectionResponse.from_stored(
        connection, EMPTY_CONNECTION_USAGE_STATS
    )
    assert response.engine == "file"
    assert (
        response.host,
        response.port,
        response.database_name,
        response.username,
    ) == ("", 0, "", "")
    assert response.error_detail is None


def test_engine_defaults_and_restrictions() -> None:
    payload = routes.ConnectionCreateRequest.model_validate(_draft())
    assert payload.target().engine == "postgresql" and payload.target().tls is True
    plain = routes.ConnectionCreateRequest.model_validate({**_draft(), "tls": False})
    assert plain.target().tls is False
    with pytest.raises(ValidationError):
        routes.ConnectionCreateRequest.model_validate({**_draft(), "engine": "file"})
    with pytest.raises(ValidationError):
        routes.ConnectionUpdateRequest.model_validate({"engine": "starrocks"})


@pytest.mark.asyncio
async def test_starrocks_privilege_snippet_uses_starrocks_grants() -> None:
    snippet = await routes.get_privilege_snippet(
        uuid.uuid4(), "sales-data", "etchbi_reader", engine="starrocks"
    )
    assert (
        "GRANT SELECT ON ALL TABLES IN DATABASE `sales-data` "
        "TO USER `etchbi_reader`@'%'"
        in snippet.sql
    )
    assert "GRANT SELECT ON ALL VIEWS IN DATABASE `sales-data`" in snippet.sql


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status",
    [
        ValidationStatus.READ_WRITE_ROLE,
        ValidationStatus.AUTH_FAILED,
        ValidationStatus.MISSING_SELECT_PRIVILEGE,
    ],
)
async def test_rotation_rejects_invalid_reader_before_changing_credentials(
    monkeypatch, status
) -> None:
    from backend.shared.errors import ConnectionValidationFailed, ReadOnlyRoleRequired

    connection = _connection()
    monkeypatch.setattr(routes, "get_public", AsyncMock(return_value=connection))
    update = AsyncMock()
    monkeypatch.setattr(routes, "update_credentials", update)
    prober = AsyncMock()
    prober.probe.return_value = build_verdict(ProbeOutcome(status, 1))
    monkeypatch.setattr(routes, "build_connection_health_prober", lambda: prober)
    request = Request({"type": "http"})
    with pytest.raises(ConnectionValidationFailed, match="password"):
        await routes.patch_connection(
            connection.workspace_id,
            connection.id,
            routes.ConnectionUpdateRequest(host="another"),
            request,
        )
    prober.probe.assert_not_called()
    with pytest.raises((ConnectionValidationFailed, ReadOnlyRoleRequired)):
        await routes.patch_connection(
            connection.workspace_id,
            connection.id,
            routes.ConnectionUpdateRequest(password="replacement"),
            request,
        )
    prober.probe.assert_awaited_once()
    assert prober.probe.await_args.args[0].tls is True
    assert "replacement" not in repr(prober.probe.await_args.args[0])
    update.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("delayed", ["move", "password", "probe"])
async def test_delayed_connection_check_cannot_overwrite_a_newer_target(
    monkeypatch: pytest.MonkeyPatch, delayed: str
) -> None:
    import asyncio
    from datetime import timedelta

    import httpx

    from backend.api.app import create_app
    from backend.api.tests.test_connections_api import (
        _auth_headers,
        _cleanup_workspace_member,
        _seed_workspace_member,
    )
    from backend.query.connection_validator import ConnectionTarget
    from backend.storage import connection_probes, connections

    workspace, actor = uuid.uuid4(), uuid.uuid4()
    await _seed_workspace_member(workspace, actor, role="admin")
    started, release = asyncio.Event(), asyncio.Event()
    try:
        connection = await connections.create(
            workspace,
            connections.ConnectionDraft(
                "Warehouse",
                "old.example",
                9030,
                "gold",
                "reader",
                "probe",
                engine="starrocks",
            ),
        )

        async def probe(target: ConnectionTarget) -> HealthVerdict:
            if target.password == delayed:
                started.set()
                await release.wait()
                return build_verdict(ProbeOutcome(ValidationStatus.OK, 2500))
            return build_verdict(ProbeOutcome(ValidationStatus.OK, 7))

        prober = AsyncMock()
        prober.probe.side_effect = probe
        monkeypatch.setattr(routes, "build_connection_health_prober", lambda: prober)
        changes = {
            "move": {"host": "new.example", "password": "move"},
            "password": {"password": "password"},
        }
        winner = "password" if delayed == "move" else "move"
        path = f"/api/workspaces/{workspace}/connections/{connection.id}"
        async with (
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=create_app()),
                base_url="http://test",
                headers=_auth_headers(actor, workspace),
            ) as client,
            asyncio.timeout(10),
        ):
            first = asyncio.create_task(
                client.post(f"{path}/test")
                if delayed == "probe"
                else client.patch(path, json=changes[delayed])
            )
            try:
                await started.wait()
                response = await client.patch(path, json=changes[winner])
            finally:
                release.set()
                late = await first

        assert response.status_code == 200, response.text
        assert response.json()["latency_ms"] == 7
        assert "credential_revision" not in response.json()
        assert late.status_code == 409, late.text
        assert late.json()["code"] == "ConnectionChanged"
        stored = await connections.get(workspace, connection.id)
        assert stored and stored.password == winner
        assert stored.host == changes[winner].get("host", "old.example")
        public = await connections.get_public(workspace, connection.id)
        assert public and public.health_status == "ok" and public.health_latency_ms == 7
        history = await connection_probes.recent(
            connection.id, since=datetime.now(UTC) - timedelta(minutes=1)
        )
        assert [sample.latency_ms for sample in history] == [7]
    finally:
        await _cleanup_workspace_member(workspace, actor)


@pytest.mark.asyncio
@pytest.mark.parametrize("engine", ["postgresql", "starrocks"])
async def test_missing_select_recovery_keeps_the_existing_account(
    engine: routes.DatabaseEngine,
) -> None:
    snippet = await routes.get_privilege_snippet(
        uuid.uuid4(),
        "analytics",
        "existing-reader",
        engine=engine,
        existing_reader=True,
    )
    assert "GRANT SELECT ON TABLE" in snippet.sql
    assert "existing-reader" in snippet.sql and "your_table" in snippet.sql
    assert "CREATE ROLE" not in snippet.sql and "ALL TABLES" not in snippet.sql
    assert ("GRANT USAGE" in snippet.sql) == (engine == "postgresql")


@pytest.mark.asyncio
@pytest.mark.parametrize("engine", ["postgresql", "starrocks"])
async def test_saved_missing_select_and_recovery(
    monkeypatch: pytest.MonkeyPatch, engine: str
) -> None:
    import httpx
    from sqlalchemy import text

    from backend.api.app import create_app
    from backend.api.tests.test_connections_api import (
        _auth_headers,
        _cleanup_workspace_member,
        _seed_workspace_member,
    )
    from backend.shared.db import metadata_session
    from backend.storage import connections

    workspace, actor = uuid.uuid4(), uuid.uuid4()
    await _seed_workspace_member(workspace, actor, role="admin")
    try:
        conn = await connections.create(
            workspace,
            connections.ConnectionDraft(
                "Sales", "db.example", 5432, "gold", "reader", "pw", engine=engine
            ),
        )
        async with metadata_session() as session, session.begin():
            await session.execute(
                text(
                    "UPDATE connections SET health_status = 'slow', "
                    "health_error_code = 'missing_select_privilege' "
                    "WHERE id = :id AND workspace_id = :ws"
                ),
                {"id": conn.id, "ws": workspace},
            )
        prober = AsyncMock()
        prober.probe.side_effect = [
            build_verdict(ProbeOutcome(ValidationStatus.MISSING_SELECT_PRIVILEGE, 1)),
            build_verdict(ProbeOutcome(ValidationStatus.OK, 2, table_count=1)),
        ]
        monkeypatch.setattr(routes, "build_connection_health_prober", lambda: prober)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app()),
            base_url="http://test",
            headers=_auth_headers(actor, workspace),
        ) as client:
            path = f"/api/workspaces/{workspace}/connections"
            assert (await client.get(path)).json()[0]["health"] == "missing_select"
            for health in ("missing_select", "ok"):
                test = await client.post(f"{path}/{conn.id}/test")
                assert test.json()["health"] == health
                assert test.json()["ok"] is (health == "ok")
                assert (await client.get(path)).json()[0]["health"] == health
                detail = (await client.get(f"{path}/{conn.id}")).json()
                assert detail["connection"]["health"] == health
    finally:
        await _cleanup_workspace_member(workspace, actor)
