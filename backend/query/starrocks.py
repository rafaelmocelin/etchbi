"""Async reader for the StarRocks MySQL endpoint."""

from __future__ import annotations

import asyncio
import re
import ssl
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from aiomysql import Error, SSDictCursor  # type: ignore[import-untyped]
from aiomysql.connection import Connection  # type: ignore[import-untyped]
from pymysql.constants import CLIENT  # type: ignore[import-untyped]
from sqlglot import exp

from backend.query.adapters.reader import ROW_LIMIT_SENTINEL
from backend.query.connection_health import (
    MAX_READABLE_SCHEMAS,
    HealthVerdict,
    ProbeOutcome,
    build_verdict,
)
from backend.query.connection_validator import ConnectionTarget, ValidationStatus
from backend.query.schema_browser import Column, Relation
from backend.query.starrocks_safety import (
    bounded_select,
    reads_relation,
    validate_select_only,
)
from backend.shared.errors import (
    ConnectionValidationFailed,
    CustomerConnectionError,
    CustomerDBQueryError,
    EtchBIError,
    ReadOnlyRoleRequired,
    RowLimitExceeded,
    StatementTimeout,
)

__all__ = [
    "StarRocksPool",
    "RELATIONS_SQL",
    "catalog_sql",
    "columns_sql",
    "list_columns",
    "list_relations",
    "probe",
    "reads_relation",
    "validate_select_only",
]

_TIMEOUT = 30
_CONNECT_TIMEOUT = 10
_AUTH_ERRORS = frozenset({1044, 1045, 1698})
_NETWORK_ERRORS = frozenset({2002, 2003, 2006, 2013, 2026, 2055})
_STATEMENT_TIMEOUT_ERRORS = frozenset({1969, 3024})
_DRIVER_ERRORS = (Error, OSError, UnicodeError)
_ROLE_DETAIL = (
    "Use a StarRocks reader with only read grants and inspectable read-only roles."
)
_SELECT_DETAIL = "Grant SELECT on a StarRocks table or view in a user database."

_RELATIONS_FROM = """
FROM information_schema.tables
WHERE table_schema NOT IN ('information_schema', 'sys')
  AND table_type IN ('BASE TABLE', 'VIEW', 'MATERIALIZED VIEW')
"""
RELATIONS_SQL = f"""
SELECT table_schema AS schema_name, table_name AS table_name,
       IF(table_type = 'BASE TABLE', 'table', 'view') AS kind,
       COALESCE(table_rows, 0) AS row_estimate
{_RELATIONS_FROM}
ORDER BY table_schema, table_name
LIMIT {ROW_LIMIT_SENTINEL}
"""
_READABLE_SCHEMAS_SQL = f"""
SELECT table_schema AS schema_name, SUM(COUNT(*)) OVER () AS table_count
{_RELATIONS_FROM}
GROUP BY table_schema
ORDER BY table_schema
LIMIT {MAX_READABLE_SCHEMAS}
"""
_COLUMNS_SQL = f"""
SELECT column_name AS name, data_type AS data_type,
       is_nullable AS is_nullable, column_default AS column_default
FROM information_schema.columns
WHERE table_schema = %s AND table_name = %s
  AND table_schema NOT IN ('information_schema', 'sys')
ORDER BY ordinal_position
LIMIT {ROW_LIMIT_SENTINEL}
"""


def _literal(value: str) -> str:
    return exp.Literal.string(value).sql(dialect="starrocks")


def catalog_sql(schema: str, table: str) -> str:
    """One privilege-filtered catalog row for the Dataset preview."""
    return (
        "SELECT IF(table_type = 'BASE TABLE', 'r', 'v') AS relkind, "
        f"table_rows AS row_estimate {_RELATIONS_FROM}"
        f" AND table_schema = {_literal(schema)} AND table_name = {_literal(table)}"
        " LIMIT 1"
    )


def columns_sql(schema: str, table: str) -> str:
    """The same catalog read via the instrumented, SELECT-only customer pool."""
    return _COLUMNS_SQL % (_literal(schema), _literal(table))


