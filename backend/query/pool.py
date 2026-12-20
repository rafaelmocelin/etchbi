from __future__ import annotations

import asyncio
import logging
import uuid
from collections import OrderedDict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from time import perf_counter
from typing import TYPE_CHECKING, Literal, Protocol
from weakref import WeakValueDictionary

from backend.models import QueryExecution
from backend.query.adapters.reader import ROW_LIMIT, NativeReader
from backend.query.adapters.reader import (
    CustomerConnectionConfig as CustomerConnectionConfig,
)
from backend.query.dialect import Dialect
from backend.shared.db import metadata_session
from backend.shared.errors import (
    CustomerConnectionError,
    CustomerDBQueryError,
    EtchBIError,
    RowLimitExceeded,
)
from backend.storage.connections import dataset_database
from backend.storage.connections import get as get_connection

if TYPE_CHECKING:
    from backend.query.adapters.postgresql_pool import SupportsPoolFactory

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class QueryResult:
    rows: list[dict[str, object]]


@dataclass(frozen=True, slots=True)
class PoolHealthSnapshot:
    connection_id: uuid.UUID
    open_connections: int
    idle_connections: int
    in_use_connections: int
    min_connections: int | None
    max_connections: int | None
    availability: Literal["available", "saturated", "exhausted", "unknown"]


class SupportsQueryExecutor(Protocol):
    async def execute(
        self,
        workspace_id: uuid.UUID,
        connection_id: uuid.UUID,
        sql: str,
        *,
        purpose: str,
        dataset_id: uuid.UUID | None = None,
        conversation_id: uuid.UUID | None = None,
    ) -> QueryResult: ...


class SupportsConnectionLookup(Protocol):
    async def __call__(
        self,
        workspace_id: uuid.UUID,
        connection_id: uuid.UUID,
    ) -> CustomerConnectionConfig: ...


@dataclass(slots=True)
class _PoolEntry:
    config: CustomerConnectionConfig
    pool: NativeReader
    borrowers: int = 0
    retired: bool = False

    async def retire(self) -> None:
        self.retired = True
        if not self.borrowers:
            await _close_pool(self.pool.driver)


class CustomerPool:
    """Bounded LRU of authenticated pools, scoped by workspace and connection.

    Resolve the target on each use so a deletion or rotation also takes effect
    in other processes. Only creation for the same key needs serialization.
    """

    def __init__(
        self,
        *,
        connection_lookup: SupportsConnectionLookup | None = None,
        pool_factory: SupportsPoolFactory | None = None,
        min_size: int = 2,
        max_size: int = 10,
        max_cached_pools: int = 32,
    ) -> None:
        if max_cached_pools < 1:
            raise ValueError("max_cached_pools must be positive")
        self._connection_lookup = connection_lookup or _load_connection
        self._pool_factory = pool_factory
        self._min_size = min_size
        self._max_size = max_size
        self._max_cached_pools = max_cached_pools
        self._pools: OrderedDict[tuple[uuid.UUID, uuid.UUID], _PoolEntry] = (
            OrderedDict()
        )
        self._locks: WeakValueDictionary[tuple[uuid.UUID, uuid.UUID], asyncio.Lock] = (
            WeakValueDictionary()
        )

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
        started_at = datetime.now(UTC)
        started_perf = perf_counter()
        row_count: int | None = None
        error_code: str | None = None

        try:
            async with self._borrow_pool(workspace_id, connection_id) as pool:
                database = None
                if pool.needs_dataset_database and dataset_id is not None:
                    database = await dataset_database(
                        workspace_id, connection_id, dataset_id
                    )
                    if not database:
                        raise CustomerDBQueryError(
                            "Dataset not found for this connection."
                        )
                sql, execution_sql = pool.prepare(sql)
                rows = await pool.fetch(execution_sql, database=database)
            row_count = len(rows)
            if row_count > ROW_LIMIT:
                raise RowLimitExceeded("Query returned more than 10000 rows.")
            return QueryResult(rows=rows)
        except EtchBIError as exc:
            # Preserve the specific failure, including unreadable credentials
            # and statements rejected before execution.
            error_code = type(exc).__name__
            raise
        except OSError as exc:
            error_code = CustomerConnectionError.__name__
            logger.warning(
                "Customer database connection lost for connection %s (purpose %s): %s",
                connection_id,
                purpose,
                exc.__class__.__name__,
            )
            raise CustomerConnectionError(
                "Customer database connection is unavailable for this query."
            ) from exc
        except Exception as exc:
            error_code = CustomerDBQueryError.__name__
            # Driver messages may contain actual row values and SQL.
            logger.warning(
                "Customer query failed for connection %s (purpose %s): %s",
                connection_id,
                purpose,
                exc.__class__.__name__,
            )
            raise CustomerDBQueryError("Customer database query failed.") from exc
        finally:
            completed_at = datetime.now(UTC)
            duration_ms = int((perf_counter() - started_perf) * 1000)
            # Recording must never mask the original error.
            try:
                await _record_query_execution(
                    workspace_id=workspace_id,
                    dataset_id=dataset_id,
                    conversation_id=conversation_id,
                    sql_text=sql,
                    sql_purpose=purpose,
                    row_count=row_count,
                    duration_ms=duration_ms,
                    started_at=started_at,
                    completed_at=completed_at,
                    error_code=error_code,
                )
            except Exception:
                pass  # noqa: S110 — telemetry failure must not replace the original error

    @asynccontextmanager
    async def _borrow_pool(
        self, workspace_id: uuid.UUID, connection_id: uuid.UUID
    ) -> AsyncIterator[NativeReader]:
        entry = await self._get_pool(workspace_id, connection_id)
        # Reserve before any await, including eviction, Dataset lookup or a
        # driver queue. A retired pool closes on the final release.
        entry.borrowers += 1
        try:
            while len(self._pools) > self._max_cached_pools:
                _, evicted = self._pools.popitem(last=False)
                await evicted.retire()
            yield entry.pool
        finally:
            entry.borrowers -= 1
            if entry.retired and not entry.borrowers:
                await _close_pool(entry.pool.driver)

    async def _get_pool(
        self, workspace_id: uuid.UUID, connection_id: uuid.UUID
    ) -> _PoolEntry:
        key = workspace_id, connection_id
        async with self._locks.setdefault(key, asyncio.Lock()):
            config = await self._connection_lookup(workspace_id, connection_id)
            if (config.workspace_id, config.connection_id) != key:
                raise CustomerDBQueryError("Connection not found for workspace.")
            cached = self._pools.get(key)
            if cached is not None:
                if cached.config == config:
                    self._pools.move_to_end(key)
                    return cached
                del self._pools[key]
                await cached.retire()
            entry = _PoolEntry(config, await self._open_pool(config))
            self._pools[key] = entry
            return entry

    async def _open_pool(self, config: CustomerConnectionConfig) -> NativeReader:
        try:
            adapter = Dialect.of(config).adapter
        except ValueError as exc:
            raise CustomerDBQueryError("Unsupported connection type.") from exc
        return await adapter.open_pool(
            config,
            factory=self._pool_factory,
            min_size=self._min_size,
            max_size=self._max_size,
        )

    async def close(self) -> None:
        """Clear the cache now. Busy pools close on their final release."""
        pools = list(self._pools.values())
        self._pools.clear()
        for entry in pools:
            await entry.retire()

    def health_snapshot(self) -> list[PoolHealthSnapshot]:
        """Return per-connection pool metrics for health reporting."""
        snapshots: list[PoolHealthSnapshot] = []
        for entry in self._pools.values():
            snapshot = _snapshot_pool(entry.config.connection_id, entry.pool.driver)
            if snapshot is not None:
                snapshots.append(snapshot)
        return snapshots


