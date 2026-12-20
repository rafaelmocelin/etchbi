from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from backend.query.connection_health import ConnectionHealthStatus, HealthVerdict
from backend.shared.config import get_settings
from backend.shared.db import get_engine, metadata_session
from backend.shared.errors import ConnectionValidationFailed
from backend.storage import audit_log
from backend.storage.connection_probes import recent as recent_probes
from backend.storage.connections import (
    ConnectionCredentialUpdate,
    ConnectionDraft,
    ConnectionRemovalImpact,
    compute_removal_impact,
    create,
    delete,
    get,
    get_public,
    list_audit_events_for_connection,
    list_dataset_rows_for_connection,
    list_for_workspace,
    list_usage_stats,
    save_health,
    update_credentials,
)


@pytest.mark.asyncio
async def test_generic_create_rejects_internal_file_engine() -> None:
    draft = ConnectionDraft(
        "File", "internal", 5432, "etchbi", "reader", "secret", engine="file"
    )
    with pytest.raises(ConnectionValidationFailed):
        await create(uuid.uuid4(), draft)


def run_connections_test(body) -> None:
    async def runner() -> None:
        get_engine.cache_clear()
        try:
            await body()
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    asyncio.run(runner())


def _configure_dev_master_key(monkeypatch) -> None:
    monkeypatch.setenv(
        "KMS_MASTER_KEY",
        "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
    )
    get_settings.cache_clear()


async def _seed_workspace(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Connections', 'connections', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.commit()


async def _cleanup_workspace(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM query_executions WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM dashboards WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM datasets WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM connections WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.commit()


async def _insert_dataset(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    dataset_id: uuid.UUID,
    *,
    table_name: str = "orders",
    soft_deleted_at: datetime | None = None,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO datasets (
                    id, workspace_id, connection_id,
                    schema_name, table_name, kind, soft_deleted_at
                ) VALUES (
                    :id, :workspace_id, :connection_id,
                    'sales', :table_name, 'table', :soft_deleted_at
                )
                """
            ),
            {
                "id": dataset_id,
                "workspace_id": workspace_id,
                "connection_id": connection_id,
                "table_name": table_name,
                "soft_deleted_at": soft_deleted_at,
            },
        )
        await session.commit()


async def _insert_dashboard(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    *,
    soft_deleted_at: datetime | None = None,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO dashboards (
                    id, workspace_id, dataset_id, title, visibility, soft_deleted_at
                ) VALUES (
                    :id, :workspace_id, :dataset_id, 'Revenue', 'dataset',
                    :soft_deleted_at
                )
                """
            ),
            {
                "id": uuid.uuid4(),
                "workspace_id": workspace_id,
                "dataset_id": dataset_id,
                "soft_deleted_at": soft_deleted_at,
            },
        )
        await session.commit()


async def _update_dataset_json(
    dataset_id: uuid.UUID,
    *,
    profiling: dict | None = None,
    semantic_layer: dict | None = None,
    drift_summary: dict | None = None,
    drift_detected_at: datetime | None = None,
) -> None:
    async with metadata_session() as session:
        if profiling is not None:
            await session.execute(
                text("UPDATE datasets SET profiling = :profiling WHERE id = :id"),
                {"profiling": json.dumps(profiling), "id": dataset_id},
            )
        if semantic_layer is not None:
            await session.execute(
                text(
                    "UPDATE datasets SET semantic_layer = :semantic_layer"
                    " WHERE id = :id"
                ),
                {"semantic_layer": json.dumps(semantic_layer), "id": dataset_id},
            )
        if drift_summary is not None or drift_detected_at is not None:
            await session.execute(
                text(
                    "UPDATE datasets SET drift_summary = :drift_summary,"
                    " drift_detected_at = :drift_detected_at WHERE id = :id"
                ),
                {
                    "drift_summary": json.dumps(drift_summary)
                    if drift_summary is not None
                    else None,
                    "drift_detected_at": drift_detected_at,
                    "id": dataset_id,
                },
            )
        await session.commit()


async def _insert_pin(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    *,
    last_refreshed_at: datetime | None = None,
    last_refresh_error: str | None = None,
    soft_deleted_at: datetime | None = None,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO pins (
                    id, workspace_id, dataset_id, title, original_question, sql,
                    widget_catalog_version, skill_version, time_reference_mode,
                    last_refreshed_at, last_refresh_error, soft_deleted_at
                ) VALUES (
                    :id, :workspace_id, :dataset_id, 'Revenue', 'How much revenue?',
                    'SELECT 1', 'v1', 'v1', 'relative',
                    :last_refreshed_at, :last_refresh_error, :soft_deleted_at
                )
                """
            ),
            {
                "id": uuid.uuid4(),
                "workspace_id": workspace_id,
                "dataset_id": dataset_id,
                "last_refreshed_at": last_refreshed_at,
                "last_refresh_error": last_refresh_error,
                "soft_deleted_at": soft_deleted_at,
            },
        )
        await session.commit()


async def _insert_conversation(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
) -> uuid.UUID:
    conversation_id = uuid.uuid4()
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO conversations (id, workspace_id, dataset_id, title)
                VALUES (:id, :workspace_id, :dataset_id, 'Revenue thread')
                """
            ),
            {
                "id": conversation_id,
                "workspace_id": workspace_id,
                "dataset_id": dataset_id,
            },
        )
        await session.commit()
    return conversation_id