# SHOW GRANTS presents direct grants and role assignments, including inactive
# roles. Recognize only documented read grants with a complete grantee suffix.
_IDENTIFIER = r"(?:`(?:[^`]|``)+`|[\w$]+)"
_OBJECT = rf"{_IDENTIFIER}(?:\.{_IDENTIFIER}){{0,2}}"
_ACCOUNT_PART = r"(?:'(?:[^'\\]|\\.|'')*'|`(?:[^`]|``)*`|[\w$.%:-]+)"
_ROLE = r"(?:'[\w$.-]+'|`[\w$.-]+`|[\w$.-]+)"
_GRANTEE = re.compile(
    rf"GRANT (.+) TO (?:(?:USER )?{_ACCOUNT_PART}@{_ACCOUNT_PART}|ROLE ({_ROLE}))",
    re.IGNORECASE,
)
_ROLE_LIST = re.compile(rf"{_ROLE}(?:,\s*{_ROLE})*")
_SELECT_GRANT = re.compile(
    rf"SELECT ON (?:"
    rf"(?:TABLE|VIEW|MATERIALIZED VIEW) {_OBJECT}(?:, ?{_OBJECT})*|"
    rf"ALL (?:TABLES|VIEWS|MATERIALIZED VIEWS) IN "
    rf"(?:DATABASE {_IDENTIFIER}|ALL DATABASES))",
    re.IGNORECASE,
)
_USAGE_GRANT = re.compile(
    rf"USAGE ON (?:CATALOG {_OBJECT}(?:, ?{_OBJECT})*|"
    rf"ALL FUNCTIONS IN (?:DATABASE {_IDENTIFIER}|ALL DATABASES)|"
    rf"FUNCTION {_OBJECT}(?:\([\w, .()<>]*\))?)",
    re.IGNORECASE,
)


class _ReaderConnection(Connection):  # type: ignore[misc]
    async def _request_authentication(self) -> None:
        # aiomysql adds MULTI_STATEMENTS unconditionally. Clear it before it
        # serializes the handshake, and prevent its TLS downgrade path.
        self.client_flag &= ~(CLIENT.MULTI_STATEMENTS | CLIENT.LOCAL_FILES)
        if self._ssl_context and not self.server_capabilities & CLIENT.SSL:
            raise ssl.SSLError("The StarRocks endpoint does not support TLS.")
        await super()._request_authentication()


async def _connect(target: ConnectionTarget) -> _ReaderConnection:
    context = None
    if target.tls_mode == "verify_identity":
        context = ssl.create_default_context(cadata=target.tls_ca_pem or None)
    elif target.tls_mode == "required":
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    connection = _ReaderConnection(
        host=target.host,
        port=target.port,
        user=target.username,
        password=target.password,
        charset="utf8mb4",
        ssl=context,
        local_infile=False,
        echo=False,
        autocommit=None,
        connect_timeout=_CONNECT_TIMEOUT,
    )
    connected = False
    try:
        async with asyncio.timeout(_CONNECT_TIMEOUT):
            await connection._connect()
            # Fix quoting to match StarRocks SQLGlot, even if the server has a
            # custom global SQL mode. The client deadline also covers I/O.
            await connection.query(
                f"SET SESSION query_timeout = {_TIMEOUT}, "
                "sql_dialect = 'starrocks', sql_mode = 'ONLY_FULL_GROUP_BY'"
            )
        connected = True
        return connection
    finally:
        if not connected:
            connection.close()


async def _read_rows(
    connection: _ReaderConnection,
    sql: str,
    parameters: tuple[str, ...] | None = None,
) -> list[dict[str, object]]:
    # An unbuffered cursor keeps the memory/read bound independent of the server.
    # On failure the owner discards the socket without draining the cursor.
    cursor = await connection.cursor(SSDictCursor)
    await cursor.execute(sql, parameters)
    rows: list[dict[str, object]] = await cursor.fetchmany(ROW_LIMIT_SENTINEL)
    if len(rows) == ROW_LIMIT_SENTINEL:
        connection.close()
        raise RowLimitExceeded("Query returned more than 10000 rows.")
    await cursor.close()
    return rows


