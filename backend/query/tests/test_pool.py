from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable
from typing import Any, cast

import pytest
from sqlalchemy import text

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


async def _seed_workspace(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Query Pool', 'query-pool', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.commit()


async def _seed_conversation(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    dataset_id: uuid.UUID,
    conversation_id: uuid.UUID,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO connections"
                " (id, workspace_id, name, host, port, database_name, username,"
                "  password_ciphertext, password_nonce, password_key_version)"
                " VALUES (:id, :ws, 'Test', 'h', 5432, 'db', 'u', :ct, :nonce, 'v1')"
            ),
            {"id": connection_id, "ws": workspace_id, "ct": b"ct", "nonce": b"n"},
        )
        await session.execute(
            text(
                "INSERT INTO datasets"
                " (id, workspace_id, connection_id, schema_name, table_name, kind)"
                " VALUES (:id, :ws, :conn, 'public', 'orders', 'table')"
            ),
            {"id": dataset_id, "ws": workspace_id, "conn": connection_id},
        )
        await session.execute(
            text(
                "INSERT INTO conversations (id, workspace_id, dataset_id)"
                " VALUES (:id, :ws, :ds)"
            ),
            {"id": conversation_id, "ws": workspace_id, "ds": dataset_id},
        )
        await session.commit()


async def _cleanup_workspace(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM query_executions WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text(
                "DELETE FROM conversation_turns"
                " WHERE conversation_id IN ("
                "  SELECT id FROM conversations WHERE workspace_id = :ws"
                " )"
            ),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM conversations WHERE workspace_id = :workspace_id"),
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


async def _fetch_query_executions(workspace_id: uuid.UUID) -> list[dict[str, object]]:
    async with metadata_session() as session:
        rows = await session.execute(
            text(
                """
                SELECT workspace_id, dataset_id, conversation_id, sql_text, sql_purpose,
                       row_count, duration_ms, error_code
                FROM query_executions
                WHERE workspace_id = :workspace_id
                ORDER BY created_at ASC, id ASC
                """
            ),
            {"workspace_id": workspace_id},
        )
        return [dict(row) for row in rows.mappings()]


class FakeConnection:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self.rows = rows
        self.queries: list[str] = []
        self.error: Exception | None = None

    def transaction(self, *, readonly: bool):
        assert readonly is True
        return _AcquireContext(self)

    async def fetch(self, query: str) -> list[dict[str, object]]:
        self.queries.append(query)
        if self.error is not None:
            raise self.error
        return self.rows


class _AcquireContext:
    def __init__(self, connection: FakeConnection) -> None:
        self._connection = connection

    async def __aenter__(self) -> FakeConnection:
        return self._connection

    async def __aexit__(self, exc_type, exc, tb) -> None:
        return None


class FakePool:
    def __init__(self, connection: FakeConnection) -> None:
        self.connection = connection

    def acquire(self) -> _AcquireContext:
        return _AcquireContext(self.connection)


def test_execute_injects_row_cap_and_writes_query_execution() -> None:
    from backend.query.pool import CustomerConnectionConfig, CustomerPool

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        conversation_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_conversation(
            workspace_id,
            connection_id,
            dataset_id,
            conversation_id,
        )
        try:
            fake_connection = FakeConnection(rows=[{"value": 1}])
            fake_pool = FakePool(fake_connection)
            pool_factory_calls: list[dict[str, object]] = []

            async def connection_lookup(
                requested_workspace_id: uuid.UUID,
                requested_connection_id: uuid.UUID,
            ) -> CustomerConnectionConfig:
                assert requested_workspace_id == workspace_id
                assert requested_connection_id == connection_id
                return CustomerConnectionConfig(
                    workspace_id=workspace_id,
                    connection_id=connection_id,
                    host="warehouse.internal",
                    port=5432,
                    database_name="analytics",
                    username="readonly",
                    password="super-secret",
                )

            async def pool_factory(**kwargs) -> FakePool:
                pool_factory_calls.append(kwargs)
                return fake_pool

            customer_pool = CustomerPool(
                connection_lookup=cast(Any, connection_lookup),
                pool_factory=pool_factory,
            )

            result = await customer_pool.execute(
                workspace_id,
                connection_id,
                "SELECT 1 AS value",
                purpose="list_tables",
                dataset_id=dataset_id,
                conversation_id=conversation_id,
            )

            assert result.rows == [{"value": 1}]
            assert fake_connection.queries == [
                "SELECT * FROM (SELECT 1 AS value\n) AS etchbi_query LIMIT 10001"
            ]
            assert len(pool_factory_calls) == 1
            assert pool_factory_calls[0]["min_size"] == 2
            assert pool_factory_calls[0]["max_size"] == 10
            assert pool_factory_calls[0]["server_settings"] == {
                "statement_timeout": "30000"
            }

            executions = await _fetch_query_executions(workspace_id)
            assert executions == [
                {
                    "workspace_id": workspace_id,
                    "dataset_id": dataset_id,
                    "conversation_id": conversation_id,
                    "sql_text": "SELECT 1 AS value",
                    "sql_purpose": "list_tables",
                    "row_count": 1,
                    "duration_ms": executions[0]["duration_ms"],
                    "error_code": None,
                }
            ]
            assert isinstance(executions[0]["duration_ms"], int)
            assert executions[0]["duration_ms"] >= 0
        finally:
            await _cleanup_workspace(workspace_id)

    run_db(scenario())


def test_execute_casts_untyped_date_interval_operands_before_fetch() -> None:
    from backend.query.pool import CustomerConnectionConfig, CustomerPool

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        try:
            fake_connection = FakeConnection(rows=[{"value": 1}])

            async def connection_lookup(
                requested_workspace_id: uuid.UUID,
                requested_connection_id: uuid.UUID,
            ) -> CustomerConnectionConfig:
                del requested_workspace_id, requested_connection_id
                return CustomerConnectionConfig(
                    workspace_id=workspace_id,
                    connection_id=connection_id,
                    host="warehouse.internal",
                    port=5432,
                    database_name="analytics",
                    username="readonly",
                    password="super-secret",
                )

            async def pool_factory(**kwargs) -> FakePool:
                del kwargs
                return FakePool(fake_connection)

            customer_pool = CustomerPool(
                connection_lookup=cast(Any, connection_lookup),
                pool_factory=pool_factory,
            )
            sql = "SELECT '2026-08-06' - INTERVAL '30 days' AS start_date"

            await customer_pool.execute(
                workspace_id,
                connection_id,
                sql,
                purpose="answer_question",
            )

            fetched = fake_connection.queries[0]
            assert "2026-08-06" in fetched
            assert " as date)" in fetched.lower() or "::date" in fetched.lower()
            executions = await _fetch_query_executions(workspace_id)
            assert len(executions) == 1
            recorded = executions[0]["sql_text"]
            assert recorded != sql
            assert isinstance(recorded, str)
            assert " as date)" in recorded.lower() or "::date" in recorded.lower()
        finally:
            await _cleanup_workspace(workspace_id)

    run_db(scenario())


def test_execute_raises_row_limit_exceeded_for_10001_rows() -> None:
    from backend.query.pool import CustomerConnectionConfig, CustomerPool
    from backend.shared.errors import RowLimitExceeded

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        try:
            fake_connection = FakeConnection(
                rows=[{"value": index} for index in range(10_001)]
            )

            async def connection_lookup(
                requested_workspace_id: uuid.UUID,
                requested_connection_id: uuid.UUID,
            ) -> CustomerConnectionConfig:
                assert requested_workspace_id == workspace_id
                assert requested_connection_id == connection_id
                return CustomerConnectionConfig(
                    workspace_id=workspace_id,
                    connection_id=connection_id,
                    host="warehouse.internal",
                    port=5432,
                    database_name="analytics",
                    username="readonly",
                    password="super-secret",
                )

            async def pool_factory(**kwargs) -> FakePool:
                return FakePool(fake_connection)

            customer_pool = CustomerPool(
                connection_lookup=cast(Any, connection_lookup),
                pool_factory=pool_factory,
            )

            with pytest.raises(RowLimitExceeded):
                await customer_pool.execute(
                    workspace_id,
                    connection_id,
                    "SELECT generate_series(1, 10001) AS value",
                    purpose="profile_table",
                )

            executions = await _fetch_query_executions(workspace_id)
            assert len(executions) == 1
            assert executions[0]["row_count"] == 10_001
            assert executions[0]["error_code"] == "RowLimitExceeded"
        finally:
            await _cleanup_workspace(workspace_id)

    run_db(scenario())


def test_execute_maps_driver_timeout_to_statement_timeout() -> None:
    import asyncpg  # type: ignore[import-untyped]

    from backend.query.pool import CustomerConnectionConfig, CustomerPool
    from backend.shared.errors import StatementTimeout

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        try:
            fake_connection = FakeConnection(rows=[])
            fake_connection.error = asyncpg.QueryCanceledError(
                "canceling statement due to statement timeout"
            )

            async def connection_lookup(
                requested_workspace_id: uuid.UUID,
                requested_connection_id: uuid.UUID,
            ) -> CustomerConnectionConfig:
                assert requested_workspace_id == workspace_id
                assert requested_connection_id == connection_id
                return CustomerConnectionConfig(
                    workspace_id=workspace_id,
                    connection_id=connection_id,
                    host="warehouse.internal",
                    port=5432,
                    database_name="analytics",
                    username="readonly",
                    password="super-secret",
                )

            async def pool_factory(**kwargs) -> FakePool:
                return FakePool(fake_connection)

            customer_pool = CustomerPool(
                connection_lookup=cast(Any, connection_lookup),
                pool_factory=pool_factory,
            )

            with pytest.raises(StatementTimeout):
                await customer_pool.execute(
                    workspace_id,
                    connection_id,
                    "SELECT 1",
                    purpose="profile_table",
                )

            executions = await _fetch_query_executions(workspace_id)
            assert len(executions) == 1
            assert executions[0]["row_count"] is None
            assert executions[0]["error_code"] == "StatementTimeout"
        finally:
            await _cleanup_workspace(workspace_id)

    run_db(scenario())


def test_execute_maps_pool_connect_failure_to_connection_refused() -> None:
    from backend.query.pool import CustomerConnectionConfig, CustomerPool
    from backend.shared.errors import ConnectionRefused

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        try:

            async def connection_lookup(
                requested_workspace_id: uuid.UUID,
                requested_connection_id: uuid.UUID,
            ) -> CustomerConnectionConfig:
                assert requested_workspace_id == workspace_id
                assert requested_connection_id == connection_id
                return CustomerConnectionConfig(
                    workspace_id=workspace_id,
                    connection_id=connection_id,
                    host="127.0.0.1",
                    port=5433,
                    database_name="sample",
                    username="readonly",
                    password="super-secret",
                )

            async def pool_factory(**kwargs) -> FakePool:
                del kwargs
                raise OSError("connect call failed")

            customer_pool = CustomerPool(
                connection_lookup=cast(Any, connection_lookup),
                pool_factory=pool_factory,
            )

            with pytest.raises(
                ConnectionRefused,
                match="Customer database connection is unavailable for this query.",
            ):
                await customer_pool.execute(
                    workspace_id,
                    connection_id,
                    "SELECT 1",
                    purpose="list_tables",
                )

            executions = await _fetch_query_executions(workspace_id)
            assert len(executions) == 1
            assert executions[0]["row_count"] is None
            assert executions[0]["error_code"] == "ConnectionRefused"
        finally:
            await _cleanup_workspace(workspace_id)

    run_db(scenario())


def test_execute_maps_postgres_connection_failure_to_connection_error() -> None:
    import asyncpg

    from backend.query.pool import CustomerConnectionConfig, CustomerPool
    from backend.shared.errors import CustomerConnectionError

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        try:

            async def connection_lookup(
                requested_workspace_id: uuid.UUID,
                requested_connection_id: uuid.UUID,
            ) -> CustomerConnectionConfig:
                assert requested_workspace_id == workspace_id
                assert requested_connection_id == connection_id
                return CustomerConnectionConfig(
                    workspace_id=workspace_id,
                    connection_id=connection_id,
                    host="warehouse.internal",
                    port=5432,
                    database_name="analytics",
                    username="readonly",
                    password="never-log-this",
                )

            async def pool_factory(**kwargs) -> FakePool:
                del kwargs
                raise asyncpg.ConnectionDoesNotExistError("connection lost")

            customer_pool = CustomerPool(
                connection_lookup=cast(Any, connection_lookup),
                pool_factory=pool_factory,
            )

            with pytest.raises(CustomerConnectionError) as raised:
                await customer_pool.execute(
                    workspace_id,
                    connection_id,
                    "SELECT 1",
                    purpose="profile_table",
                )

            assert "warehouse.internal" not in str(raised.value)
            assert "never-log-this" not in str(raised.value)
            executions = await _fetch_query_executions(workspace_id)
            assert len(executions) == 1
            assert executions[0]["error_code"] == "CustomerConnectionError"
        finally:
            await _cleanup_workspace(workspace_id)

    run_db(scenario())


class ClosableFakePool(FakePool):
    def __init__(self, connection: FakeConnection) -> None:
        super().__init__(connection)
        self.close_calls = 0

    async def close(self) -> None:
        self.close_calls += 1


class TrackingAcquireContext(_AcquireContext):
    def __init__(self, connection: FakeConnection) -> None:
        super().__init__(connection)
        self.exit_calls = 0

    async def __aexit__(self, exc_type, exc, tb) -> None:
        self.exit_calls += 1
        return None


class TrackingPool(FakePool):
    def __init__(self, connection: FakeConnection) -> None:
        super().__init__(connection)
        self.acquire_context = TrackingAcquireContext(connection)

    def acquire(self) -> TrackingAcquireContext:
        return self.acquire_context


class BlockingConnection(FakeConnection):
    def __init__(self) -> None:
        super().__init__(rows=[])
        self.started = asyncio.Event()
        self.released = asyncio.Event()

    async def fetch(self, query: str) -> list[dict[str, object]]:
        self.queries.append(query)
        self.started.set()
        await self.released.wait()
        return self.rows


def test_execute_evicts_lru_pool_and_closes_it() -> None:
    from backend.query.pool import CustomerConnectionConfig, CustomerPool

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_ids = [uuid.uuid4(), uuid.uuid4(), uuid.uuid4()]
        await _seed_workspace(workspace_id)
        try:
            created_pools: list[ClosableFakePool] = []

            async def connection_lookup(
                requested_workspace_id: uuid.UUID,
                requested_connection_id: uuid.UUID,
            ) -> CustomerConnectionConfig:
                assert requested_workspace_id == workspace_id
                assert requested_connection_id in connection_ids
                return CustomerConnectionConfig(
                    workspace_id=workspace_id,
                    connection_id=requested_connection_id,
                    host="warehouse.internal",
                    port=5432,
                    database_name="analytics",
                    username="readonly",
                    password="super-secret",
                )

            async def pool_factory(**kwargs) -> ClosableFakePool:
                del kwargs
                pool = ClosableFakePool(FakeConnection(rows=[{"value": 1}]))
                created_pools.append(pool)
                return pool

            customer_pool = CustomerPool(
                connection_lookup=cast(Any, connection_lookup),
                pool_factory=pool_factory,
                max_cached_pools=2,
            )

            # Use connection 0, then 1, then 0 again (0 becomes most-recently-used).
            await customer_pool.execute(
                workspace_id, connection_ids[0], "SELECT 1", purpose="list_tables"
            )
            await customer_pool.execute(
                workspace_id, connection_ids[1], "SELECT 1", purpose="list_tables"
            )
            await customer_pool.execute(
                workspace_id, connection_ids[0], "SELECT 1", purpose="list_tables"
            )
            # Adding connection 2 exceeds max_cached_pools=2; connection 1 is LRU.
            await customer_pool.execute(
                workspace_id, connection_ids[2], "SELECT 1", purpose="list_tables"
            )

            assert len(created_pools) == 3
            # Connection 1's pool was evicted and closed.
            assert created_pools[1].close_calls == 1
            # Connections 0 and 2 are still cached.
            assert created_pools[0].close_calls == 0
            assert created_pools[2].close_calls == 0
        finally:
            await _cleanup_workspace(workspace_id)

    run_db(scenario())


def test_close_releases_all_cached_pools() -> None:
    from backend.query.pool import CustomerConnectionConfig, CustomerPool

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_ids = [uuid.uuid4(), uuid.uuid4()]
        await _seed_workspace(workspace_id)
        try:
            created_pools: list[ClosableFakePool] = []

            async def connection_lookup(
                requested_workspace_id: uuid.UUID,
                requested_connection_id: uuid.UUID,
            ) -> CustomerConnectionConfig:
                assert requested_workspace_id == workspace_id
                assert requested_connection_id in connection_ids
                return CustomerConnectionConfig(
                    workspace_id=workspace_id,
                    connection_id=requested_connection_id,
                    host="warehouse.internal",
                    port=5432,
                    database_name="analytics",
                    username="readonly",
                    password="super-secret",
                )

            async def pool_factory(**kwargs) -> ClosableFakePool:
                del kwargs
                pool = ClosableFakePool(FakeConnection(rows=[{"value": 1}]))
                created_pools.append(pool)
                return pool

            customer_pool = CustomerPool(
                connection_lookup=cast(Any, connection_lookup),
                pool_factory=pool_factory,
            )

            await customer_pool.execute(
                workspace_id, connection_ids[0], "SELECT 1", purpose="list_tables"
            )
            await customer_pool.execute(
                workspace_id, connection_ids[1], "SELECT 1", purpose="list_tables"
            )

            await customer_pool.close()

            assert all(pool.close_calls == 1 for pool in created_pools)
            assert customer_pool.health_snapshot() == []
        finally:
            await _cleanup_workspace(workspace_id)

    run_db(scenario())


def test_execute_releases_acquired_connection_on_failure() -> None:
    import asyncpg

    from backend.query.pool import CustomerConnectionConfig, CustomerPool
    from backend.shared.errors import CustomerDBQueryError

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        try:
            connection = FakeConnection(rows=[])
            connection.error = asyncpg.PostgresSyntaxError("syntax error")
            fake_pool = TrackingPool(connection)

            async def connection_lookup(
                requested_workspace_id: uuid.UUID,
                requested_connection_id: uuid.UUID,
            ) -> CustomerConnectionConfig:
                assert requested_workspace_id == workspace_id
                assert requested_connection_id == connection_id
                return CustomerConnectionConfig(
                    workspace_id=workspace_id,
                    connection_id=connection_id,
                    host="warehouse.internal",
                    port=5432,
                    database_name="analytics",
                    username="readonly",
                    password="super-secret",
                )

            async def pool_factory(**kwargs) -> TrackingPool:
                del kwargs
                return fake_pool

            customer_pool = CustomerPool(
                connection_lookup=cast(Any, connection_lookup),
                pool_factory=pool_factory,
            )

            with pytest.raises(CustomerDBQueryError):
                await customer_pool.execute(
                    workspace_id, connection_id, "SELECT 1", purpose="list_tables"
                )

            # The acquire context's __aexit__ must have been called, releasing
            # the connection back to the pool even though the query failed.
            assert fake_pool.acquire_context.exit_calls == 1
        finally:
            await _cleanup_workspace(workspace_id)

    run_db(scenario())


def test_execute_maps_mid_query_connection_loss_to_connection_error() -> None:
    import asyncpg

    from backend.query.pool import CustomerConnectionConfig, CustomerPool
    from backend.shared.errors import CustomerConnectionError

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        try:
            connection = FakeConnection(rows=[])
            connection.error = asyncpg.PostgresConnectionError("socket closed")
            fake_pool = TrackingPool(connection)

            async def connection_lookup(
                requested_workspace_id: uuid.UUID,
                requested_connection_id: uuid.UUID,
            ) -> CustomerConnectionConfig:
                assert requested_workspace_id == workspace_id
                assert requested_connection_id == connection_id
                return CustomerConnectionConfig(
                    workspace_id=workspace_id,
                    connection_id=connection_id,
                    host="warehouse.internal",
                    port=5432,
                    database_name="analytics",
                    username="readonly",
                    password="never-log-this",
                )

            async def pool_factory(**kwargs) -> TrackingPool:
                del kwargs
                return fake_pool

            customer_pool = CustomerPool(
                connection_lookup=cast(Any, connection_lookup),
                pool_factory=pool_factory,
            )

            with pytest.raises(CustomerConnectionError) as raised:
                await customer_pool.execute(
                    workspace_id,
                    connection_id,
                    "SELECT 1",
                    purpose="refresh_pin",
                )

            assert str(raised.value) == (
                "Customer database connection is unavailable for this query."
            )
            assert isinstance(raised.value.__cause__, asyncpg.PostgresConnectionError)
            assert fake_pool.acquire_context.exit_calls == 1
            executions = await _fetch_query_executions(workspace_id)
            assert len(executions) == 1
            assert executions[0]["error_code"] == "CustomerConnectionError"
            assert executions[0]["row_count"] is None
        finally:
            await _cleanup_workspace(workspace_id)

    run_db(scenario())


def test_execute_releases_acquired_connection_on_cancellation() -> None:
    from backend.query.pool import CustomerConnectionConfig, CustomerPool

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        try:
            connection = BlockingConnection()
            fake_pool = TrackingPool(connection)

            async def connection_lookup(
                requested_workspace_id: uuid.UUID,
                requested_connection_id: uuid.UUID,
            ) -> CustomerConnectionConfig:
                assert requested_workspace_id == workspace_id
                assert requested_connection_id == connection_id
                return CustomerConnectionConfig(
                    workspace_id=workspace_id,
                    connection_id=connection_id,
                    host="warehouse.internal",
                    port=5432,
                    database_name="analytics",
                    username="readonly",
                    password="super-secret",
                )

            async def pool_factory(**kwargs) -> TrackingPool:
                del kwargs
                return fake_pool

            customer_pool = CustomerPool(
                connection_lookup=cast(Any, connection_lookup),
                pool_factory=pool_factory,
            )

            task = asyncio.create_task(
                customer_pool.execute(
                    workspace_id, connection_id, "SELECT 1", purpose="list_tables"
                )
            )
            await connection.started.wait()
            task.cancel()
            connection.released.set()

            with pytest.raises(asyncio.CancelledError):
                await task

            # Even on cancellation (SSE abort), the connection must be released.
            assert fake_pool.acquire_context.exit_calls == 1
        finally:
            await _cleanup_workspace(workspace_id)

    run_db(scenario())


def test_execute_fetches_inside_readonly_transaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.query.pool import CustomerPool

    events: list[object] = []

    class Transaction:
        async def __aenter__(self) -> None:
            events.append("enter")

        async def __aexit__(self, exc_type, exc, tb) -> None:
            events.append("exit")

    class Connection:
        def transaction(self, *, readonly: bool) -> Transaction:
            events.append(("readonly", readonly))
            return Transaction()

        async def fetch(self, query: str) -> list[dict[str, object]]:
            events.append("fetch")
            return [{"value": 1}]

    class Acquire:
        async def __aenter__(self) -> Connection:
            return Connection()

        async def __aexit__(self, exc_type, exc, tb) -> None:
            events.append("release")

    class Pool:
        def acquire(self) -> Acquire:
            return Acquire()

    from unittest.mock import AsyncMock

    from backend.query.pool import CustomerConnectionConfig

    workspace, connection = uuid.uuid4(), uuid.uuid4()
    config = CustomerConnectionConfig(
        workspace, connection, "db", 5432, "gold", "reader", "test"
    )
    customer_pool = CustomerPool(
        connection_lookup=AsyncMock(return_value=config),
        pool_factory=AsyncMock(return_value=Pool()),
    )
    monkeypatch.setattr("backend.query.pool._record_query_execution", AsyncMock())
    result = asyncio.run(
        customer_pool.execute(workspace, connection, "SELECT 1", purpose="test")
    )
    assert result.rows == [{"value": 1}]
    assert events == [("readonly", True), "enter", "fetch", "exit", "release"]


@pytest.mark.asyncio
async def test_pool_is_scoped_serializes_creation_and_rechecks_credentials() -> None:
    from dataclasses import replace
    from unittest.mock import AsyncMock

    from backend.query.pool import CustomerConnectionConfig, CustomerPool
    from backend.shared.errors import CustomerDBQueryError

    workspace, connection = uuid.uuid4(), uuid.uuid4()
    config = CustomerConnectionConfig(
        workspace,
        connection,
        "localhost",
        5432,
        "test",
        "reader",
        "redacted",
        engine="file",
    )
    assert "redacted" not in repr(config)
    lookup = AsyncMock(return_value=config)
    opened = []

    async def create(**kwargs: Any) -> ClosableFakePool:
        assert kwargs["min_size"] == 0 and kwargs["max_size"] == 3
        assert callable(kwargs["setup"])
        await asyncio.sleep(0)
        item = ClosableFakePool(FakeConnection([]))
        opened.append(item)
        return item

    pool = CustomerPool(connection_lookup=lookup, pool_factory=create)
    try:
        first, second = await asyncio.gather(
            pool._get_pool(workspace, connection), pool._get_pool(workspace, connection)
        )
        assert first is second and len(opened) == 1
        with pytest.raises(CustomerDBQueryError, match="workspace"):
            await pool._get_pool(uuid.uuid4(), connection)
        lookup.return_value = replace(config, password="rotated")
        assert await pool._get_pool(workspace, connection) is not first
        assert opened[0].close_calls == 1
        lookup.side_effect = CustomerDBQueryError("Connection removed")
        with pytest.raises(CustomerDBQueryError, match="removed"):
            await pool._get_pool(workspace, connection)
    finally:
        await pool.close()
    assert opened[1].close_calls == 1


@pytest.mark.parametrize("limit", ["ALL", "2000000", "(50000 + 5)", "NULL"])
def test_unbounded_or_large_postgres_limits_have_a_server_side_cap(limit: str) -> None:
    from backend.query.adapters.postgresql_pool import _apply_row_cap
    from backend.query.safety import validate_select_only

    sql = f"SELECT 1 LIMIT {limit}"
    assert _apply_row_cap(sql, validate_select_only(sql)).endswith("LIMIT 10001")
    small = "SELECT 1 LIMIT 5"
    assert _apply_row_cap(small, validate_select_only(small)) == small


@pytest.mark.asyncio
async def test_fetch_with_ties_is_bounded_before_materialization() -> None:
    from backend.query.adapters.postgresql_pool import _apply_row_cap
    from backend.query.adapters.reader import ROW_LIMIT_SENTINEL
    from backend.query.safety import validate_select_only

    sql = (
        "SELECT n, 'café' AS label FROM generate_series(1, 20000) AS rows(n) "
        "ORDER BY label FETCH FIRST 5 ROWS WITH TIES"
    )
    async with get_engine().connect() as db:
        for end in ("", "; -- finished", " -- finished", " -- finished\n;"):
            query = sql + end
            capped = _apply_row_cap(query, validate_select_only(query))
            result = await db.exec_driver_sql(f"SELECT count(*) FROM ({capped}) q")
            assert result.scalar_one() == ROW_LIMIT_SENTINEL

    only = "SELECT 1 FETCH FIRST 5 ROWS ONLY"
    assert _apply_row_cap(only, validate_select_only(only)) == only


@pytest.mark.asyncio
async def test_concurrent_cold_starts_do_not_close_a_pending_borrower(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unittest.mock import AsyncMock

    from backend.query.pool import CustomerConnectionConfig, CustomerPool

    workspace = uuid.uuid4()
    a, b, c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    blocked = BlockingConnection()
    created_b = asyncio.Event()

    class Pool(ClosableFakePool):
        def acquire(self) -> _AcquireContext:
            assert not self.close_calls, "pool was evicted before checkout"
            return super().acquire()

        async def close(self) -> None:
            await super().close()
            if self.connection is blocked:
                await blocked.released.wait()

    pools: list[Pool] = []

    async def lookup(
        workspace_id: uuid.UUID, connection_id: uuid.UUID
    ) -> CustomerConnectionConfig:
        return CustomerConnectionConfig(
            workspace_id, connection_id, str(connection_id), 5432, "db", "reader", "pw"
        )

    async def create(**kwargs: Any) -> Pool:
        host = kwargs["host"]
        item = Pool(blocked if host == str(a) else FakeConnection([{"host": host}]))
        pools.append(item)
        if host == str(b):
            created_b.set()
        return item

    monkeypatch.setattr("backend.query.pool._record_query_execution", AsyncMock())
    pool = CustomerPool(
        connection_lookup=lookup, pool_factory=create, max_cached_pools=1
    )

    async def query(conn: uuid.UUID):
        return await pool.execute(workspace, conn, "SELECT 1", purpose="test")

    async with asyncio.timeout(5):
        first = asyncio.create_task(query(a))
        await blocked.started.wait()
        second = asyncio.create_task(query(b))
        try:
            await created_b.wait()
            third = await query(c)
            assert third.rows == [{"host": str(c)}]
        finally:
            blocked.released.set()
            await first
        try:
            assert (await second).rows == [{"host": str(b)}]
        finally:
            await pool.close()
    assert [p.close_calls for p in pools] == [1, 1, 1]


@pytest.mark.asyncio
async def test_rotation_waits_for_pending_and_cancelled_borrowers() -> None:
    from dataclasses import replace
    from unittest.mock import AsyncMock

    from backend.query.pool import CustomerConnectionConfig, CustomerPool

    ws, conn = uuid.uuid4(), uuid.uuid4()
    config = CustomerConnectionConfig(ws, conn, "db", 5432, "gold", "reader", "old")
    lookup = AsyncMock(return_value=config)
    old = ClosableFakePool(FakeConnection([]))
    new = ClosableFakePool(FakeConnection([]))
    pool = CustomerPool(
        connection_lookup=lookup, pool_factory=AsyncMock(side_effect=[old, new])
    )
    pending = asyncio.Event()

    async def wait_for_checkout() -> None:
        async with pool._borrow_pool(ws, conn) as reader:
            assert reader.driver is old
            pending.set()
            await asyncio.Event().wait()

    async with asyncio.timeout(5):
        async with pool._borrow_pool(ws, conn) as first:
            assert first.driver is old
            waiting = asyncio.create_task(wait_for_checkout())
            await pending.wait()
            lookup.return_value = replace(config, password="new")
            async with pool._borrow_pool(ws, conn) as rotated:
                assert rotated.driver is new
                assert old.close_calls == 0
        assert old.close_calls == 0
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting
        assert old.close_calls == 1 and new.close_calls == 0
        await pool.close()
        assert old.close_calls == new.close_calls == 1


@pytest.mark.asyncio
async def test_unknown_connection_type_never_opens_a_driver(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unittest.mock import AsyncMock

    from backend.query.pool import CustomerConnectionConfig, CustomerPool
    from backend.shared.errors import CustomerDBQueryError

    workspace, connection = uuid.uuid4(), uuid.uuid4()
    config = CustomerConnectionConfig(
        workspace, connection, "db", 5432, "gold", "reader", "secret", engine="unknown"
    )
    record, connect = AsyncMock(), AsyncMock()
    monkeypatch.setattr("backend.query.pool._record_query_execution", record)
    pool = CustomerPool(
        connection_lookup=AsyncMock(return_value=config), pool_factory=connect
    )
    with pytest.raises(CustomerDBQueryError, match="Unsupported connection type"):
        await pool.execute(workspace, connection, "SELECT 1", purpose="test")
    connect.assert_not_called()
    assert pool.health_snapshot() == []
    assert record.await_args is not None
    assert record.await_args.kwargs["error_code"] == "CustomerDBQueryError"


@pytest.mark.asyncio
async def test_warm_readonly_lease_replans_after_a_column_changes() -> None:
    """A cached SELECT * must see both the rename and the restoration."""
    from sqlalchemy.engine import make_url

    from backend.query.adapters.postgresql_pool import open_pool
    from backend.query.adapters.reader import CustomerConnectionConfig
    from backend.shared.config import get_settings

    url = make_url(get_settings().database_url)
    target = CustomerConnectionConfig(
        uuid.uuid4(),
        uuid.uuid4(),
        url.host or "",
        url.port or 5432,
        url.database or "",
        url.username or "",
        url.password or "",
    )
    name = f"drift_{uuid.uuid4().hex}"
    query = f'SELECT * FROM "{name}" LIMIT 10'
    reader = await open_pool(target, factory=None, min_size=1, max_size=1)
    try:
        async with get_engine().begin() as conn:
            await conn.execute(text(f'CREATE TABLE "{name}" (clicks integer)'))
            await conn.execute(text(f'INSERT INTO "{name}" VALUES (10)'))
        assert await reader.fetch(query, database=None) == [{"clicks": 10}]
        for before, after in (("clicks", "held"), ("held", "clicks")):
            async with get_engine().begin() as conn:
                await conn.execute(
                    text(f'ALTER TABLE "{name}" RENAME "{before}" TO "{after}"')
                )
            assert await reader.fetch(query, database=None) == [{after: 10}]
    finally:
        await cast(Any, reader.driver).close()
        async with get_engine().begin() as conn:
            await conn.execute(text(f'DROP TABLE IF EXISTS "{name}"'))


@pytest.mark.asyncio
async def test_only_a_stale_plan_can_repeat_once() -> None:
    import asyncpg

    from backend.query.adapters.postgresql_pool import open_pool
    from backend.query.adapters.reader import CustomerConnectionConfig

    connection = FakeConnection([])

    async def factory(**kwargs: Any) -> FakePool:
        return FakePool(connection)

    target = CustomerConnectionConfig(
        uuid.uuid4(),
        uuid.uuid4(),
        "localhost",
        5432,
        "db",
        "reader",
        "",
    )
    reader = await open_pool(target, factory=factory, min_size=0, max_size=1)
    for error, attempts in (
        (asyncpg.InvalidCachedStatementError, 2),
        (asyncpg.UndefinedColumnError, 1),
    ):
        connection.queries.clear()
        connection.error = error()
        with pytest.raises(error):
            await reader.fetch("SELECT clicks FROM daily", database=None)
        assert connection.queries == ["SELECT clicks FROM daily"] * attempts
