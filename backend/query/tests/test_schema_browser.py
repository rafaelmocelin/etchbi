"""Integration tests for schema_browser.list_relations.

Runs against the seeded sample Postgres (infra/sample-db/init.sql).
Connection credentials are injected directly — no EtchBI metadata DB needed.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from backend.query.connection_validator import ConnectionTarget
from backend.query.schema_browser import Column, Relation, list_columns, list_relations
from backend.shared.errors import CustomerDBQueryError

SAMPLE_PG_HOST = "localhost"
SAMPLE_PG_PORT = 5433
SAMPLE_PG_DB = "sample"
SAMPLE_PG_USER = "etchbi_sample"
SAMPLE_PG_PASSWORD = "sample"


@dataclass(frozen=True, slots=True)
class _FakeSecret:
    host: str = SAMPLE_PG_HOST
    port: int = SAMPLE_PG_PORT
    database_name: str = SAMPLE_PG_DB
    username: str = SAMPLE_PG_USER
    password: str = SAMPLE_PG_PASSWORD
    engine: str = "postgresql"
    tls: bool = False


async def _sample_lookup(
    workspace_id: uuid.UUID, connection_id: uuid.UUID
) -> _FakeSecret:
    return _FakeSecret()


async def _null_lookup(workspace_id: uuid.UUID, connection_id: uuid.UUID) -> None:
    return None


_WS = uuid.uuid4()
_CONN = uuid.uuid4()


@pytest.mark.asyncio
async def test_raises_for_unknown_connection() -> None:
    with pytest.raises(CustomerDBQueryError):
        await list_relations(_WS, _CONN, connection_lookup=_null_lookup)


@pytest.mark.asyncio
async def test_starrocks_schema_browsing_uses_the_adapter(monkeypatch) -> None:
    target = ConnectionTarget(
        "sr.example",
        9030,
        "analytics",
        "reader",
        "secret",
        engine="starrocks",
        tls=True,
    )
    relations = [Relation("analytics", "orders", "table", 100)]
    columns = [Column("order_id", "bigint", False, None)]
    adapter = SimpleNamespace(
        list_relations=AsyncMock(return_value=relations),
        list_columns=AsyncMock(return_value=columns),
    )
    monkeypatch.setattr(
        "backend.query.starrocks.list_relations", adapter.list_relations
    )
    monkeypatch.setattr("backend.query.starrocks.list_columns", adapter.list_columns)
    lookup = AsyncMock(return_value=target)
    postgres = AsyncMock()

    assert (
        await list_relations(_WS, _CONN, connection_lookup=lookup, connector=postgres)
        == relations
    )
    assert (
        await list_columns(
            _WS,
            _CONN,
            "analytics",
            "orders",
            connection_lookup=lookup,
            connector=postgres,
        )
        == columns
    )
    lookup.assert_awaited_with(_WS, _CONN)
    adapter.list_relations.assert_awaited_once_with(target)
    adapter.list_columns.assert_awaited_once_with(target, "analytics", "orders")
    postgres.assert_not_called()


@pytest.mark.asyncio
async def test_postgresql_schema_browsing_keeps_parameterized_column_lookup() -> None:
    connection = AsyncMock()
    connection.fetch.return_value = [
        {
            "column_name": "order_id",
            "data_type": "bigint",
            "is_nullable": False,
            "column_default": None,
        }
    ]
    connect = AsyncMock(return_value=connection)

    columns = await list_columns(
        _WS,
        _CONN,
        "public",
        "orders",
        connection_lookup=_sample_lookup,
        connector=connect,
    )

    assert columns == [Column("order_id", "bigint", False, None)]
    assert connection.fetch.await_args.args[1:] == ("public", "orders")
    connect.assert_awaited_once_with(
        host=SAMPLE_PG_HOST,
        port=SAMPLE_PG_PORT,
        database=SAMPLE_PG_DB,
        user=SAMPLE_PG_USER,
        password=SAMPLE_PG_PASSWORD,
        ssl=None,  # The certificate-free sample keeps the driver default.
        timeout=5.0,
        command_timeout=30.0,
    )
    connection.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_list_relations_includes_orders_table() -> None:
    relations = await list_relations(_WS, _CONN, connection_lookup=_sample_lookup)
    names = {(r.schema_name, r.relation_name) for r in relations}
    assert ("public", "orders") in names


@pytest.mark.asyncio
async def test_system_schemas_are_excluded() -> None:
    relations = await list_relations(_WS, _CONN, connection_lookup=_sample_lookup)
    for r in relations:
        assert r.schema_name not in {"pg_catalog", "information_schema", "pg_toast"}
        assert not r.schema_name.startswith("pg_")


@pytest.mark.asyncio
async def test_kind_is_table_or_view() -> None:
    relations = await list_relations(_WS, _CONN, connection_lookup=_sample_lookup)
    for r in relations:
        assert r.kind in {"table", "view"}


@pytest.mark.asyncio
async def test_row_estimate_is_numeric() -> None:
    relations = await list_relations(_WS, _CONN, connection_lookup=_sample_lookup)
    for r in relations:
        assert isinstance(r.row_estimate, int)
        assert r.row_estimate >= 0
