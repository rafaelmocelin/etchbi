"""C-4: the sample daily_kpis Connection and Dataset, provisioned per workspace.

Runs against the real metadata database. The model-check table is created by setup
when it is missing, so the test that drops it provisions it the way an install does.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable, Iterator
from typing import Any

import asyncpg  # type: ignore[import-untyped]
import pytest
from cryptography.exceptions import InvalidTag
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import make_url

from backend.api.app import create_app
from backend.evaluation.model_check.data import TABLE, generate_rows, quoted_relation
from backend.evaluation.model_check.ids import MODEL_CHECK_SCHEMA
from backend.evaluation.model_check.setup import metadata_connect_kwargs
from backend.shared.config import get_settings
from backend.shared.db import get_engine, metadata_session
from backend.shared.errors import SampleDataError
from backend.storage.credentials import CredentialVault, EncryptedBlob
from backend.storage.dashboards import get_dashboard
from backend.storage.pins import get_pin
from backend.storage.sample_daily_kpis import (
    SAMPLE_CONNECTION_NAME,
    daily_kpis_connection_id,
    daily_kpis_dataset_id,
    provision_sample_daily_kpis,
    sample_reader_role_for,
)
from backend.storage.sample_report import sample_report_id

ROW_COUNT = len(generate_rows())


def run_db[T](awaitable: Awaitable[T]) -> T:
    async def runner() -> T:
        get_engine.cache_clear()
        try:
            return await awaitable
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    return asyncio.run(runner())


def _database_url() -> str:
    return get_settings().database_url


async def _meta_execute(statements: list[tuple[str, dict[str, Any]]]) -> None:
    async with metadata_session() as session:
        for sql, params in statements:
            await session.execute(text(sql), params)
        await session.commit()


async def _seed_workspace(workspace_id: uuid.UUID, *, admin_id: uuid.UUID) -> None:
    slug = f"sample-{workspace_id.hex}"
    await _meta_execute(
        [
            (
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:u, :e, 'Sample admin', 'x')",
                {"u": admin_id, "e": f"admin-{admin_id.hex}@sample.test"},
            ),
            (
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:ws, 'Sample workspace', :slug, 'internal')",
                {"ws": workspace_id, "slug": slug},
            ),
            (
                "INSERT INTO workspace_members (workspace_id, user_id, role)"
                " VALUES (:ws, :u, 'admin')",
                {"ws": workspace_id, "u": admin_id},
            ),
        ]
    )


async def _cleanup(workspace_ids: list[uuid.UUID], admin_ids: list[uuid.UUID]) -> None:
    # Deleting the workspaces cascades to their connections, datasets and memberships.
    statements: list[tuple[str, dict[str, Any]]] = [
        ("DELETE FROM workspaces WHERE id = :ws", {"ws": ws}) for ws in workspace_ids
    ]
    statements += [
        ("DELETE FROM users WHERE id = :u", {"u": admin}) for admin in admin_ids
    ]
    await _meta_execute(statements)


@pytest.fixture
def workspaces() -> Iterator[Callable[[], tuple[uuid.UUID, uuid.UUID]]]:
    """Make a fresh workspace and admin per call, and remove them afterwards."""
    made: list[tuple[uuid.UUID, uuid.UUID]] = []

    def make() -> tuple[uuid.UUID, uuid.UUID]:
        ws, admin = uuid.uuid4(), uuid.uuid4()
        run_db(_seed_workspace(ws, admin_id=admin))
        made.append((ws, admin))
        return ws, admin

    try:
        yield make
    finally:
        run_db(
            _cleanup(
                [ws for ws, _ in made],
                [admin for _, admin in made],
            )
        )


async def _connection_row(workspace_id: uuid.UUID) -> Any:
    async with metadata_session() as session:
        return (
            await session.execute(
                text(
                    "SELECT id, workspace_id, name, host, port, database_name,"
                    " username,"
                    " password_ciphertext, password_nonce, password_key_version,"
                    " is_sample, health_status, created_at"
                    " FROM connections WHERE id = :c AND workspace_id = :ws"
                ),
                {"c": daily_kpis_connection_id(workspace_id), "ws": workspace_id},
            )
        ).one_or_none()


async def _dataset_row(workspace_id: uuid.UUID) -> Any:
    async with metadata_session() as session:
        return (
            await session.execute(
                text(
                    "SELECT id, connection_id, schema_name, table_name, kind,"
                    " admin_only, is_sample, configurator_state, soft_deleted_at,"
                    " semantic_layer, created_at"
                    " FROM datasets WHERE id = :d AND workspace_id = :ws"
                ),
                {"d": daily_kpis_dataset_id(workspace_id), "ws": workspace_id},
            )
        ).one_or_none()


def _password_for(workspace_id: uuid.UUID, row: Any) -> str:
    blob = EncryptedBlob(
        bytes(row.password_ciphertext),
        bytes(row.password_nonce),
        row.password_key_version,
    )
    return CredentialVault().decrypt(workspace_id, blob).decode("utf-8")


async def _connect_as_sample(workspace_id: uuid.UUID) -> asyncpg.Connection:
    """Open the workspace's Connection as the product does: host, role and secret."""
    row = await _connection_row(workspace_id)
    assert row is not None
    return await asyncpg.connect(
        host=row.host,
        port=row.port,
        database=row.database_name,
        user=row.username,
        password=_password_for(workspace_id, row),
    )


