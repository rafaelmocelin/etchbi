"""The native reader returned by each registered database adapter."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from backend.query.adapters.registry import Dialect, TlsMode, resolve_tls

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
    tls_mode: TlsMode | None = None
    tls_ca_pem: str | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        # The caller dispatches file readers and reports unsupported engines.
        if self.engine not in Dialect:
            return
        mode, ca = resolve_tls(self.engine, self.tls, self.tls_mode, self.tls_ca_pem)
        object.__setattr__(self, "tls", mode == "verify_identity")
        object.__setattr__(self, "tls_mode", mode)
        object.__setattr__(self, "tls_ca_pem", ca)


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
