"""Read-only PostgreSQL leases, including the isolated file reader."""

from __future__ import annotations

import logging
from contextlib import AbstractAsyncContextManager
from types import TracebackType
from typing import Any, Protocol

import asyncpg  # type: ignore[import-untyped]
from pglast import ast
from pglast.enums import LimitOption

from backend.imports.tables import check_reader
from backend.query.adapters.postgresql_connection import ssl_option
from backend.query.adapters.reader import (
    ROW_LIMIT_SENTINEL,
    CustomerConnectionConfig,
    NativeReader,
)
from backend.query.date_interval_cast import cast_untyped_date_interval_operands
from backend.query.safety import ParsedStatement, validate_select_only
from backend.shared.errors import (
    ConnectionRefused,
    CustomerConnectionError,
    CustomerDBQueryError,
    StatementTimeout,
)

logger = logging.getLogger(__name__)


class SupportsFetchConnection(Protocol):
    def transaction(self, *, readonly: bool) -> AbstractAsyncContextManager[Any]: ...
    async def fetch(self, query: str) -> list[dict[str, object]] | list[Any]: ...


class SupportsAcquireContext(Protocol):
    async def __aenter__(self) -> SupportsFetchConnection: ...
    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...


class SupportsPool(Protocol):
    def acquire(self) -> SupportsAcquireContext: ...


class SupportsPoolFactory(Protocol):
    async def __call__(
        self,
        *,
        host: str,
        port: int,
        user: str,
        password: str,
        database: str,
        ssl: bool | None,
        min_size: int,
        max_size: int,
        server_settings: dict[str, str],
    ) -> SupportsPool: ...


async def open_pool(
    config: CustomerConnectionConfig,
    *,
    factory: SupportsPoolFactory | None,
    min_size: int,
    max_size: int,
) -> NativeReader:
    create: SupportsPoolFactory = factory or asyncpg.create_pool
    connection_id = config.connection_id
    managed = config.engine == "file"
    try:
        setup: dict[str, Any] = {"setup": check_reader} if managed else {}
        pool = await create(
            host=config.host,
            port=config.port,
            user=config.username,
            password=config.password,
            database=config.database_name,
            ssl=ssl_option(config.host, required=config.tls),
            min_size=0 if managed else min_size,
            max_size=min(3, max_size) if managed else max_size,
            server_settings={"statement_timeout": "30000"},
            **setup,
        )
    except OSError as exc:
        raise ConnectionRefused(
            "Customer database connection is unavailable for this query."
        ) from exc
    except asyncpg.PostgresConnectionError as exc:
        logger.warning(
            "Customer database connection failed for connection %s: %s",
            connection_id,
            exc.__class__.__name__,
        )
        raise CustomerConnectionError(
            "Customer database connection is unavailable for this query."
        ) from exc
    except asyncpg.PostgresError as exc:
        logger.warning(
            "Customer pool connect rejected for connection %s: %s",
            connection_id,
            exc.__class__.__name__,
        )
        raise CustomerDBQueryError(
            "Unable to connect to the configured database."
        ) from exc

    async def fetch(sql: str, *, database: str | None) -> list[dict[str, object]]:
        try:
            async with pool.acquire() as connection:
                try:
                    async with connection.transaction(readonly=True):
                        rows = await connection.fetch(sql)
                except asyncpg.InvalidCachedStatementError:
                    # A result type changed after DDL. asyncpg invalidates the
                    # plan before execution, but cannot re-prepare it inside
                    # the aborted transaction. Start one new read-only one.
                    async with connection.transaction(readonly=True):
                        rows = await connection.fetch(sql)
        except asyncpg.QueryCanceledError as exc:
            raise StatementTimeout(
                "Query exceeded the 30 second statement timeout."
            ) from exc
        except asyncpg.PostgresConnectionError as exc:
            raise CustomerConnectionError(
                "Customer database connection is unavailable for this query."
            ) from exc
        return [dict(row) for row in rows]

    return NativeReader(pool, fetch, prepare=_prepare)


def _prepare(sql: str) -> tuple[str, str]:
    parsed = validate_select_only(sql)
    rewritten = cast_untyped_date_interval_operands(sql)
    if rewritten != sql:
        parsed = validate_select_only(rewritten)
    return rewritten, _apply_row_cap(rewritten, parsed)


def _apply_row_cap(sql: str, parsed: ParsedStatement) -> str:
    # Use the parsed statement boundaries to exclude trailing semicolons and
    # comments. The newline terminates any line comment within the statement.
    start = parsed.stmt_location or 0
    end = start + parsed.stmt_len if parsed.stmt_len else None
    read = sql[start:end].strip()
    statement = parsed.stmt
    if (
        isinstance(statement, ast.SelectStmt)
        and statement.limitOption == LimitOption.LIMIT_OPTION_COUNT
    ):
        literal = getattr(statement.limitCount, "val", None)
        limit = literal.ival if isinstance(literal, ast.Integer) else None
        if isinstance(limit, int) and 0 <= limit <= ROW_LIMIT_SENTINEL:
            return read
    return f"SELECT * FROM ({read}\n) AS etchbi_query LIMIT {ROW_LIMIT_SENTINEL}"