async def _sample_row_count(workspace_id: uuid.UUID) -> int:
    """Connect as the workspace's sample reader and count the table, in one loop."""
    conn = await _connect_as_sample(workspace_id)
    try:
        return int(
            await conn.fetchval(
                f"SELECT count(*) FROM {quoted_relation(MODEL_CHECK_SCHEMA)}"
            )
        )
    finally:
        await conn.close()


def _metadata_kwargs() -> dict[str, Any]:
    return metadata_connect_kwargs(make_url(_database_url()))


def test_provisioning_creates_a_connection_and_a_ready_dataset(
    workspaces: Callable[[], tuple[uuid.UUID, uuid.UUID]],
) -> None:
    ws, _ = workspaces()

    report = run_db(provision_sample_daily_kpis(ws))

    assert report.connection_action == "created"
    assert report.dataset_action == "created"
    database_name = make_url(_database_url()).database
    assert database_name is not None
    assert report.reader_role == sample_reader_role_for(database_name)
    connection = run_db(_connection_row(ws))
    assert connection is not None
    assert connection.name == SAMPLE_CONNECTION_NAME
    assert connection.is_sample is False
    assert connection.username == report.reader_role
    assert connection.database_name == make_url(_database_url()).database
    assert connection.health_status in {"ok", "slow"}
    dataset = run_db(_dataset_row(ws))
    assert dataset is not None
    assert dataset.connection_id == connection.id
    assert dataset.schema_name == MODEL_CHECK_SCHEMA
    assert dataset.table_name == TABLE
    assert dataset.kind == "table"
    assert dataset.configurator_state == "ready"
    assert dataset.is_sample is False
    assert dataset.admin_only is False
    assert dataset.soft_deleted_at is None
    assert dataset.semantic_layer, "the fixture's semantic layer was not written"


def test_missing_table_is_loaded_by_running_model_check_setup(
    workspaces: Callable[[], tuple[uuid.UUID, uuid.UUID]],
) -> None:
    ws, _ = workspaces()

    async def drop_schema() -> None:
        conn = await asyncpg.connect(**_metadata_kwargs())
        try:
            await conn.execute(f'DROP SCHEMA IF EXISTS "{MODEL_CHECK_SCHEMA}" CASCADE')
        finally:
            await conn.close()

    run_db(drop_schema())

    report = run_db(provision_sample_daily_kpis(ws))

    assert report.table_action == "set_up"

    async def count_rows() -> int:
        conn = await asyncpg.connect(**_metadata_kwargs())
        try:
            return int(
                await conn.fetchval(
                    f"SELECT count(*) FROM {quoted_relation(MODEL_CHECK_SCHEMA)}"
                )
            )
        finally:
            await conn.close()

    assert run_db(count_rows()) == ROW_COUNT