async def _validate_grants(connection: _ReaderConnection) -> ValidationStatus:
    visited: set[str] = set()
    has_select = False

    async def inspect(role: str | None, depth: int) -> bool:
        nonlocal has_select
        # Role tokens come only from _ROLE_LIST, which excludes quotes and escapes.
        sql = "SHOW GRANTS" if role is None else f"SHOW GRANTS FOR ROLE '{role}'"
        try:
            rows = await _read_rows(connection, sql)
        except RowLimitExceeded:
            return False
        except _DRIVER_ERRORS:
            if role is None:
                raise
            return False
        if role not in (None, "public") and not rows:
            return False
        for row in rows:
            grant = row.get("Grants")
            match = _GRANTEE.fullmatch(grant) if isinstance(grant, str) else None
            if not match:
                return False
            privilege, grantee = match.groups()
            if (grantee and grantee.strip("'`")) != role:
                return False
            if _SELECT_GRANT.fullmatch(privilege):
                has_select = True
            elif _USAGE_GRANT.fullmatch(privilege):
                continue
            elif _ROLE_LIST.fullmatch(privilege):
                for token in privilege.split(","):
                    child = token.strip().strip("'`")
                    if child in visited:
                        continue
                    if depth >= 5 or len(visited) >= 64:
                        return False
                    visited.add(child)
                    if not await inspect(child, depth + 1):
                        return False
            else:
                return False
        return True

    if not await inspect(None, 0):
        return ValidationStatus.READ_WRITE_ROLE
    # StarRocks merges the built-in public role into every user's effective
    # permissions even without an explicit GRANT 'public'. Verify it directly
    # and fail closed if it cannot be inspected.
    if "public" not in visited:
        visited.add("public")
        if not await inspect("public", 1):
            return ValidationStatus.READ_WRITE_ROLE
    return (
        ValidationStatus.OK if has_select else ValidationStatus.MISSING_SELECT_PRIVILEGE
    )


async def _require_reader(connection: _ReaderConnection) -> None:
    status = await _validate_grants(connection)
    if status is ValidationStatus.READ_WRITE_ROLE:
        raise ReadOnlyRoleRequired(_ROLE_DETAIL)
    if status is ValidationStatus.MISSING_SELECT_PRIVILEGE:
        raise ConnectionValidationFailed(_SELECT_DETAIL)


def _error_code(exc: BaseException) -> object:
    return exc.args[0] if exc.args and isinstance(exc.args[0], int) else None


def _query_error(exc: BaseException) -> EtchBIError:
    if isinstance(exc, TimeoutError) or _error_code(exc) in _STATEMENT_TIMEOUT_ERRORS:
        return StatementTimeout("Query exceeded the 30 second statement timeout.")
    if isinstance(exc, OSError) or _error_code(exc) in _NETWORK_ERRORS:
        return CustomerConnectionError("StarRocks connection is unavailable.")
    return CustomerDBQueryError("StarRocks could not run the query.")


async def probe(target: ConnectionTarget) -> HealthVerdict:
    started = time.monotonic()
    connection = None
    try:
        async with asyncio.timeout(_TIMEOUT):
            connection = await _connect(target)
            status = await _validate_grants(connection)
            latency_ms = int((time.monotonic() - started) * 1000)
            if status is not ValidationStatus.OK:
                detail = (
                    _ROLE_DETAIL
                    if status is ValidationStatus.READ_WRITE_ROLE
                    else _SELECT_DETAIL
                )
                return build_verdict(
                    ProbeOutcome(status, latency_ms, error_detail=detail)
                )
            version_rows = await _read_rows(
                connection, "SELECT current_version() AS version"
            )
            version = str(version_rows[0]["version"]) if version_rows else None
            try:
                await connection.select_db(target.database_name)
            except Error as exc:
                if _error_code(exc) in _NETWORK_ERRORS:
                    raise
                return build_verdict(
                    ProbeOutcome(
                        ValidationStatus.NETWORK_ERROR,
                        latency_ms=None,
                        error_detail=(
                            "StarRocks could not open that database. "
                            "Check the database name and read permissions."
                        ),
                    )
                )
            schemas = await _read_rows(connection, _READABLE_SCHEMAS_SQL)
    except _DRIVER_ERRORS as exc:
        status = (
            ValidationStatus.AUTH_FAILED
            if _error_code(exc) in _AUTH_ERRORS
            else ValidationStatus.NETWORK_ERROR
        )
        error_detail = None
        if _error_code(exc) == 5205 or "insecure transport" in str(exc).lower():
            error_detail = (
                "This StarRocks server requires TLS. Choose Verify certificate "
                "or Encrypted (private network)."
            )
        elif any(
            isinstance(error, ssl.SSLError)
            for error in (exc, exc.__cause__, exc.__context__)
        ):
            error_detail = (
                "TLS certificate verification failed. Provide the cluster's CA "
                "certificate, or switch to Encrypted (private network) for a "
                "trusted private network."
            )
        return build_verdict(
            ProbeOutcome(status, latency_ms=None, error_detail=error_detail)
        )
    finally:
        if connection is not None:
            connection.close()

    missing = not schemas
    return build_verdict(
        ProbeOutcome(
            status,
            latency_ms,
            version,
            table_count=int(str(schemas[0]["table_count"])) if schemas else 0,
            readable_schemas=tuple(str(row["schema_name"]) for row in schemas),
            error_detail=_SELECT_DETAIL if missing else None,
        )
    )


