"""Schema browser — lists tables/views and columns from a customer database.

Public interface:
  list_relations(workspace_id, connection_id) -> list[Relation]
  list_columns(workspace_id, connection_id, schema_name, table_name) -> list[Column]
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Protocol

from backend.query.adapters.registry import database_adapter
from backend.query.connection_validator import ConnectionTarget, SupportsConnector
from backend.shared.errors import CustomerDBQueryError


@dataclass(frozen=True, slots=True)
class Relation:
    schema_name: str
    relation_name: str
    kind: str  # "table" | "view"
    row_estimate: int


@dataclass(frozen=True, slots=True)
class Column:
    name: str
    data_type: str
    is_nullable: bool
    column_default: str | None


class _SupportsConnectionLookup(Protocol):
    async def __call__(
        self,
        workspace_id: uuid.UUID,
        connection_id: uuid.UUID,
    ) -> Any | None: ...


async def list_relations(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    *,
    connection_lookup: _SupportsConnectionLookup | None = None,
    connector: SupportsConnector | None = None,
) -> list[Relation]:
    target = await _get_target(workspace_id, connection_id, connection_lookup)
    return await database_adapter(target.engine).list_relations(target, connector)


async def list_columns(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    schema_name: str,
    table_name: str,
    *,
    connection_lookup: _SupportsConnectionLookup | None = None,
    connector: SupportsConnector | None = None,
) -> list[Column]:
    target = await _get_target(workspace_id, connection_id, connection_lookup)
    return await database_adapter(target.engine).list_columns(
        target, schema_name, table_name, connector
    )


async def _get_target(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    connection_lookup: _SupportsConnectionLookup | None,
) -> ConnectionTarget:
    lookup = connection_lookup or _default_lookup
    secret = await lookup(workspace_id, connection_id)
    if secret is None:
        raise CustomerDBQueryError("Connection not found for workspace.")
    return ConnectionTarget(
        host=secret.host,
        port=secret.port,
        database_name=secret.database_name,
        username=secret.username,
        password=secret.password,
        engine=secret.engine,
        tls=secret.tls,
        tls_mode=getattr(secret, "tls_mode", None),
        tls_ca_pem=getattr(secret, "tls_ca_pem", None),
    )


async def _default_lookup(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
) -> Any | None:
    from backend.storage.connections import (
        get,  # noqa: PLC0415 — lazy import avoids circular dep
    )

    return await get(workspace_id, connection_id)
