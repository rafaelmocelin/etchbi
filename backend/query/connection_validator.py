from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol

from backend.query.adapters.registry import ConnectionEngine as ConnectionEngine
from backend.query.adapters.registry import DatabaseEngine as DatabaseEngine
from backend.query.adapters.registry import (
    Dialect,
    TlsMode,
    database_adapter,
    resolve_tls,
)


class ValidationStatus(StrEnum):
    OK = "ok"
    READ_WRITE_ROLE = "read_write_role"
    AUTH_FAILED = "auth_failed"
    NETWORK_ERROR = "network_error"
    MISSING_SELECT_PRIVILEGE = "missing_select_privilege"


@dataclass(frozen=True, slots=True)
class ConnectionTarget:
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


@dataclass(frozen=True, slots=True)
class ValidationResult:
    status: ValidationStatus
    error_detail: str | None = None


class SupportsConnection(Protocol):
    async def fetch(self, query: str, *args: str) -> list[Any]: ...
    async def fetchrow(self, query: str) -> Any: ...
    async def close(self) -> None: ...


class SupportsConnector(Protocol):
    async def __call__(
        self,
        *,
        host: str,
        port: int,
        database: str,
        user: str,
        password: str,
        ssl: bool | None,
        timeout: float,
        command_timeout: float,
    ) -> SupportsConnection: ...


class ConnectionValidator:
    def __init__(self, *, connector: SupportsConnector | None = None) -> None:
        self._connector = connector

    async def validate(self, target: ConnectionTarget) -> ValidationResult:
        return await database_adapter(target.engine).validate(target, self._connector)
