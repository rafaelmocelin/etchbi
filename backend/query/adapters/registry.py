"""SQL conventions for a Dataset. Files use the PostgreSQL reader.

The connection selects the dialect. Never guess it from a query or retry a
rejected statement against another parser.
"""

from __future__ import annotations

import ssl
from enum import StrEnum
from functools import cache
from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import AfterValidator, BaseModel, Field, WithJsonSchema

from backend.query.adapters.interface import DatabaseAdapter, SQLInstructions
from backend.query.adapters.packages import packages
from backend.shared.errors import ConnectionValidationFailed


class DatabaseSettings(BaseModel, frozen=True, strict=True, extra="forbid"):
    """Public setup fields. No import, executable or connection target here."""

    label: str = Field(min_length=1)
    default_port: int = Field(ge=1, le=65535)
    identifier_quote: str = Field(min_length=1, max_length=1)
    verified_tls_option: bool
    postgres_url: bool
    host_help: str
    connection_help: str
    select_help: str


def discover(root: Path) -> dict[str, DatabaseSettings]:
    """Only direct, declared packages in the installed application participate."""
    settings = {
        package.name: DatabaseSettings.model_validate_json(
            (package / "engine.json").read_bytes()
        )
        for package in packages(root)
    }
    if "postgresql" not in settings:
        raise ValueError("The PostgreSQL adapter is required for sample and file data.")
    return settings


_SETTINGS = discover(Path(__file__).resolve().parent)


class Dialect(StrEnum):
    # Static references in the application and the paired evaluation fixture.
    # The installed packages alone define all runtime members.
    if TYPE_CHECKING:
        POSTGRESQL = "postgresql"
        STARROCKS = "starrocks"
    else:
        locals().update({name.upper(): name for name in _SETTINGS})

    @classmethod
    def of(cls, source: object) -> Dialect:
        engine = getattr(source, "engine", "postgresql")
        return cls.POSTGRESQL if engine == "file" else cls(engine)

    @property
    def adapter(self) -> DatabaseAdapter:
        return _load(self)

    @property
    def label(self) -> str:
        return _SETTINGS[self].label

    def identifier(self, name: str) -> str:
        return self.adapter.identifier(name)

    def relation(self, schema: str | None, table: str) -> str:
        prefix = self.identifier(schema) + "." if schema else ""
        return prefix + self.identifier(table)

    def prepare(self, sql: str) -> str:
        return self.adapter.prepare(sql)

    def inspection_sql(self, sql: str) -> str:
        """For pglast annotations only. Never execute or persist this SQL."""
        return self.adapter.inspection_sql(sql)

    def check_scalar(self, expression: str) -> None:
        self.adapter.check_scalar(expression)

    def check(self, sql: str) -> None:
        self.adapter.check(sql)

    def reads_relation(
        self, sql: str, *, schema_name: str | None, table_name: str
    ) -> bool:
        return self.adapter.reads_relation(
            sql, schema_name=schema_name, table_name=table_name
        )


# The API exposes the installed enum, while stored Connection rows carry strings.
DatabaseEngine = Annotated[
    str,
    AfterValidator(lambda name: Dialect(name).value),
    WithJsonSchema({"type": "string", "enum": list(_SETTINGS)}),
]
ConnectionEngine = DatabaseEngine | Literal["file"]


@cache
def _load(dialect: Dialect) -> DatabaseAdapter:
    # Resolve the package from the installed enum member. Neither a caller
    # nor the public setup metadata specifies a module or an entry point.
    # nosemgrep: non-literal-import
    package = import_module(f".{dialect.value}", __package__)
    adapter = getattr(package, "ADAPTER", None)
    if not isinstance(adapter, DatabaseAdapter) or not isinstance(
        adapter.instructions, SQLInstructions
    ):
        raise TypeError(f"Incomplete database adapter: {dialect}")
    quote = _SETTINGS[dialect].identifier_quote
    if adapter.identifier(quote) != quote * 4:
        raise ValueError(f"Inconsistent identifier quoting for adapter: {dialect}")
    return adapter


def check_installation() -> None:
    """Resolve every declared adapter before serving its setup form."""
    for dialect in Dialect:
        _load(dialect)


def _database_dialect(engine: str) -> Dialect:
    """Only live database engines support direct connections and discovery."""
    try:
        return Dialect(engine)
    except ValueError as exc:
        raise ConnectionValidationFailed("Unsupported database engine.") from exc


def database_adapter(engine: str) -> DatabaseAdapter:
    return _database_dialect(engine).adapter


def database_settings(engine: str) -> DatabaseSettings:
    return _SETTINGS[_database_dialect(engine)]


TlsMode = Literal["verify_identity", "required", "disabled"]


def resolve_tls(
    engine: str,
    requested: bool | None,
    mode: TlsMode | None = None,
    ca: str | None = None,
) -> tuple[TlsMode, str | None]:
    if not database_settings(engine).verified_tls_option:
        return "disabled", None
    if mode is None:
        mode = "disabled" if requested is False else "verify_identity"
    if mode not in ("verify_identity", "required", "disabled"):
        raise ConnectionValidationFailed("Invalid TLS mode.")
    if engine != "starrocks" and (mode == "required" or ca is not None):
        raise ConnectionValidationFailed("This TLS option requires StarRocks.")
    if ca is not None:
        if mode != "verify_identity":
            raise ConnectionValidationFailed(
                "Choose Verify certificate to use a custom CA."
            )
        if len(ca.encode()) > 65536:
            raise ConnectionValidationFailed("The CA certificate exceeds 65,536 bytes.")
        # Reject private keys and trailing junk even if OpenSSL ignores them.
        end = "-----END CERTIFICATE-----"
        parts = ca.strip().split(end)
        if (
            len(parts) < 2
            or parts[-1]
            or any(
                not part.strip().startswith("-----BEGIN CERTIFICATE-----")
                or part.count("-----BEGIN") != 1
                for part in parts[:-1]
            )
        ):
            raise ConnectionValidationFailed("Provide a PEM-encoded CA certificate.")
        try:
            ssl.create_default_context(cadata=ca)
        except (ValueError, ssl.SSLError) as exc:
            raise ConnectionValidationFailed("Invalid CA certificate.") from exc
    return mode, ca


def verified_tls(
    engine: str, requested: bool | None, mode: TlsMode | None = None
) -> bool:
    return resolve_tls(engine, requested, mode)[0] == "verify_identity"
