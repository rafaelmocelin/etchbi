"""The native reader returned by each registered database adapter."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

ROW_LIMIT = 10_000
ROW_LIMIT_SENTINEL = ROW_LIMIT + 1


@dataclass(frozen=True, slots=True)
class CustomerConnectionConfig:
    workspace_id: uuid.UUID
    connection_id: uuid.UUID
    host: str
    port: int
    database_name: str
    username: str
    password: str = field(repr=False)
    engine: str = "postgresql"
    tls: bool = False


class FetchRows(Protocol):
    async def __call__(
        self, sql: str, *, database: str | None
    ) -> list[dict[str, object]]: ...


def _unchanged(sql: str) -> tuple[str, str]:
    return sql, sql


@dataclass(frozen=True, slots=True)
class NativeReader:
    # The original driver owns its connection count and lifecycle.
    driver: object
    fetch: FetchRows
    # SQL retained for the Answer and telemetry, then the bounded wire SQL.
    prepare: Callable[[str], tuple[str, str]] = _unchanged
    needs_dataset_database: bool = False
