"""Tests for the latest-data-date anchor refresh (compute + cache)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any, cast

from sqlalchemy import text

from backend.semantic.latest_data_date import (
    latest_data_date_iso,
    refresh_latest_data_date,
    resolve_dataset_date_column,
)
from backend.shared.db import get_engine, metadata_session


def run_db[T](coro: Awaitable[T]) -> T:
    async def runner() -> T:
        get_engine.cache_clear()
        try:
            return await coro
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    return asyncio.run(runner())


def test_latest_data_date_iso_normalizes_to_utc_before_selecting_date() -> None:
    local_time = datetime(
        2026,
        6,
        11,
        1,
        0,
        tzinfo=timezone(timedelta(hours=3)),
    )

    assert latest_data_date_iso(local_time) == "2026-06-10"
    assert latest_data_date_iso("2026-06-11T01:00:00+03:00") == "2026-06-10"


async def _seed(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    dataset_id: uuid.UUID,
    *,
    semantic_layer: str,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, :name, :slug, 'internal')"
            ),
            {
                "id": workspace_id,
                "name": "Anchor",
                "slug": f"anchor-{workspace_id.hex[:8]}",
            },
        )
        await session.execute(
            text(
                "INSERT INTO connections "
                "(id, workspace_id, name, host, port, database_name, username,"
                " password_ciphertext, password_nonce, password_key_version)"
                " VALUES (:id, :ws, 'W', 'db', 5432, 'etchbi', 'r',"
                " :ct, :nonce, 'v1')"
            ),
            {"id": connection_id, "ws": workspace_id, "ct": b"ct", "nonce": b"n"},
        )
        await session.execute(
            text(
                """
                INSERT INTO datasets (
                    id, workspace_id, connection_id, schema_name, table_name,
                    kind, configurator_state, semantic_layer
                ) VALUES (
                    :id, :ws, :conn, 'public', 'orders',
                    'table', 'ready', CAST(:semantic_layer AS jsonb)
                )
                """
            ),
            {
                "id": dataset_id,
                "ws": workspace_id,
                "conn": connection_id,
                "semantic_layer": semantic_layer,
            },
        )
        await session.commit()


async def _cleanup(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM datasets WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM connections WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :ws"),
            {"ws": workspace_id},
        )
        await session.commit()


async def _stored_latest_data_date(dataset_id: uuid.UUID) -> datetime | None:
    async with metadata_session() as session:
        result = await session.execute(
            text("SELECT latest_data_date FROM datasets WHERE id = :id"),
            {"id": dataset_id},
        )
        return result.scalar_one()


class _StubPool:
    def __init__(self, max_value: object) -> None:
        self.max_value = max_value
        self.calls: list[str] = []

    async def execute(
        self,
        workspace_id,
        connection_id,
        sql,
        *,
        purpose,
        dataset_id=None,
        conversation_id=None,
    ):
        assert purpose == "refresh_latest_data_date"
        self.calls.append(sql)
        return type(
            "QueryResult",
            (),
            {"rows": [{"latest_data_date": self.max_value}]},
        )()


# ── resolve_dataset_date_column ───────────────────────────────────────────────


def test_resolve_dataset_date_column_prefers_canonical_timestamp() -> None:
    layer: dict[str, object] = {
        "table": {"canonical_timestamp": "ordered_at"},
        "columns": [{"name": "created_at", "type": "timestamp"}],
    }
    assert resolve_dataset_date_column(layer) == "ordered_at"


def test_resolve_dataset_date_column_falls_back_to_legacy_and_columns() -> None:
    assert (
        resolve_dataset_date_column({"default_time_dimension": "ordered_at"})
        == "ordered_at"
    )
    assert (
        resolve_dataset_date_column({"time_dimensions": ["ordered_at"]}) == "ordered_at"
    )
    assert (
        resolve_dataset_date_column(
            {"columns": [{"name": "created_at", "type": "timestamptz"}]}
        )
        == "created_at"
    )
    assert resolve_dataset_date_column({"columns": [{"name": "amount"}]}) is None


# ── refresh_latest_data_date ──────────────────────────────────────────────────


def test_refresh_computes_max_through_pool_and_caches_it() -> None:
    workspace_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(
        _seed(
            workspace_id,
            connection_id,
            dataset_id,
            semantic_layer=(
                '{"version":1,"table":{"canonical_timestamp":"ordered_at"},'
                '"columns":[{"name":"ordered_at","type":"timestamp"}]}'
            ),
        )
    )

    stub = _StubPool(max_value=datetime(2026, 5, 15, 9, 30, tzinfo=UTC))
    try:
        anchor = run_db(
            refresh_latest_data_date(workspace_id, dataset_id, pool=cast(Any, stub))
        )

        assert anchor == datetime(2026, 5, 15, 9, 30, tzinfo=UTC)
        assert stub.calls == [
            'SELECT MAX("ordered_at") AS latest_data_date'
            ' FROM "public"."orders" LIMIT 1'
        ]
        assert run_db(_stored_latest_data_date(dataset_id)) == datetime(
            2026, 5, 15, 9, 30, tzinfo=UTC
        )
    finally:
        run_db(_cleanup(workspace_id))


def test_refresh_normalizes_date_values_to_utc_midnight() -> None:
    workspace_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(
        _seed(
            workspace_id,
            connection_id,
            dataset_id,
            semantic_layer=(
                '{"version":1,"table":{"canonical_timestamp":"order_date"},'
                '"columns":[{"name":"order_date","type":"date"}]}'
            ),
        )
    )

    stub = _StubPool(max_value=date(2026, 5, 15))
    try:
        anchor = run_db(
            refresh_latest_data_date(workspace_id, dataset_id, pool=cast(Any, stub))
        )

        assert anchor == datetime(2026, 5, 15, tzinfo=UTC)
        assert run_db(_stored_latest_data_date(dataset_id)) == datetime(
            2026, 5, 15, tzinfo=UTC
        )
    finally:
        run_db(_cleanup(workspace_id))


def test_refresh_stores_null_when_no_date_column_without_touching_pool() -> None:
    workspace_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(
        _seed(
            workspace_id,
            connection_id,
            dataset_id,
            semantic_layer='{"version":1,"columns":[{"name":"amount"}]}',
        )
    )

    stub = _StubPool(max_value=None)
    try:
        anchor = run_db(
            refresh_latest_data_date(workspace_id, dataset_id, pool=cast(Any, stub))
        )

        assert anchor is None
        assert stub.calls == []
        assert run_db(_stored_latest_data_date(dataset_id)) is None
    finally:
        run_db(_cleanup(workspace_id))


def test_refresh_stores_null_when_table_is_empty() -> None:
    workspace_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(
        _seed(
            workspace_id,
            connection_id,
            dataset_id,
            semantic_layer=(
                '{"version":1,"table":{"canonical_timestamp":"ordered_at"},'
                '"columns":[{"name":"ordered_at","type":"timestamp"}]}'
            ),
        )
    )

    stub = _StubPool(max_value=None)
    try:
        anchor = run_db(
            refresh_latest_data_date(workspace_id, dataset_id, pool=cast(Any, stub))
        )

        assert anchor is None
        assert run_db(_stored_latest_data_date(dataset_id)) is None
    finally:
        run_db(_cleanup(workspace_id))


def test_editing_the_date_column_invalidates_a_previous_and_inflight_anchor() -> None:
    from backend.storage import datasets

    workspace_id, connection_id, dataset_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    async def scenario() -> None:
        await _seed(
            workspace_id,
            connection_id,
            dataset_id,
            semantic_layer='{"table":{"canonical_timestamp":"ordered_at"}}',
        )
        try:
            original = await datasets.set_latest_data_date(
                workspace_id, dataset_id, datetime(2026, 5, 10, tzinfo=UTC)
            )
            assert original is not None
            updated = await datasets.update_semantic_layer(
                workspace_id,
                dataset_id,
                {"table": {"canonical_timestamp": "shipped_at"}},
                if_match=datasets.build_semantic_layer_etag(
                    schema_version=original.schema_version,
                    semantic_layer=original.semantic_layer,
                ),
            )
            assert updated and updated.latest_data_date is None
            assert updated.latest_data_date_computed_at is None
            # A late MAX for ordered_at must not overwrite the new date column.
            late = await datasets.set_latest_data_date(
                workspace_id,
                dataset_id,
                datetime(2026, 5, 11, tzinfo=UTC),
                expected=original,
            )
            assert late is None
            assert await _stored_latest_data_date(dataset_id) is None
            stub = _StubPool(date(2026, 5, 17))
            fresh = await refresh_latest_data_date(
                workspace_id, dataset_id, pool=cast(Any, stub)
            )
            assert fresh == datetime(2026, 5, 17, tzinfo=UTC)
            assert 'MAX("shipped_at")' in stub.calls[0]
            # A file replacement or a second probe may publish its own date
            # between this query and the metadata write, even with the same column.
            assert (
                await datasets.set_latest_data_date(
                    workspace_id, dataset_id, None, expected=updated
                )
                is None
            )
            assert await _stored_latest_data_date(dataset_id) == fresh
        finally:
            await _cleanup(workspace_id)

    run_db(scenario())


def test_lazy_date_retries_failures_but_only_probes_an_empty_table_once() -> None:
    from unittest.mock import AsyncMock

    from backend.query.pool import QueryResult
    from backend.semantic.latest_data_date import ensure_latest_data_date
    from backend.shared.errors import StatementTimeout
    from backend.storage import datasets

    workspace, connection, dataset = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    async def scenario() -> None:
        await _seed(
            workspace,
            connection,
            dataset,
            semantic_layer='{"table":{"canonical_timestamp":"ordered_at"}}',
        )
        try:
            before = await datasets.get(workspace, dataset)
            assert before
            pool = AsyncMock()
            pool.execute.side_effect = [
                StatementTimeout("read timed out"),
                QueryResult(rows=[{"latest_data_date": None}]),
            ]
            failed = await ensure_latest_data_date(before, pool=pool)
            assert failed.latest_data_date_computed_at is None
            empty = await ensure_latest_data_date(failed, pool=pool)
            assert empty.latest_data_date is None
            assert empty.latest_data_date_computed_at is not None
            assert await ensure_latest_data_date(empty, pool=pool) == empty
            assert pool.execute.await_count == 2
        finally:
            await _cleanup(workspace)

    run_db(scenario())
