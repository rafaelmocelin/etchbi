"""TDD test suite for the deterministic table profiler (phase1-24).

Test cycles:
  1. profile() returns ProfilingResult with correct top-level shape
  2. row_count comes from pg_class.reltuples (verified via fixture value)
  3. Column list assembled from pg_attribute rows
  4. Per-column stats (null_frac, n_distinct, top_values, min/max) from pg_stats
  5. profiling dict + configurator_state written to metadata DB
  6. All SQL issued passes validate_select_only (enforced by ValidatingStubPool)
  7. profile_dataset handler registered in HANDLERS
  8. Snapshot: known fixture → exact canonical output
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from typing import Any, cast

from sqlalchemy import text

from backend.query.pool import QueryResult
from backend.query.safety import validate_select_only
from backend.shared.db import get_engine, metadata_session

# ── stub pool ─────────────────────────────────────────────────────────────────


class ValidatingStubPool:
    """Runs validate_select_only on every call; returns preset fixture rows."""

    def __init__(self, responses: dict[str, QueryResult]) -> None:
        self._responses = responses
        self.calls: list[tuple[str, str]] = []

    async def execute(
        self,
        workspace_id: uuid.UUID,
        connection_id: uuid.UUID,
        sql: str,
        *,
        purpose: str,
        dataset_id: uuid.UUID | None = None,
        conversation_id: uuid.UUID | None = None,
    ) -> QueryResult:
        validate_select_only(sql)
        self.calls.append((sql, purpose))
        for key, result in self._responses.items():
            if key in sql:
                return result
        return QueryResult(rows=[])


# ── DB helpers ────────────────────────────────────────────────────────────────


def run_profiler_test(body: Callable[[], Awaitable[None]]) -> None:
    async def runner() -> None:
        get_engine.cache_clear()
        try:
            await body()
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    asyncio.run(runner())


async def _seed_workspace(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Profiler', 'profiler', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.commit()


async def _seed_connection(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
) -> None:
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
                    :pw_ct, :pw_nonce, 'v1'
                )
                """
            ),
            {
                "id": connection_id,
                "workspace_id": workspace_id,
                "pw_ct": b"ciphertext",
                "pw_nonce": b"nonce",
            },
        )
        await session.commit()