async def _load_connection(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
) -> CustomerConnectionConfig:
    connection = await get_connection(workspace_id, connection_id)
    if connection is None:
        raise CustomerDBQueryError("Connection not found for workspace.")

    return CustomerConnectionConfig(
        workspace_id=connection.workspace_id,
        connection_id=connection.id,
        host=connection.host,
        port=connection.port,
        database_name=connection.database_name,
        username=connection.username,
        password=connection.password,
        engine=connection.engine,
        tls=connection.tls,
        tls_mode=getattr(connection, "tls_mode", None),
        tls_ca_pem=getattr(connection, "tls_ca_pem", None),
    )


async def _close_pool(pool: object) -> None:
    close = getattr(pool, "close", None)
    if callable(close):
        await close()


def _snapshot_pool(
    connection_id: uuid.UUID,
    pool: object,
) -> PoolHealthSnapshot | None:
    get_size = getattr(pool, "get_size", None)
    get_idle_size = getattr(pool, "get_idle_size", None)
    get_min_size = getattr(pool, "get_min_size", None)
    get_max_size = getattr(pool, "get_max_size", None)
    if not (
        callable(get_size)
        and callable(get_idle_size)
        and callable(get_min_size)
        and callable(get_max_size)
    ):
        return None

    open_connections = int(get_size())
    idle_connections = int(get_idle_size())
    min_connections = int(get_min_size())
    max_connections = int(get_max_size())
    in_use_connections = max(open_connections - idle_connections, 0)
    availability = _availability(
        open_connections=open_connections,
        idle_connections=idle_connections,
        in_use_connections=in_use_connections,
        max_connections=max_connections,
    )
    return PoolHealthSnapshot(
        connection_id=connection_id,
        open_connections=open_connections,
        idle_connections=idle_connections,
        in_use_connections=in_use_connections,
        min_connections=min_connections,
        max_connections=max_connections,
        availability=availability,
    )


def _availability(
    *,
    open_connections: int,
    idle_connections: int,
    in_use_connections: int,
    max_connections: int,
) -> Literal["available", "saturated", "exhausted", "unknown"]:
    if max_connections <= 0:
        return "unknown"
    if idle_connections <= 0 and open_connections >= max_connections:
        return "exhausted"
    if in_use_connections / max_connections >= 0.8:
        return "saturated"
    return "available"


async def _record_query_execution(
    *,
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID | None,
    conversation_id: uuid.UUID | None,
    sql_text: str,
    sql_purpose: str,
    row_count: int | None,
    duration_ms: int,
    started_at: datetime,
    completed_at: datetime,
    error_code: str | None,
) -> None:
    execution = QueryExecution(
        workspace_id=workspace_id,
        dataset_id=dataset_id,
        conversation_id=conversation_id,
        sql_text=sql_text,
        sql_purpose=sql_purpose,
        row_count=row_count,
        duration_ms=duration_ms,
        started_at=started_at,
        completed_at=completed_at,
        error_code=error_code,
    )

    async with metadata_session() as session:
        session.add(execution)
        await session.commit()


_SHARED_POOL: CustomerPool | None = None


def shared_customer_pool() -> CustomerPool:
    """The API process's one customer pool.

    A `CustomerPool` keeps an asyncpg pool per customer connection. Building one
    per request leaked those connections (none was ever closed), and a customer
    database behind a session pooler (Supabase allows 15 sessions) then refused
    every new query. Routes share this one instead.
    """
    global _SHARED_POOL
    if _SHARED_POOL is None:
        _SHARED_POOL = CustomerPool()
    return _SHARED_POOL