def test_the_reader_selects_the_table_and_nothing_else(
    workspaces: Callable[[], tuple[uuid.UUID, uuid.UUID]],
) -> None:
    ws, _ = workspaces()
    run_db(provision_sample_daily_kpis(ws))

    async def probe() -> dict[str, Any]:
        conn = await _connect_as_sample(ws)
        try:
            rows = int(
                await conn.fetchval(
                    f"SELECT count(*) FROM {quoted_relation(MODEL_CHECK_SCHEMA)}"
                )
            )
            denied: dict[str, bool] = {}
            for name, sql in {
                "etchbi_workspaces": "SELECT count(*) FROM workspaces",
                "etchbi_connections": "SELECT count(*) FROM connections",
                "users_table": "SELECT count(*) FROM users",
                "table_write": (f"DELETE FROM {quoted_relation(MODEL_CHECK_SCHEMA)}"),
                "create_in_schema": (
                    f'CREATE TABLE "{MODEL_CHECK_SCHEMA}".sample_probe (id int)'
                ),
            }.items():
                try:
                    await conn.execute(sql)
                    denied[name] = False
                except asyncpg.PostgresError:
                    denied[name] = True
            return {"rows": rows, "denied": denied}
        finally:
            await conn.close()

    result = run_db(probe())

    assert result["rows"] == ROW_COUNT
    assert result["denied"] == {
        "etchbi_workspaces": True,
        "etchbi_connections": True,
        "users_table": True,
        "table_write": True,
        "create_in_schema": True,
    }


def test_a_second_run_changes_nothing_but_the_password(
    workspaces: Callable[[], tuple[uuid.UUID, uuid.UUID]],
) -> None:
    ws, _ = workspaces()
    run_db(provision_sample_daily_kpis(ws))
    before_conn = run_db(_connection_row(ws))
    before_ds = run_db(_dataset_row(ws))
    # An admin edits the Dataset and renames the Connection after the first run.
    run_db(
        _meta_execute(
            [
                (
                    "UPDATE datasets"
                    " SET semantic_layer = '{\"admin_edit\": true}'::jsonb"
                    " WHERE id = :d",
                    {"d": daily_kpis_dataset_id(ws)},
                ),
                (
                    "UPDATE connections SET name = 'Renamed by admin' WHERE id = :c",
                    {"c": daily_kpis_connection_id(ws)},
                ),
            ]
        )
    )

    report = run_db(provision_sample_daily_kpis(ws))

    assert report.connection_action == "updated"
    assert report.dataset_action == "kept"
    after_conn = run_db(_connection_row(ws))
    after_ds = run_db(_dataset_row(ws))
    assert after_conn.id == before_conn.id
    assert after_conn.created_at == before_conn.created_at
    assert after_conn.name == "Renamed by admin"
    assert after_conn.password_ciphertext != before_conn.password_ciphertext
    assert after_ds.created_at == before_ds.created_at
    assert after_ds.semantic_layer == {"admin_edit": True}, "an admin's edit was lost"
    assert _password_for(ws, after_conn) != _password_for(ws, before_conn)

    assert run_db(_sample_row_count(ws)) == ROW_COUNT