async def _seed_dataset(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    dataset_id: uuid.UUID,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO datasets (
                    id,
                    workspace_id,
                    connection_id,
                    schema_name,
                    table_name,
                    kind
                )
                VALUES (:id, :workspace_id, :connection_id, 'public', 'orders', 'table')
                """
            ),
            {
                "id": dataset_id,
                "workspace_id": workspace_id,
                "connection_id": connection_id,
            },
        )
        await session.commit()


async def _fetch_dataset_row(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
) -> dict[str, object]:
    async with metadata_session() as session:
        row = await session.execute(
            text(
                "SELECT profiling, configurator_state"
                " FROM datasets WHERE workspace_id = :ws AND id = :ds"
            ),
            {"ws": workspace_id, "ds": dataset_id},
        )
        return dict(row.mappings().one())


async def _cleanup(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM datasets WHERE workspace_id = :id"), {"id": workspace_id}
        )
        await session.execute(
            text("DELETE FROM connections WHERE workspace_id = :id"),
            {"id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :id"), {"id": workspace_id}
        )
        await session.commit()


# ── fixture data ──────────────────────────────────────────────────────────────

_COLUMN_ROWS: list[dict[str, object]] = [
    {"column_name": "id", "data_type": "integer"},
    {"column_name": "customer_name", "data_type": "text"},
    {"column_name": "amount", "data_type": "numeric"},
]

_ROW_COUNT_ROWS: list[dict[str, object]] = [{"row_count": 42}]

_STATS_ROWS = [
    {
        "attname": "id",
        "null_frac": 0.0,
        "n_distinct": -1.0,
        "most_common_vals": None,
        "most_common_freqs": None,
        "histogram_bounds": [1, 10, 20, 42],
    },
    {
        "attname": "customer_name",
        "null_frac": 0.05,
        "n_distinct": 35.0,
        "most_common_vals": ["Alice", "Bob", "Carol"],
        "most_common_freqs": [0.3, 0.2, 0.1],
        "histogram_bounds": None,
    },
    {
        "attname": "amount",
        "null_frac": 0.0,
        "n_distinct": -0.9,
        "most_common_vals": None,
        "most_common_freqs": None,
        "histogram_bounds": ["0.00", "50.00", "100.00"],
    },
]

_SAMPLE_ROWS: list[dict[str, object]] = [
    {"id": 1, "customer_name": "Alice", "amount": "99.99"},
    {"id": 2, "customer_name": "Bob", "amount": "49.50"},
]


def _make_stub() -> ValidatingStubPool:
    return ValidatingStubPool(
        {
            "pg_attribute": QueryResult(rows=_COLUMN_ROWS),
            "reltuples": QueryResult(rows=_ROW_COUNT_ROWS),
            "pg_stats": QueryResult(rows=_STATS_ROWS),
            "LIMIT 10": QueryResult(rows=_SAMPLE_ROWS),
        }
    )


async def _profile_fixture() -> object:
    workspace_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    await _seed_workspace(workspace_id)
    await _seed_connection(workspace_id, connection_id)
    await _seed_dataset(workspace_id, connection_id, dataset_id)
    return workspace_id, connection_id, dataset_id


# ── tests ─────────────────────────────────────────────────────────────────────

# Cycle 1 — top-level shape + row_count from reltuples + columns from pg_attribute


def test_profile_returns_result_with_correct_shape() -> None:
    from backend.semantic.profiler import ProfilingResult, profile

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)
        try:
            result = await profile(
                workspace_id,
                dataset_id,
                pool=cast(Any, _make_stub()),
            )

            assert isinstance(result, ProfilingResult)
            # row_count must come from pg_class.reltuples (fixture returns 42)
            assert result.row_count == 42
            assert result.column_count == 3
            assert len(result.columns) == 3
            assert len(result.sample_rows) == 2
            assert result.profiled_at  # non-empty ISO string
        finally:
            await _cleanup(workspace_id)

    run_profiler_test(scenario)


# Cycle 2 — per-column stats assembled correctly from pg_stats


def test_profile_assembles_column_stats_from_pg_stats() -> None:
    from backend.semantic.profiler import ColumnProfile, profile

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)
        try:
            result = await profile(
                workspace_id,
                dataset_id,
                pool=cast(Any, _make_stub()),
            )
            col = {c.name: c for c in result.columns}

            # id — no nulls, all-distinct (-1.0), min/max from histogram_bounds
            assert col["id"] == ColumnProfile(
                name="id",
                data_type="integer",
                nullable_fraction=0.0,
                n_distinct=-1.0,
                top_values=[],
                min_value="1",
                max_value="42",
            )

            # customer_name — 5% nulls, top values, no histogram
            assert col["customer_name"] == ColumnProfile(
                name="customer_name",
                data_type="text",
                nullable_fraction=0.05,
                n_distinct=35.0,
                top_values=["Alice", "Bob", "Carol"],
                min_value=None,
                max_value=None,
            )

            # amount — histogram-based min/max
            assert col["amount"].min_value == "0.00"
            assert col["amount"].max_value == "100.00"
        finally:
            await _cleanup(workspace_id)

    run_profiler_test(scenario)


# Cycle 3 — result written to metadata DB


def test_profile_writes_profiling_to_dataset_and_sets_state() -> None:
    from backend.semantic.profiler import profile

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)
        try:
            await profile(workspace_id, dataset_id, pool=cast(Any, _make_stub()))

            row = await _fetch_dataset_row(workspace_id, dataset_id)
            profiling = row["profiling"]

            assert isinstance(profiling, dict)
            assert profiling["row_count"] == 42
            assert profiling["column_count"] == 3
            assert len(profiling["columns"]) == 3
            assert "profiled_at" in profiling
            # Each column dict has all required keys
            col0 = profiling["columns"][0]
            for key in (
                "name",
                "data_type",
                "nullable_fraction",
                "n_distinct",
                "top_values",
                "min_value",
                "max_value",
            ):
                assert key in col0, f"missing key {key!r} in column dict"
            assert row["configurator_state"] == "pending"
        finally:
            await _cleanup(workspace_id)

    run_profiler_test(scenario)


# Cycle 4 — all SQL passes safety harness (enforced by ValidatingStubPool)
#           and is tagged with the profile_table purpose


def test_profile_issues_only_safe_select_sql_with_correct_purpose() -> None:
    from backend.semantic.profiler import profile

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)
        try:
            stub = _make_stub()
            await profile(workspace_id, dataset_id, pool=cast(Any, stub))

            # Exactly 4 queries: columns, row_count, stats, sample
            assert len(stub.calls) == 4
            for _sql, purpose in stub.calls:
                assert purpose == "profile_table"
            # SQL validity already enforced by ValidatingStubPool.execute()
        finally:
            await _cleanup(workspace_id)

    run_profiler_test(scenario)


# Cycle 5 — profile_dataset registered in HANDLERS


def test_profile_dataset_handler_registered() -> None:
    from backend.jobs.worker import HANDLERS

    assert "profile_dataset" in HANDLERS


# Cycle 6 — snapshot: known fixture → exact canonical column list


def test_profile_snapshot_matches_known_fixture_output() -> None:
    from backend.semantic.profiler import ColumnProfile, profile

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)
        try:
            result = await profile(
                workspace_id,
                dataset_id,
                pool=cast(Any, _make_stub()),
            )

            expected_columns = [
                ColumnProfile(
                    name="id",
                    data_type="integer",
                    nullable_fraction=0.0,
                    n_distinct=-1.0,
                    top_values=[],
                    min_value="1",
                    max_value="42",
                ),
                ColumnProfile(
                    name="customer_name",
                    data_type="text",
                    nullable_fraction=0.05,
                    n_distinct=35.0,
                    top_values=["Alice", "Bob", "Carol"],
                    min_value=None,
                    max_value=None,
                ),
                ColumnProfile(
                    name="amount",
                    data_type="numeric",
                    nullable_fraction=0.0,
                    n_distinct=-0.9,
                    top_values=[],
                    min_value="0.00",
                    max_value="100.00",
                ),
            ]

            assert result.row_count == 42
            assert result.column_count == 3
            assert result.columns == expected_columns
            assert result.sample_rows == _SAMPLE_ROWS
        finally:
            await _cleanup(workspace_id)

    run_profiler_test(scenario)


# Additional: reltuples=-1 (un-ANALYZEd table) clamps to 0


def test_profile_clamps_negative_reltuples_to_zero() -> None:
    from backend.semantic.profiler import profile

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)
        try:
            stub = ValidatingStubPool(
                {
                    "pg_attribute": QueryResult(rows=_COLUMN_ROWS),
                    "reltuples": QueryResult(rows=[{"row_count": -1}]),
                    "pg_stats": QueryResult(rows=_STATS_ROWS),
                    "LIMIT 10": QueryResult(rows=_SAMPLE_ROWS),
                }
            )
            result = await profile(workspace_id, dataset_id, pool=cast(Any, stub))
            assert result.row_count == 0
        finally:
            await _cleanup(workspace_id)

    run_profiler_test(scenario)


# Additional: SQL escaping contract — _esc_literal and _sample_sql relation quoting


def test_esc_literal_escapes_single_quotes() -> None:
    from backend.query.adapters.postgresql_profile import _esc_literal

    assert _esc_literal("O'Reilly") == "O''Reilly"
    assert _esc_literal("safe_name") == "safe_name"
    assert _esc_literal("it's a ''test''") == "it''s a ''''test''''"


def test_sample_sql_quotes_the_relation() -> None:
    from backend.query.adapters.postgresql_profile import _sample_sql

    assert _sample_sql("public", "orders") == 'SELECT * FROM "public"."orders" LIMIT 10'
    # A table literally named gold.daily_conversion inside public must be quoted
    # as a single identifier, not split on the dot.
    assert (
        _sample_sql("public", "gold.daily_conversion")
        == 'SELECT * FROM "public"."gold.daily_conversion" LIMIT 10'
    )
