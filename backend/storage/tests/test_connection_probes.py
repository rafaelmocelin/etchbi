from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import text

from backend.query.connection_health import ConnectionHealthStatus, HealthVerdict
from backend.shared.config import get_settings
from backend.shared.db import get_engine, metadata_session
from backend.storage.connection_probes import recent, record
from backend.storage.connections import ConnectionDraft, create


def run_probes_test(body) -> None:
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
                " VALUES (:id, 'Probes', 'probes', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.commit()


async def _cleanup_workspace(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM connections WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.commit()


async def _insert_probe_row(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    *,
    probed_at: datetime,
    ok: bool = True,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO connection_probes
                    (id, workspace_id, connection_id, probed_at, ok,
                     latency_ms, health_status, error_code)
                VALUES
                    (:id, :workspace_id, :connection_id, :probed_at, :ok,
                     40, 'ok', NULL)
                """
            ),
            {
                "id": uuid.uuid4(),
                "workspace_id": workspace_id,
                "connection_id": connection_id,
                "probed_at": probed_at,
                "ok": ok,
            },
        )
        await session.commit()


_OK_VERDICT = HealthVerdict(
    ok=True,
    health=ConnectionHealthStatus.OK,
    latency_ms=42,
    server_version="16.2",
    is_read_only=True,
    table_count=7,
    error_code=None,
    error_detail=None,
)

_DOWN_VERDICT = HealthVerdict(
    ok=False,
    health=ConnectionHealthStatus.UNREACHABLE,
    latency_ms=None,
    server_version=None,
    is_read_only=True,
    table_count=None,
    error_code="network_error",
    error_detail="Could not reach the database host.",
)


def test_record_appends_a_row_readable_via_recent(monkeypatch) -> None:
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
            now = datetime(2026, 7, 31, 12, 0, tzinfo=UTC)

            await record(workspace_id, connection.id, _OK_VERDICT, now=now)

            samples = await recent(connection.id, since=now - timedelta(days=1))
            assert len(samples) == 1
            assert samples[0].ok is True
            assert samples[0].latency_ms == 42
            assert samples[0].health_status == "ok"
            assert samples[0].error_code is None
            assert samples[0].probed_at == now
        finally:
            await _cleanup_workspace(workspace_id)

    try:
        run_probes_test(scenario)
    finally:
        get_settings.cache_clear()


def test_record_captures_a_failed_verdict(monkeypatch) -> None:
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
            now = datetime(2026, 7, 31, 12, 0, tzinfo=UTC)

            await record(workspace_id, connection.id, _DOWN_VERDICT, now=now)

            samples = await recent(connection.id, since=now - timedelta(days=1))
            assert len(samples) == 1
            assert samples[0].ok is False
            assert samples[0].latency_ms is None
            assert samples[0].health_status == "unreachable"
            assert samples[0].error_code == "network_error"
        finally:
            await _cleanup_workspace(workspace_id)

    try:
        run_probes_test(scenario)
    finally:
        get_settings.cache_clear()


def test_recent_excludes_rows_before_since(monkeypatch) -> None:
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
            now = datetime(2026, 7, 31, 12, 0, tzinfo=UTC)
            await _insert_probe_row(
                workspace_id, connection.id, probed_at=now - timedelta(days=2)
            )
            await _insert_probe_row(
                workspace_id, connection.id, probed_at=now - timedelta(hours=1)
            )

            samples = await recent(connection.id, since=now - timedelta(days=1))

            assert len(samples) == 1
            assert samples[0].probed_at == now - timedelta(hours=1)
        finally:
            await _cleanup_workspace(workspace_id)

    try:
        run_probes_test(scenario)
    finally:
        get_settings.cache_clear()


def test_record_prunes_rows_past_seven_day_retention(monkeypatch) -> None:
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
            now = datetime(2026, 7, 31, 12, 0, tzinfo=UTC)
            # Just past the 7-day retention boundary.
            await _insert_probe_row(
                workspace_id, connection.id, probed_at=now - timedelta(days=8)
            )
            # Just inside it — must survive the prune.
            await _insert_probe_row(
                workspace_id, connection.id, probed_at=now - timedelta(days=6)
            )

            await record(workspace_id, connection.id, _OK_VERDICT, now=now)

            samples = await recent(connection.id, since=now - timedelta(days=30))
            probed_ats = {s.probed_at for s in samples}
            assert now - timedelta(days=8) not in probed_ats
            assert now - timedelta(days=6) in probed_ats
            assert now in probed_ats
            assert len(samples) == 2
        finally:
            await _cleanup_workspace(workspace_id)

    try:
        run_probes_test(scenario)
    finally:
        get_settings.cache_clear()


def test_recent_is_scoped_to_the_requested_connection(monkeypatch) -> None:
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
            now = datetime(2026, 7, 31, 12, 0, tzinfo=UTC)
            await record(workspace_id, connection_a.id, _OK_VERDICT, now=now)
            await record(workspace_id, connection_b.id, _DOWN_VERDICT, now=now)

            samples_a = await recent(connection_a.id, since=now - timedelta(days=1))
            samples_b = await recent(connection_b.id, since=now - timedelta(days=1))

            assert len(samples_a) == 1 and samples_a[0].ok is True
            assert len(samples_b) == 1 and samples_b[0].ok is False
        finally:
            await _cleanup_workspace(workspace_id)

    try:
        run_probes_test(scenario)
    finally:
        get_settings.cache_clear()
