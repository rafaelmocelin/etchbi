from __future__ import annotations

import asyncio
import os
import ssl
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import aiomysql  # type: ignore[import-untyped]
import pytest
import pytest_asyncio
from pymysql.constants import CLIENT  # type: ignore[import-untyped]

from backend.query import starrocks
from backend.query.connection_health import ConnectionHealthStatus
from backend.query.connection_validator import ConnectionTarget, ValidationStatus
from backend.query.schema_browser import Column
from backend.shared.errors import (
    CustomerConnectionError,
    CustomerDBQueryError,
    ReadOnlyRoleRequired,
    RowLimitExceeded,
    StatementTimeout,
)

_DATABASE = "sr_driver_test"
_PASSWORD = "synthetic-sr-test"


def _target(user: str, *, password: str = _PASSWORD) -> ConnectionTarget:
    return ConnectionTarget(
        "127.0.0.1", 59030, _DATABASE, f"sr_driver_test_{user}", password
    )


@pytest.mark.asyncio
async def test_handshake_disables_client_flags_and_refuses_tls_downgrade(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flags = []

    async def capture_flags(connection: aiomysql.Connection) -> None:
        flags.append(connection.client_flag)

    monkeypatch.setattr(aiomysql.Connection, "_request_authentication", capture_flags)
    context = ssl.create_default_context()
    connection = starrocks._ReaderConnection(ssl=context, local_infile=False)
    assert context.check_hostname
    assert context.verify_mode is ssl.CERT_REQUIRED

    connection.server_capabilities = 0
    with pytest.raises(ssl.SSLError):
        await connection._request_authentication()
    assert flags == []

    connection.server_capabilities = CLIENT.SSL
    await connection._request_authentication()
    assert flags[0] & CLIENT.SSL
    assert not flags[0] & (CLIENT.MULTI_STATEMENTS | CLIENT.LOCAL_FILES)


@pytest.mark.parametrize(
    "grant",
    [
        "GRANT ALL ON DATABASE sr_driver_test TO USER 'reader'@'%'",
        "GRANT SELECT ON TABLE sr_driver_test.numbers TO USER 'reader'@'%' "
        "WITH GRANT OPTION",
        "GRANT SELECT, INSERT ON TABLE sr_driver_test.numbers TO USER 'reader'@'%'",
        "GRANT CREATE_TABLE ON DATABASE sr_driver_test TO USER 'reader'@'%'",
        "GRANT USAGE ON GLOBAL FUNCTION customer_function TO USER 'reader'@'%'",
        "GRANT 'public', 'other_role' TO 'reader'@'%'",
        "GRANT 'reader_role' TO 'reader'@'%'",
        "Unrecognized privilege output",
    ],
)
@pytest.mark.asyncio
async def test_read_privilege_does_not_mask_another_grant(
    grant: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def read_grants(*args: Any) -> list[dict[str, object]]:
        return [
            {
                "Grants": "GRANT SELECT ON ALL TABLES IN DATABASE sr_driver_test "
                "TO USER 'reader'@'%'"
            },
            {"Grants": grant},
        ]

    monkeypatch.setattr(starrocks, "_read_rows", read_grants)
    connection = starrocks._ReaderConnection()
    assert (
        await starrocks._validate_grants(connection) is ValidationStatus.READ_WRITE_ROLE
    )


@dataclass(eq=False)
class _Socket:
    closed: bool = False

    def close(self) -> None:
        self.closed = True

    async def ping(self, *, reconnect: bool) -> None:
        assert not reconnect

    async def select_db(self, database_name: str) -> None:
        assert database_name == _DATABASE


@pytest.mark.asyncio
async def test_pool_deadline_releases_lease_and_discards_interrupted_socket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sockets: list[_Socket] = []
    interrupt_query = True

    async def connect(target: ConnectionTarget) -> _Socket:
        sockets.append(_Socket())
        return sockets[-1]

    async def read_rows(connection: _Socket, sql: str) -> list[dict[str, object]]:
        if sql == "SHOW GRANTS":
            return [
                {
                    "Grants": "GRANT SELECT ON TABLE sr_driver_test.numbers "
                    "TO USER 'read'@'%'"
                }
            ]
        if interrupt_query:
            await asyncio.Event().wait()
        return [{"value": 1}]

    monkeypatch.setattr(starrocks, "_TIMEOUT", 0.01)
    monkeypatch.setattr(starrocks, "_connect", connect)
    monkeypatch.setattr(starrocks, "_read_rows", read_rows)
    pool = starrocks.StarRocksPool(_target("read"), max_size=1)
    with pytest.raises(StatementTimeout):
        await pool.fetch("SELECT 1 AS value")
    assert sockets[0].closed
    assert pool.get_size() == 0

    interrupt_query = False
    assert await pool.fetch("SELECT 1 AS value") == [{"value": 1}]
    assert pool.get_idle_size() == 1
    await pool.close()
    assert sockets[1].closed
    with pytest.raises(CustomerConnectionError):
        await pool.fetch("SELECT 1 AS value")


@pytest_asyncio.fixture
async def local_starrocks() -> AsyncIterator[None]:
    if os.environ.get("ETCHBI_STARROCKS_DRIVER_TEST") != "1":
        pytest.skip("Requires the disposable StarRocks fixture at 127.0.0.1:59030")
    cleanup: list[str] = []
    async with (
        aiomysql.connect(
            host="127.0.0.1",
            port=59030,
            user="root",
            connect_timeout=5,
            autocommit=True,
        ) as admin,
        admin.cursor() as cursor,
    ):
        try:
            await cursor.execute(f"CREATE DATABASE IF NOT EXISTS {_DATABASE}")
            for user in ("live_read", "live_write", "live_ungranted", "live_role"):
                identity = f"'sr_driver_test_{user}'@'%'"
                await cursor.execute(
                    f"CREATE USER {identity} IDENTIFIED BY '{_PASSWORD}'",
                )
                cleanup.append(f"DROP USER {identity}")
            await cursor.execute("CREATE ROLE sr_driver_test_live_reader")
            cleanup.append("DROP ROLE sr_driver_test_live_reader")
            await cursor.execute("""
                CREATE TABLE sr_driver_test.live_numbers (
                    id BIGINT NOT NULL, amount DECIMAL(10, 2),
                    label VARCHAR(30) DEFAULT 'untitled'
                ) DUPLICATE KEY(id) DISTRIBUTED BY HASH(id) BUCKETS 1
                PROPERTIES ('replication_num' = '1')
            """)
            cleanup.append("DROP TABLE sr_driver_test.live_numbers")
            await cursor.execute("""
                CREATE VIEW sr_driver_test.live_view AS
                SELECT id, amount, IF(id = 1, label, NULL) AS site,
                    IF(id = 1, DATE '2026-11-02', DATE '2026-11-03') AS `day`
                FROM sr_driver_test.live_numbers
            """)
            cleanup.append("DROP VIEW sr_driver_test.live_view")
            await cursor.execute("""
                INSERT INTO sr_driver_test.live_numbers VALUES (1, 12.25, 'first'),
                                                               (2, 3.50, 'second')
            """)
            for grant in (
                "SELECT ON TABLE sr_driver_test.live_numbers "
                "TO USER 'sr_driver_test_live_read'@'%'",
                "SELECT ON VIEW sr_driver_test.live_view "
                "TO USER 'sr_driver_test_live_read'@'%'",
                "INSERT, SELECT ON TABLE sr_driver_test.live_numbers "
                "TO USER 'sr_driver_test_live_write'@'%'",
                "SELECT ON TABLE sr_driver_test.live_numbers "
                "TO ROLE sr_driver_test_live_reader",
                "sr_driver_test_live_reader TO USER 'sr_driver_test_live_role'@'%'",
            ):
                await cursor.execute(f"GRANT {grant}")
            yield
        finally:
            for statement in reversed(cleanup):
                await cursor.execute(statement)


@pytest.mark.asyncio
async def test_local_starrocks_reader_contract(local_starrocks: None) -> None:
    target = _target("live_read")
    verdict = await starrocks.probe(target)
    assert verdict.ok and verdict.is_read_only and verdict.server_version
    assert verdict.table_count == 2
    assert verdict.readable_schemas == (_DATABASE,)

    for account in ("live_write", "live_role"):
        verdict = await starrocks.probe(_target(account))
        assert verdict.health is ConnectionHealthStatus.READ_WRITE
        denied_pool = starrocks.StarRocksPool(_target(account))
        with pytest.raises(ReadOnlyRoleRequired):
            await denied_pool.fetch("SELECT 1")
        await denied_pool.close()
    from dataclasses import replace

    missing = await starrocks.probe(replace(target, database_name="sr_driver_missing"))
    assert not missing.ok and "database name" in (missing.error_detail or "")

    plaintext = await starrocks.probe(replace(_target("live_read"), tls=True))
    assert not plaintext.ok
    assert "TLS negotiation failed" in (plaintext.error_detail or "")

    denied = await starrocks.probe(_target("live_ungranted"))
    assert not denied.ok and denied.error_code == "missing_select_privilege"
    assert denied.health is ConnectionHealthStatus.MISSING_SELECT
    assert (await starrocks.probe(_target("live_read", password="wrong"))).health is (
        ConnectionHealthStatus.AUTH_FAILED
    )

    relations = await starrocks.list_relations(target)
    assert [(rel.schema_name, rel.relation_name, rel.kind) for rel in relations] == [
        (_DATABASE, "live_numbers", "table"),
        (_DATABASE, "live_view", "view"),
    ]
    columns = await starrocks.list_columns(target, _DATABASE, "live_numbers")
    assert columns[:2] == [
        Column("id", "bigint", False, None),
        Column("amount", "decimal", True, None),
    ]
    assert columns[2].name == "label"
    assert "untitled" in (columns[2].column_default or "")
    assert await starrocks.list_columns(target, _DATABASE, "does not exist'") == []

    from unittest.mock import AsyncMock, patch

    from backend.query.pool import CustomerConnectionConfig, CustomerPool

    workspace, connection_id = uuid.uuid4(), uuid.uuid4()
    lookup = AsyncMock(
        return_value=CustomerConnectionConfig(
            workspace,
            connection_id,
            target.host,
            target.port,
            target.database_name,
            target.username,
            target.password,
            engine="starrocks",
            tls=False,
        )
    )
    customer = CustomerPool(connection_lookup=lookup)
    with patch(
        "backend.query.pool._record_query_execution", new_callable=AsyncMock
    ) as log:
        try:
            result = await customer.execute(
                workspace,
                connection_id,
                "SELECT SUM(amount) AS total FROM `sr_driver_test`.`live_numbers`",
                purpose="refresh_pin",
            )
            assert result.rows == [{"total": Decimal("15.75")}]
            assert log.await_args is not None
            assert log.await_args.kwargs["row_count"] == 1
            assert customer.health_snapshot()[0].open_connections == 1
        finally:
            await customer.close()

    pool = starrocks.StarRocksPool(target, max_size=1)
    try:
        assert (pool.get_min_size(), pool.get_max_size()) == (0, 1)
        totals, ids = await asyncio.gather(
            pool.fetch("SELECT SUM(amount) AS total FROM live_numbers"),
            pool.fetch("SELECT id FROM live_view ORDER BY id DESC -- keep the order"),
        )
        assert totals == [{"total": Decimal("15.75")}]
        assert ids == [{"id": 2}, {"id": 1}]
        assert pool.get_size() == pool.get_idle_size() == 1
        assert (
            len(
                await pool.fetch(
                    "SELECT * FROM TABLE(generate_series(1, 12000)) LIMIT 10000"
                )
            )
            == 10000
        )
        for limit in ("", " LIMIT 12000", " LIMIT 3, 12000"):
            with pytest.raises(RowLimitExceeded):
                await pool.fetch(
                    "SELECT * FROM TABLE(generate_series(1, 12000))" + limit
                )
        assert pool.get_size() == 0
        with pytest.raises(CustomerDBQueryError):
            await pool.fetch("SELECT unknown_column FROM live_numbers")
        assert await pool.fetch("SELECT COUNT(*) AS count FROM live_numbers") == [
            {"count": 2}
        ]
    finally:
        await pool.close()
    assert pool.get_size() == pool.get_idle_size() == 0


@pytest.mark.asyncio
async def test_local_starrocks_control_sql(local_starrocks: None) -> None:
    from datetime import date

    from backend.pin_refresh.time_anchor import anchor_sql
    from backend.query.dialect import Dialect
    from backend.query.filter_values import build_filter_values_sql
    from backend.query.population_filters import apply_population_filters
    from backend.query.predicate_injector import Predicate

    pool = starrocks.StarRocksPool(_target("live_read"), max_size=1)
    dialect = Dialect.STARROCKS
    try:
        values = build_filter_values_sql(
            schema_name=_DATABASE,
            table_name="live_view",
            column="site",
            predicates=[Predicate("day", ">=", value="2026-11-02")],
            dialect=dialect,
        )
        assert await pool.fetch(values) == [{"site": "first"}]
        for sql in (
            "SELECT SUM(amount) AS total FROM sr_driver_test.live_numbers",
            "WITH x AS (SELECT * FROM live_numbers) SELECT SUM(amount) AS total FROM x",
            "SELECT SUM(a.amount) AS total FROM live_numbers a "
            "LEFT JOIN live_numbers b ON a.id = b.id",
        ):
            filtered = apply_population_filters(
                sql,
                [Predicate("label", "in", values=("first", "O'Brien\\West"))],
                table_name="live_numbers",
                schema_name=_DATABASE,
                dialect=dialect,
            )
            assert filtered.applied == ("label",)
            assert await pool.fetch(filtered.sql) == [{"total": Decimal("12.25")}]
        anchored = anchor_sql(
            "SELECT SUM(amount) AS total FROM live_view "
            "WHERE `day` >= DATE_SUB(CURRENT_DATE(), INTERVAL 1 DAY) "
            "AND `day` < NOW()",
            date(2026, 11, 2),
            dialect=dialect,
        )
        assert anchored.anchored
        assert await pool.fetch(anchored.sql) == [{"total": Decimal("12.25")}]
    finally:
        await pool.close()