def test_two_workspaces_keep_separate_connections_that_survive_rotation(
    workspaces: Callable[[], tuple[uuid.UUID, uuid.UUID]],
) -> None:
    first, _ = workspaces()
    second, _ = workspaces()

    run_db(provision_sample_daily_kpis(first))
    second_report = run_db(provision_sample_daily_kpis(second))
    # Rotating from the first workspace rewrites the second workspace's Connection too.
    third_report = run_db(provision_sample_daily_kpis(first))

    assert daily_kpis_connection_id(first) != daily_kpis_connection_id(second)
    # Every sample Connection in the shared test database is rewritten, not only these.
    assert second_report.connections_rewritten >= 2
    assert third_report.connections_rewritten >= 2
    assert third_report.reader_role == second_report.reader_role

    for ws in (first, second):
        assert run_db(_sample_row_count(ws)) == ROW_COUNT

    # Each Connection's secret is sealed under its own workspace key.
    first_row = run_db(_connection_row(first))
    second_row = run_db(_connection_row(second))
    blob = EncryptedBlob(
        bytes(second_row.password_ciphertext),
        bytes(second_row.password_nonce),
        second_row.password_key_version,
    )
    with pytest.raises(InvalidTag):
        CredentialVault().decrypt(first, blob)
    assert _password_for(first, first_row)


def test_the_dataset_is_listed_for_a_workspace_admin(
    workspaces: Callable[[], tuple[uuid.UUID, uuid.UUID]],
) -> None:
    ws, admin = workspaces()
    run_db(provision_sample_daily_kpis(ws))

    client = TestClient(create_app())
    response = client.get(
        f"/api/workspaces/{ws}/datasets",
        headers={"x-user-id": str(admin), "x-workspace-id": str(ws)},
    )

    assert response.status_code == 200
    items = {item["id"]: item for item in response.json()}
    listed = items.get(str(daily_kpis_dataset_id(ws)))
    assert listed is not None, "the sample Dataset is missing from the admin's list"
    assert listed["is_sample"] is False
    assert listed["configurator_state"] == "ready"
    assert listed["table_name"] == TABLE
    assert listed["schema_name"] == MODEL_CHECK_SCHEMA


def test_an_unknown_workspace_is_a_typed_error_and_writes_nothing(
    workspaces: Callable[[], tuple[uuid.UUID, uuid.UUID]],
) -> None:
    run_db(provision_sample_daily_kpis(workspaces()[0]))
    missing = uuid.uuid4()

    with pytest.raises(SampleDataError):
        run_db(provision_sample_daily_kpis(missing))

    assert run_db(_connection_row(missing)) is None
    assert run_db(_dataset_row(missing)) is None


def test_sample_report_has_four_versioned_views_that_refresh_for_another_period(
    workspaces: Callable[[], tuple[uuid.UUID, uuid.UUID]],
) -> None:
    from datetime import date

    from backend.pin_refresh.engine import execute_pin_recipe
    from backend.query.period_slots import FixedPeriod, resolve_window
    from backend.query.pool import CustomerPool

    ws, _ = workspaces()
    other_ws, _ = workspaces()
    run_db(provision_sample_daily_kpis(ws))
    dashboard = run_db(get_dashboard(ws, sample_report_id(ws)))
    assert dashboard is not None
    assert len(dashboard.layout) == 4
    assert dashboard.controls is not None
    assert dashboard.controls["period"] == {
        "kind": "fixed",
        "start": "2026-08-01",
        "end": "2026-09-01",
    }
    assert run_db(get_dashboard(other_ws, dashboard.id)) is None
    july = resolve_window(
        FixedPeriod(start=date(2026, 7, 1), end=date(2026, 8, 1)),
        date(2026, 9, 4),
    )

    async def verify_views() -> None:
        pool = CustomerPool()
        try:
            for item in dashboard.layout:
                pin = await get_pin(ws, uuid.UUID(str(item["i"])))
                assert pin is not None
                assert pin.origin == "manual"
                assert pin.prose is None
                assert pin.current_version_id is not None
                assert pin.current_version_id == pin.last_result_version_id
                assert pin.semantic_layer_version == "v1"
                assert pin.last_result_rows
                assert pin.last_refreshed_at is not None
                # Real recipe execution uses the sample reader through the same
                # safety/period/rendering path as a report refresh, without AI.
                august_result = await execute_pin_recipe(ws, pin, pool=pool)
                assert august_result.rows == pin.last_result_rows
                july_result = await execute_pin_recipe(ws, pin, pool=pool, window=july)
                assert july_result.rows
                assert july_result.rows != august_result.rows
                assert july_result.window == july
        finally:
            await pool.close()

    run_db(verify_views())