async def _read_metadata(
    target: ConnectionTarget,
    sql: str,
    parameters: tuple[str, ...] | None = None,
) -> list[dict[str, object]]:
    connection = None
    try:
        async with asyncio.timeout(_TIMEOUT):
            connection = await _connect(target)
            await _require_reader(connection)
            await connection.select_db(target.database_name)
            return await _read_rows(connection, sql, parameters)
    except _DRIVER_ERRORS as exc:
        if connection is None:
            raise CustomerConnectionError("Unable to connect to StarRocks.") from None
        raise _query_error(exc) from None
    finally:
        if connection is not None:
            connection.close()


async def list_relations(target: ConnectionTarget) -> list[Relation]:
    rows = await _read_metadata(target, RELATIONS_SQL)
    return [
        Relation(
            str(row["schema_name"]),
            str(row["table_name"]),
            str(row["kind"]),
            int(str(row["row_estimate"])),
        )
        for row in rows
    ]


async def list_columns(
    target: ConnectionTarget,
    schema_name: str,
    table_name: str,
) -> list[Column]:
    rows = await _read_metadata(target, _COLUMNS_SQL, (schema_name, table_name))
    return [
        Column(
            str(row["name"]),
            str(row["data_type"]),
            str(row["is_nullable"]) == "YES",
            str(row["column_default"]) if row["column_default"] is not None else None,
        )
        for row in rows
    ]


class StarRocksPool:
    """A lazy pool with one exclusive lease per MySQL connection."""

    def __init__(self, target: ConnectionTarget, *, max_size: int = 10) -> None:
        if max_size < 1:
            raise ValueError("max_size must be positive")
        self._target = target
        self._max_size = max_size
        self._slots = asyncio.Semaphore(max_size)
        self._idle: list[_ReaderConnection] = []
        self._busy: set[_ReaderConnection] = set()
        self._closed = False
        self._leases = 0
        self._drained = asyncio.Event()
        self._drained.set()

    async def fetch(
        self, sql: str, *, database: str | None = None
    ) -> list[dict[str, object]]:
        execution_sql = bounded_select(sql)
        try:
            async with asyncio.timeout(_TIMEOUT), self._lease() as connection:
                await _require_reader(connection)
                # The same socket can serve Datasets from different databases.
                # Restore the login default for connection-level reads as well.
                await connection.select_db(database or self._target.database_name)
                return await _read_rows(connection, execution_sql)
        except _DRIVER_ERRORS as exc:
            raise _query_error(exc) from None

    @asynccontextmanager
    async def _lease(self) -> AsyncIterator[_ReaderConnection]:
        async with self._slots:
            if self._closed:
                raise CustomerConnectionError("The StarRocks pool is closed.")
            self._leases += 1
            self._drained.clear()
            connection = None
            reusable = False
            try:
                connection = await self._checkout()
                self._busy.add(connection)
                yield connection
                reusable = not self._closed and not connection.closed
            finally:
                if connection is not None:
                    self._busy.remove(connection)
                    if reusable:
                        self._idle.append(connection)
                    else:
                        connection.close()
                self._leases -= 1
                if not self._leases:
                    self._drained.set()

    async def _checkout(self) -> _ReaderConnection:
        if self._idle:
            connection = self._idle.pop()
            ready = False
            try:
                await connection.ping(reconnect=False)
                ready = True
                return connection
            except _DRIVER_ERRORS:
                pass
            finally:
                if not ready:
                    connection.close()
        try:
            return await _connect(self._target)
        except _DRIVER_ERRORS:
            raise CustomerConnectionError("Unable to connect to StarRocks.") from None

    async def close(self) -> None:
        self._closed = True
        while self._idle:
            self._idle.pop().close()
        await self._drained.wait()

    def get_size(self) -> int:
        return len(self._idle) + len(self._busy)

    def get_idle_size(self) -> int:
        return len(self._idle)

    def get_min_size(self) -> int:
        return 0

    def get_max_size(self) -> int:
        return self._max_size