async def _insert_job(
    *,
    dataset_id: uuid.UUID | None = None,
    pin_id: uuid.UUID | None = None,
    state: str = "pending",
) -> uuid.UUID:
    """Seed a job whose JSONB payload references a dataset or pin.

    Jobs carry no FK to Connection/Dataset/Pin at all — the target lives
    only in ``payload`` — so this mirrors the real handlers (profile_dataset/
    detect_drift use ``dataset_id``; refresh_pin uses ``pin_id``).
    """
    job_id = uuid.uuid4()
    payload: dict[str, str] = {}
    if dataset_id is not None:
        payload["dataset_id"] = str(dataset_id)
    if pin_id is not None:
        payload["pin_id"] = str(pin_id)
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
                "payload": json.dumps(payload),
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


async def _insert_query_execution(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    *,
    started_at: datetime,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO query_executions (
                    id, workspace_id, dataset_id, sql_text, sql_purpose, started_at
                ) VALUES (
                    :id, :workspace_id, :dataset_id, 'SELECT 1', 'chat', :started_at
                )
                """
            ),
            {
                "id": uuid.uuid4(),
                "workspace_id": workspace_id,
                "dataset_id": dataset_id,
                "started_at": started_at,
            },
        )
        await session.commit()


def test_create_and_get_round_trip_password(monkeypatch) -> None:
    _configure_dev_master_key(monkeypatch)

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        try:
            created = await create(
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

            loaded = await get(workspace_id, created.id)

            assert loaded is not None
            assert loaded.id == created.id
            assert loaded.workspace_id == workspace_id
            assert loaded.name == "Warehouse"
            assert loaded.host == "warehouse.internal"
            assert loaded.port == 5432
            assert loaded.database_name == "analytics"
            assert loaded.username == "readonly"
            assert loaded.password == "super-secret"
        finally:
            await _cleanup_workspace(workspace_id)

    try:
        run_connections_test(scenario)
    finally:
        get_settings.cache_clear()


def test_list_and_delete_are_workspace_scoped(monkeypatch) -> None:
    _configure_dev_master_key(monkeypatch)

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        other_workspace_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_workspace(other_workspace_id)
        try:
            primary = await create(
                workspace_id,
                ConnectionDraft(
                    name="Primary",
                    host="primary.internal",
                    port=5432,
                    database_name="analytics",
                    username="readonly",
                    password="primary-secret",
                ),
            )
            await create(
                other_workspace_id,
                ConnectionDraft(
                    name="Other",
                    host="other.internal",
                    port=5432,
                    database_name="analytics",
                    username="readonly",
                    password="other-secret",
                ),
            )

            listed = await list_for_workspace(workspace_id)

            assert [item.name for item in listed] == ["Primary"]
            assert await delete(other_workspace_id, primary.id) is False
            assert await delete(workspace_id, primary.id) is True
            assert await list_for_workspace(workspace_id) == []
        finally:
            await _cleanup_workspace(workspace_id)
            await _cleanup_workspace(other_workspace_id)

    try:
        run_connections_test(scenario)
    finally:
        get_settings.cache_clear()


def test_new_connection_defaults_to_untested_and_not_sample(monkeypatch) -> None:
    _configure_dev_master_key(monkeypatch)

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        try:
            created = await create(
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

            assert created.is_sample is False
            assert created.health_status == ConnectionHealthStatus.UNTESTED.value
            assert created.health_latency_ms is None
            assert created.health_checked_at is None
            assert created.health_server_version is None
            assert created.health_error_code is None
            assert created.health_error_detail is None
        finally:
            await _cleanup_workspace(workspace_id)

    try:
        run_connections_test(scenario)
    finally:
        get_settings.cache_clear()


def test_list_usage_stats_returns_an_entry_for_every_requested_id(monkeypatch) -> None:
    _configure_dev_master_key(monkeypatch)

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        try:
            created = await create(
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
            unknown_id = uuid.uuid4()

            assert await list_usage_stats([]) == {}

            stats = await list_usage_stats([created.id, unknown_id, created.id])

            assert set(stats) == {created.id, unknown_id}
            for entry in stats.values():
                assert entry.dataset_count == 0
                assert entry.dashboard_count == 0
                assert entry.last_query_at is None
        finally:
            await _cleanup_workspace(workspace_id)

    try:
        run_connections_test(scenario)
    finally:
        get_settings.cache_clear()


def test_list_usage_stats_counts_datasets_dashboards_and_last_query(
    monkeypatch,
) -> None:
    _configure_dev_master_key(monkeypatch)

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        try:
            connection = await create(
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
            bare_connection = await create(
                workspace_id,
                ConnectionDraft(
                    name="Bare",
                    host="bare.internal",
                    port=5432,
                    database_name="analytics",
                    username="readonly",
                    password="super-secret",
                ),
            )

            dataset_a = uuid.uuid4()
            dataset_b = uuid.uuid4()
            await _insert_dataset(
                workspace_id, connection.id, dataset_a, table_name="orders"
            )
            await _insert_dataset(
                workspace_id, connection.id, dataset_b, table_name="refunds"
            )

            await _insert_dashboard(workspace_id, dataset_a)
            await _insert_dashboard(workspace_id, dataset_b)

            older = datetime(2026, 1, 1, tzinfo=UTC)
            newer = datetime(2026, 6, 1, tzinfo=UTC)
            await _insert_query_execution(workspace_id, dataset_a, started_at=older)
            await _insert_query_execution(workspace_id, dataset_b, started_at=newer)

            stats = await list_usage_stats([connection.id, bare_connection.id])

            assert stats[connection.id].dataset_count == 2
            assert stats[connection.id].dashboard_count == 2
            assert stats[connection.id].last_query_at == newer

            assert stats[bare_connection.id].dataset_count == 0
            assert stats[bare_connection.id].dashboard_count == 0
            assert stats[bare_connection.id].last_query_at is None
        finally:
            await _cleanup_workspace(workspace_id)

    try:
        run_connections_test(scenario)
    finally:
        get_settings.cache_clear()


def test_list_usage_stats_ignores_soft_deleted_datasets_and_dashboards(
    monkeypatch,
) -> None:
    _configure_dev_master_key(monkeypatch)

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        try:
            connection = await create(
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

            live_dataset = uuid.uuid4()
            deleted_dataset = uuid.uuid4()
            deleted_at = datetime(2026, 5, 1, tzinfo=UTC)
            await _insert_dataset(
                workspace_id, connection.id, live_dataset, table_name="orders"
            )
            await _insert_dataset(
                workspace_id,
                connection.id,
                deleted_dataset,
                table_name="refunds",
                soft_deleted_at=deleted_at,
            )

            await _insert_dashboard(workspace_id, live_dataset)
            await _insert_dashboard(
                workspace_id, live_dataset, soft_deleted_at=deleted_at
            )

            stats = await list_usage_stats([connection.id])

            # Only the live dataset counts; the deleted one's dashboard and
            # the soft-deleted dashboard on the live dataset are both invisible.
            assert stats[connection.id].dataset_count == 1
            assert stats[connection.id].dashboard_count == 1
        finally:
            await _cleanup_workspace(workspace_id)

    try:
        run_connections_test(scenario)
    finally:
        get_settings.cache_clear()


def test_update_credentials_rotates_password_and_preserves_other_fields(
    monkeypatch,
) -> None:
    _configure_dev_master_key(monkeypatch)

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        try:
            created = await create(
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
            dataset_id = uuid.uuid4()
            await _insert_dataset(workspace_id, created.id, dataset_id)

            updated = await update_credentials(
                workspace_id,
                created.id,
                ConnectionCredentialUpdate(password="rotated-secret"),
            )

            assert updated is not None
            assert updated.id == created.id
            assert updated.name == "Warehouse"
            assert updated.host == "warehouse.internal"

            reloaded_secret = await get(workspace_id, created.id)
            assert reloaded_secret is not None
            assert reloaded_secret.password == "rotated-secret"

            # The dataset on this connection stayed attached — no cascade.
            async with metadata_session() as session:
                row = await session.execute(
                    text("SELECT connection_id FROM datasets WHERE id = :id"),
                    {"id": dataset_id},
                )
                assert row.scalar_one() == created.id
        finally:
            await _cleanup_workspace(workspace_id)

    try:
        run_connections_test(scenario)
    finally:
        get_settings.cache_clear()


def test_update_credentials_without_password_leaves_ciphertext_untouched(
    monkeypatch,
) -> None:
    _configure_dev_master_key(monkeypatch)

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        try:
            created = await create(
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

            updated = await update_credentials(
                workspace_id,
                created.id,
                ConnectionCredentialUpdate(name="Warehouse (renamed)"),
            )

            assert updated is not None
            assert updated.name == "Warehouse (renamed)"

            reloaded_secret = await get(workspace_id, created.id)
            assert reloaded_secret is not None
            assert reloaded_secret.password == "super-secret"
        finally:
            await _cleanup_workspace(workspace_id)

    try:
        run_connections_test(scenario)
    finally:
        get_settings.cache_clear()


def test_update_credentials_is_workspace_scoped(monkeypatch) -> None:
    _configure_dev_master_key(monkeypatch)

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        other_workspace_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_workspace(other_workspace_id)
        try:
            created = await create(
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

            result = await update_credentials(
                other_workspace_id,
                created.id,
                ConnectionCredentialUpdate(name="Hijacked"),
            )

            assert result is None

            reloaded = await get_public(workspace_id, created.id)
            assert reloaded is not None
            assert reloaded.name == "Warehouse"
        finally:
            await _cleanup_workspace(workspace_id)
            await _cleanup_workspace(other_workspace_id)

    try:
        run_connections_test(scenario)
    finally:
        get_settings.cache_clear()


def test_save_health_persists_verdict_and_is_workspace_scoped(monkeypatch) -> None:
    _configure_dev_master_key(monkeypatch)

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        other_workspace_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_workspace(other_workspace_id)
        try:
            created = await create(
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
            verdict = HealthVerdict(
                ok=True,
                health=ConnectionHealthStatus.OK,
                latency_ms=42,
                server_version="16.2",
                is_read_only=True,
                table_count=7,
                error_code=None,
                error_detail=None,
            )

            missed = await save_health(other_workspace_id, created.id, verdict)
            assert missed is False

            hit = await save_health(workspace_id, created.id, verdict)
            assert hit is True

            reloaded = await get_public(workspace_id, created.id)
            assert reloaded is not None
            assert reloaded.health_status == ConnectionHealthStatus.OK.value
            assert reloaded.health_latency_ms == 42
            assert reloaded.health_server_version == "16.2"
            assert reloaded.health_checked_at is not None
        finally:
            await _cleanup_workspace(workspace_id)
            await _cleanup_workspace(other_workspace_id)

    try:
        run_connections_test(scenario)
    finally:
        get_settings.cache_clear()


def test_save_health_appends_a_probe_row(monkeypatch) -> None:
    _configure_dev_master_key(monkeypatch)

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        try:
            created = await create(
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
            verdict = HealthVerdict(
                ok=False,
                health=ConnectionHealthStatus.UNREACHABLE,
                latency_ms=None,
                server_version=None,
                is_read_only=True,
                table_count=None,
                error_code="network_error",
                error_detail="Could not reach the database host.",
            )

            await save_health(workspace_id, created.id, verdict)

            since = datetime.now(UTC) - timedelta(minutes=5)
            samples = await recent_probes(created.id, since=since)
            assert len(samples) == 1
            assert samples[0].ok is False
            assert samples[0].health_status == ConnectionHealthStatus.UNREACHABLE.value
            assert samples[0].error_code == "network_error"
        finally:
            await _cleanup_workspace(workspace_id)

    try:
        run_connections_test(scenario)
    finally:
        get_settings.cache_clear()


def test_save_health_for_unknown_connection_does_not_write_a_probe_row(
    monkeypatch,
) -> None:
    _configure_dev_master_key(monkeypatch)

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        try:
            unknown_id = uuid.uuid4()
            verdict = HealthVerdict(
                ok=True,
                health=ConnectionHealthStatus.OK,
                latency_ms=40,
                server_version="16.2",
                is_read_only=True,
                table_count=3,
                error_code=None,
                error_detail=None,
            )

            hit = await save_health(workspace_id, unknown_id, verdict)

            assert hit is False
            since = datetime.now(UTC) - timedelta(minutes=5)
            assert await recent_probes(unknown_id, since=since) == []
        finally:
            await _cleanup_workspace(workspace_id)

    try:
        run_connections_test(scenario)
    finally:
        get_settings.cache_clear()


def test_list_dataset_rows_for_connection_empty_when_no_datasets(monkeypatch) -> None:
    _configure_dev_master_key(monkeypatch)

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        try:
            created = await create(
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

            rows = await list_dataset_rows_for_connection(workspace_id, created.id)

            assert rows == []
        finally:
            await _cleanup_workspace(workspace_id)

    try:
        run_connections_test(scenario)
    finally:
        get_settings.cache_clear()


def test_list_dataset_rows_for_connection_aggregates_dashboards_and_pins(
    monkeypatch,
) -> None:
    _configure_dev_master_key(monkeypatch)

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        try:
            created = await create(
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
            dataset_id = uuid.uuid4()
            await _insert_dataset(
                workspace_id, created.id, dataset_id, table_name="orders"
            )

            # Two live dashboards, one soft-deleted (invisible).
            await _insert_dashboard(workspace_id, dataset_id)
            await _insert_dashboard(workspace_id, dataset_id)
            await _insert_dashboard(
                workspace_id,
                dataset_id,
                soft_deleted_at=datetime(2026, 5, 1, tzinfo=UTC),
            )

            earlier = datetime(2026, 7, 1, tzinfo=UTC)
            later = datetime(2026, 7, 20, tzinfo=UTC)
            await _insert_pin(workspace_id, dataset_id, last_refreshed_at=earlier)
            await _insert_pin(
                workspace_id,
                dataset_id,
                last_refreshed_at=later,
                last_refresh_error="statement timeout",
            )
            # Soft-deleted pin — invisible to every aggregate.
            await _insert_pin(
                workspace_id,
                dataset_id,
                last_refreshed_at=datetime(2026, 7, 30, tzinfo=UTC),
                soft_deleted_at=datetime(2026, 7, 30, tzinfo=UTC),
            )

            rows = await list_dataset_rows_for_connection(workspace_id, created.id)

            assert len(rows) == 1
            row = rows[0]
            assert row.id == dataset_id
            assert row.dashboard_count == 2
            assert row.pin_count == 2
            assert row.failed_pin_count == 1
            assert row.last_refreshed_at == later
        finally:
            await _cleanup_workspace(workspace_id)

    try:
        run_connections_test(scenario)
    finally:
        get_settings.cache_clear()


def test_list_dataset_rows_for_connection_row_estimate_from_profiling(
    monkeypatch,
) -> None:
    _configure_dev_master_key(monkeypatch)

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        try:
            created = await create(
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
            profiled = uuid.uuid4()
            never_profiled = uuid.uuid4()
            not_analyzed = uuid.uuid4()
            await _insert_dataset(
                workspace_id, created.id, profiled, table_name="orders"
            )
            await _insert_dataset(
                workspace_id, created.id, never_profiled, table_name="refunds"
            )
            await _insert_dataset(
                workspace_id, created.id, not_analyzed, table_name="stage_raw"
            )
            await _update_dataset_json(profiled, profiling={"row_count": 2412880})
            await _update_dataset_json(not_analyzed, profiling={"row_count": 0})

            rows = await list_dataset_rows_for_connection(workspace_id, created.id)
            by_id = {row.id: row for row in rows}

            assert by_id[profiled].row_estimate == 2412880
            assert by_id[never_profiled].row_estimate is None
            assert by_id[not_analyzed].row_estimate is None
        finally:
            await _cleanup_workspace(workspace_id)

    try:
        run_connections_test(scenario)
    finally:
        get_settings.cache_clear()


def test_list_dataset_rows_for_connection_surfaces_semantic_layer_and_drift_raw(
    monkeypatch,
) -> None:
    _configure_dev_master_key(monkeypatch)

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        try:
            created = await create(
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
            dataset_id = uuid.uuid4()
            await _insert_dataset(
                workspace_id, created.id, dataset_id, table_name="orders"
            )
            drift_at = datetime(2026, 7, 15, tzinfo=UTC)
            await _update_dataset_json(
                dataset_id,
                semantic_layer={
                    "version": 1,
                    "columns": [{"name": "id", "description": "PK"}],
                },
                drift_summary={
                    "additive": ["region"],
                    "modifying": [],
                    "destructive": [],
                },
                drift_detected_at=drift_at,
            )

            rows = await list_dataset_rows_for_connection(workspace_id, created.id)

            assert len(rows) == 1
            row = rows[0]
            assert row.semantic_layer["columns"] == [
                {"name": "id", "description": "PK"}
            ]
            assert row.drift_summary == {
                "additive": ["region"],
                "modifying": [],
                "destructive": [],
            }
            assert row.drift_detected_at == drift_at
        finally:
            await _cleanup_workspace(workspace_id)

    try:
        run_connections_test(scenario)
    finally:
        get_settings.cache_clear()


def test_list_dataset_rows_for_connection_excludes_soft_deleted_datasets(
    monkeypatch,
) -> None:
    _configure_dev_master_key(monkeypatch)

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        try:
            created = await create(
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
            live = uuid.uuid4()
            deleted = uuid.uuid4()
            await _insert_dataset(workspace_id, created.id, live, table_name="orders")
            await _insert_dataset(
                workspace_id,
                created.id,
                deleted,
                table_name="refunds",
                soft_deleted_at=datetime(2026, 5, 1, tzinfo=UTC),
            )

            rows = await list_dataset_rows_for_connection(workspace_id, created.id)

            assert [row.id for row in rows] == [live]
        finally:
            await _cleanup_workspace(workspace_id)

    try:
        run_connections_test(scenario)
    finally:
        get_settings.cache_clear()


def test_list_dataset_rows_for_connection_is_connection_scoped(monkeypatch) -> None:
    _configure_dev_master_key(monkeypatch)

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        try:
            connection_a = await create(
                workspace_id,
                ConnectionDraft(
                    name="A",
                    host="a.internal",
                    port=5432,
                    database_name="analytics",
                    username="readonly",
                    password="secret-a",
                ),
            )
            connection_b = await create(
                workspace_id,
                ConnectionDraft(
                    name="B",
                    host="b.internal",
                    port=5432,
                    database_name="analytics",
                    username="readonly",
                    password="secret-b",
                ),
            )
            dataset_a = uuid.uuid4()
            await _insert_dataset(
                workspace_id, connection_a.id, dataset_a, table_name="orders"
            )

            rows_a = await list_dataset_rows_for_connection(
                workspace_id, connection_a.id
            )
            rows_b = await list_dataset_rows_for_connection(
                workspace_id, connection_b.id
            )

            assert [row.id for row in rows_a] == [dataset_a]
            assert rows_b == []
        finally:
            await _cleanup_workspace(workspace_id)

    try:
        run_connections_test(scenario)
    finally:
        get_settings.cache_clear()


def test_list_audit_events_for_connection_newest_first_and_scoped(monkeypatch) -> None:
    _configure_dev_master_key(monkeypatch)

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        try:
            created = await create(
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
            other = await create(
                workspace_id,
                ConnectionDraft(
                    name="Other",
                    host="other.internal",
                    port=5432,
                    database_name="analytics",
                    username="readonly",
                    password="secret-other",
                ),
            )

            await audit_log.record(
                workspace_id=workspace_id,
                actor_user_id=None,
                event_type="connection.created",
                target_type="connection",
                target_id=str(created.id),
                payload={"name": "Warehouse"},
            )
            await audit_log.record(
                workspace_id=workspace_id,
                actor_user_id=None,
                event_type="connection.credentials_rotated",
                target_type="connection",
                target_id=str(created.id),
                payload={"name": "Warehouse"},
            )
            # A different connection's event must not leak in.
            await audit_log.record(
                workspace_id=workspace_id,
                actor_user_id=None,
                event_type="connection.created",
                target_type="connection",
                target_id=str(other.id),
                payload={"name": "Other"},
            )

            events = await list_audit_events_for_connection(workspace_id, created.id)

            assert [event.event_type for event in events] == [
                "connection.credentials_rotated",
                "connection.created",
            ]
            assert events[0].at >= events[1].at
            assert events[1].payload == {"name": "Warehouse"}
        finally:
            await _cleanup_workspace(workspace_id)

    try:
        run_connections_test(scenario)
    finally:
        get_settings.cache_clear()


def test_compute_removal_impact_counts_dependents_exactly(monkeypatch) -> None:
    """One Dataset, one Conversation, one Pin, one Dashboard, and one queued
    job (referencing the Dataset by id) — every count in the impact must
    equal exactly the rows seeded, not merely be non-zero.
    """
    _configure_dev_master_key(monkeypatch)

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        job_ids: list[uuid.UUID] = []
        try:
            created = await create(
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
            dataset_id = uuid.uuid4()
            await _insert_dataset(workspace_id, created.id, dataset_id)
            await _insert_conversation(workspace_id, dataset_id)
            await _insert_pin(workspace_id, dataset_id)
            await _insert_dashboard(workspace_id, dataset_id)
            job_ids.append(await _insert_job(dataset_id=dataset_id, state="pending"))

            impact = await compute_removal_impact(workspace_id, created.id)

            assert impact == ConnectionRemovalImpact(
                dataset_count=1,
                conversation_count=1,
                pin_count=1,
                dashboard_count=1,
                active_job_count=1,
            )
            assert impact.has_dependents is True
        finally:
            await _delete_jobs(job_ids)
            await _cleanup_workspace(workspace_id)

    try:
        run_connections_test(scenario)
    finally:
        get_settings.cache_clear()


def test_compute_removal_impact_counts_job_referenced_only_by_pin_id(
    monkeypatch,
) -> None:
    """A queued ``refresh_pin`` job carries only ``pin_id`` in its payload
    (no ``dataset_id``) — the impact must still find it through the pin.
    """
    _configure_dev_master_key(monkeypatch)

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        job_ids: list[uuid.UUID] = []
        try:
            created = await create(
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
            dataset_id = uuid.uuid4()
            await _insert_dataset(workspace_id, created.id, dataset_id)
            await _insert_pin(workspace_id, dataset_id)

            async with metadata_session() as session:
                pin_id = (
                    await session.execute(
                        text("SELECT id FROM pins WHERE dataset_id = :d"),
                        {"d": dataset_id},
                    )
                ).scalar_one()

            job_ids.append(await _insert_job(pin_id=pin_id, state="claimed"))

            impact = await compute_removal_impact(workspace_id, created.id)

            assert impact.pin_count == 1
            assert impact.active_job_count == 1
        finally:
            await _delete_jobs(job_ids)
            await _cleanup_workspace(workspace_id)

    try:
        run_connections_test(scenario)
    finally:
        get_settings.cache_clear()


def test_compute_removal_impact_ignores_terminal_jobs(monkeypatch) -> None:
    """A ``done``/``failed`` job referencing this Connection's Dataset is
    history, not live dependent work — it must not block removal.
    """
    _configure_dev_master_key(monkeypatch)

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        job_ids: list[uuid.UUID] = []
        try:
            created = await create(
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
            dataset_id = uuid.uuid4()
            await _insert_dataset(workspace_id, created.id, dataset_id)
            job_ids.append(await _insert_job(dataset_id=dataset_id, state="done"))
            job_ids.append(await _insert_job(dataset_id=dataset_id, state="failed"))

            impact = await compute_removal_impact(workspace_id, created.id)

            assert impact.active_job_count == 0
        finally:
            await _delete_jobs(job_ids)
            await _cleanup_workspace(workspace_id)

    try:
        run_connections_test(scenario)
    finally:
        get_settings.cache_clear()


def test_compute_removal_impact_for_dependency_free_connection_is_empty(
    monkeypatch,
) -> None:
    _configure_dev_master_key(monkeypatch)

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        try:
            created = await create(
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

            impact = await compute_removal_impact(workspace_id, created.id)

            assert impact.has_dependents is False
            assert impact.dataset_count == 0
        finally:
            await _cleanup_workspace(workspace_id)

    try:
        run_connections_test(scenario)
    finally:
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_failed_probe_history_write_rolls_back_the_entire_rotation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unittest.mock import AsyncMock

    from backend.query.connection_health import ProbeOutcome, build_verdict
    from backend.query.connection_validator import ValidationStatus
    from backend.storage import connection_probes

    workspace = uuid.uuid4()
    await _seed_workspace(workspace)
    try:
        connection = await create(
            workspace,
            ConnectionDraft("Reports", "old.example", 5432, "gold", "reader", "old"),
        )
        verdict = build_verdict(ProbeOutcome(ValidationStatus.OK, 42))
        await save_health(workspace, connection.id, verdict)
        monkeypatch.setattr(
            connection_probes,
            "record_in",
            AsyncMock(side_effect=RuntimeError("probe history unavailable")),
        )
        with pytest.raises(RuntimeError, match="history unavailable"):
            await update_credentials(
                workspace,
                connection.id,
                ConnectionCredentialUpdate(host="new.example", password="new"),
                expected_revision=connection.credential_revision,
                verdict=build_verdict(ProbeOutcome(ValidationStatus.OK, 1)),
            )
        secret = await get(workspace, connection.id)
        assert secret and secret.host == "old.example" and secret.password == "old"
        public = await get_public(workspace, connection.id)
        assert public and public.health_latency_ms == 42
        history = await recent_probes(
            connection.id, since=datetime.now(UTC) - timedelta(minutes=1)
        )
        assert [sample.latency_ms for sample in history] == [42]
    finally:
        await _cleanup_workspace(workspace)


def test_starrocks_ca_rotation(monkeypatch):
    import ssl

    _configure_dev_master_key(monkeypatch)
    certs = ssl.create_default_context().get_ca_certs(binary_form=True)
    first, second = map(ssl.DER_cert_to_PEM_cert, certs[:2])

    async def body():
        workspace = uuid.uuid4()
        await _seed_workspace(workspace)
        try:
            stored = await create(
                workspace,
                ConnectionDraft(
                    "Test",
                    "db",
                    9030,
                    "core",
                    "reader",
                    "pw",
                    engine="starrocks",
                    tls=False,
                    tls_mode="verify_identity",
                    tls_ca_pem=first,
                ),
            )
            assert stored.tls and stored.tls_ca_pem == first
            for update, expected in [
                (ConnectionCredentialUpdate(password="new"), first),
                (ConnectionCredentialUpdate(password="new", tls_ca_pem=second), second),
                (ConnectionCredentialUpdate(password="new", tls_ca_pem=None), None),
                (ConnectionCredentialUpdate(password="new", tls_ca_pem=first), first),
                (ConnectionCredentialUpdate(password="new", tls_mode="required"), None),
                (ConnectionCredentialUpdate(password="new"), None),
            ]:
                updated = await update_credentials(
                    workspace,
                    stored.id,
                    update,
                )
                secret = await get(workspace, stored.id)
                assert updated is not None and secret is not None
                assert updated.tls_ca_pem == secret.tls_ca_pem == expected
                assert updated.tls == (secret.tls_mode == "verify_identity")
            assert secret is not None and secret.tls_mode == "required"
        finally:
            await _cleanup_workspace(workspace)

    run_connections_test(body)


def test_migration_0082_downgrade_refuses_required_or_custom_ca(monkeypatch):
    import importlib.util
    from pathlib import Path
    from types import SimpleNamespace

    spec = importlib.util.spec_from_file_location(
        "m0082",
        Path("backend/migrations/versions/0082_connection_tls_mode.py"),
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    dropped: list[str] = []

    def fake_bind(count: int):
        return SimpleNamespace(
            execute=lambda _stmt: SimpleNamespace(scalar_one=lambda: count)
        )

    monkeypatch.setattr(module.op, "get_bind", lambda: fake_bind(1))
    monkeypatch.setattr(module.op, "drop_column", lambda _t, c: dropped.append(c))
    with pytest.raises(RuntimeError, match="Cannot downgrade"):
        module.downgrade()
    assert dropped == []

    monkeypatch.setattr(module.op, "get_bind", lambda: fake_bind(0))
    module.downgrade()
    assert dropped == ["tls_ca_pem", "tls_mode"]