def test_sample_report_reprovision_preserves_edits_and_deletion(
    workspaces: Callable[[], tuple[uuid.UUID, uuid.UUID]],
) -> None:
    ws, _ = workspaces()
    run_db(provision_sample_daily_kpis(ws))
    before = run_db(get_dashboard(ws, sample_report_id(ws)))
    assert before is not None
    run_db(
        _meta_execute(
            [
                (
                    "UPDATE dashboards SET title = 'My report', soft_deleted_at = now()"
                    " WHERE id = :r",
                    {"r": before.id},
                ),
                (
                    "UPDATE pins SET title = 'My view' WHERE id = :p",
                    {"p": uuid.UUID(str(before.layout[0]["i"]))},
                ),
            ]
        )
    )
    run_db(provision_sample_daily_kpis(ws))
    after = run_db(get_dashboard(ws, before.id, include_deleted=True))
    assert after is not None
    assert after.title == "My report"
    assert after.soft_deleted_at is not None
    assert after.layout == before.layout
    assert after.version == before.version
    pin = run_db(get_pin(ws, uuid.UUID(str(after.layout[0]["i"]))))
    assert pin is not None
    assert pin.title == "My view"


def test_sample_report_failure_rolls_back_every_view(
    workspaces: Callable[[], tuple[uuid.UUID, uuid.UUID]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.storage import sample_report

    ws, _ = workspaces()
    original = sample_report.widget_from_result
    calls = 0

    def fail_second_view(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        return None if calls == 2 else original(*args, **kwargs)

    monkeypatch.setattr(sample_report, "widget_from_result", fail_second_view)
    with pytest.raises(SampleDataError, match="has no data"):
        run_db(provision_sample_daily_kpis(ws))
    assert run_db(get_dashboard(ws, sample_report_id(ws))) is None

    async def count_pins() -> int:
        async with metadata_session() as session:
            return int(
                await session.scalar(
                    text("SELECT count(*) FROM pins WHERE workspace_id = :ws"),
                    {"ws": ws},
                )
            )

    assert run_db(count_pins()) == 0
    # A retry after a failed seed completes the same Report.
    monkeypatch.setattr(sample_report, "widget_from_result", original)
    run_db(provision_sample_daily_kpis(ws))
    dashboard = run_db(get_dashboard(ws, sample_report_id(ws)))
    assert dashboard is not None
    assert len(dashboard.layout) == 4


def test_starter_has_a_display_name_and_keeps_real_report_permissions(
    workspaces: Callable[[], tuple[uuid.UUID, uuid.UUID]],
) -> None:
    from fastapi.testclient import TestClient

    from backend.api.app import create_app
    from backend.api.tests.test_datasets_api import _auth_headers

    workspace, admin = workspaces()
    run_db(provision_sample_daily_kpis(workspace))
    client = TestClient(create_app())
    path = f"/api/workspaces/{workspace}/datasets"
    headers = _auth_headers(admin, workspace)
    response = client.get(path, headers=headers)
    assert response.status_code == 200, response.text
    (item,) = response.json()
    assert item["is_starter"] and not item["is_sample"]
    assert item["display_name"] == "Daily KPIs"
    assert item["table_name"] == TABLE
    detail = client.get(f"{path}/{item['id']}", headers=headers).json()
    assert detail["display_name"] == "Daily KPIs"
    assert detail["can_pin"] and detail["can_chat"]
