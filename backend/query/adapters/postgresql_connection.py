"""PostgreSQL credential checks, health details and schema discovery."""

from __future__ import annotations

import ssl
import time
from functools import cache
from pathlib import Path
from typing import Any

import asyncpg  # type: ignore[import-untyped]

from backend.query.connection_health import (
    MAX_READABLE_SCHEMAS,
    HealthVerdict,
    ProbeOutcome,
    build_verdict,
)
from backend.query.connection_validator import (
    ConnectionTarget,
    ConnectionValidator,
    SupportsConnection,
    SupportsConnector,
    ValidationResult,
    ValidationStatus,
)
from backend.query.identifiers import quote_identifier
from backend.query.postgres_catalog import (
    LIST_COLUMNS_SQL,
    PRIVILEGE_SNAPSHOT_SQL,
    RELATIONS_SQL,
    SERVER_VERSION_SQL,
    TABLE_COUNT_SQL,
)
from backend.query.schema_browser import Column, Relation
from backend.shared.errors import CustomerDBQueryError


def ssl_option(host: str, *, required: bool) -> bool | None:
    """True verifies the server with the runtime's trusted roots in asyncpg.

    None preserves the driver policy for existing unverified connections.
    Empty hosts and Unix sockets can skip the TCP handshake altogether.
    """
    if not required:
        return None
    if not host.strip() or host.startswith("/"):
        raise ssl.SSLError("Verified TLS needs a network host.")
    return True


async def _connect(
    target: ConnectionTarget,
    connector: SupportsConnector | None,
    *,
    command_timeout: float = 5.0,
) -> SupportsConnection:
    connect: SupportsConnector = connector or asyncpg.connect
    return await connect(
        host=target.host,
        port=target.port,
        database=target.database_name,
        user=target.username,
        password=target.password,
        ssl=ssl_option(target.host, required=target.tls),
        timeout=5.0,
        command_timeout=command_timeout,
    )


async def validate(
    target: ConnectionTarget, connector: SupportsConnector | None
) -> ValidationResult:
    try:
        connection = await _connect(target, connector)
    except (
        asyncpg.InvalidAuthorizationSpecificationError,
        asyncpg.InvalidPasswordError,
    ):
        return ValidationResult(status=ValidationStatus.AUTH_FAILED)
    except asyncpg.InvalidCatalogNameError:
        return ValidationResult(
            status=ValidationStatus.NETWORK_ERROR,
            error_detail="Database not found. Check the PostgreSQL database name.",
        )
    except (OSError, asyncpg.PostgresError) as exc:
        if target.tls and (
            isinstance(exc, ssl.SSLError)
            or (isinstance(exc, ConnectionError) and "rejected SSL upgrade" in str(exc))
        ):
            return ValidationResult(
                status=ValidationStatus.NETWORK_ERROR,
                error_detail=(
                    "TLS negotiation failed. Check that PostgreSQL supports TLS, "
                    "the host matches the certificate and EtchBI trusts its issuer."
                ),
            )
        return ValidationResult(status=ValidationStatus.NETWORK_ERROR)

    try:
        row = await connection.fetchrow(PRIVILEGE_SNAPSHOT_SQL)
    except (OSError, asyncpg.PostgresError):
        row = None
    finally:
        await connection.close()

    if row is None:
        return ValidationResult(
            status=ValidationStatus.NETWORK_ERROR,
            error_detail=(
                "EtchBI could not verify the PostgreSQL role's permissions. "
                "Check the role and try again."
            ),
        )
    if row["is_superuser"] or row["can_write"]:
        return ValidationResult(status=ValidationStatus.READ_WRITE_ROLE)
    if not row["has_select_privilege"]:
        return ValidationResult(status=ValidationStatus.MISSING_SELECT_PRIVILEGE)
    return ValidationResult(status=ValidationStatus.OK)


async def probe(
    target: ConnectionTarget,
    validator: ConnectionValidator,
    connector: SupportsConnector | None,
) -> HealthVerdict:
    started = time.monotonic()
    result = await validator.validate(target)
    elapsed_ms = int((time.monotonic() - started) * 1000)

    if result.status in (
        ValidationStatus.AUTH_FAILED,
        ValidationStatus.NETWORK_ERROR,
    ):
        return build_verdict(
            ProbeOutcome(
                validation_status=result.status,
                latency_ms=None,
                error_detail=result.error_detail,
            )
        )

    server_version, table_count, readable_schemas = await _gather_details(
        target, connector
    )
    return build_verdict(
        ProbeOutcome(
            validation_status=result.status,
            latency_ms=elapsed_ms,
            server_version=server_version,
            table_count=table_count,
            readable_schemas=readable_schemas,
        )
    )


async def _gather_details(
    target: ConnectionTarget, connector: SupportsConnector | None
) -> tuple[str | None, int | None, tuple[str, ...]]:
    try:
        connection = await _connect(target, connector)
    except (OSError, TimeoutError, asyncpg.PostgresError):
        return None, None, ()

    try:
        version_row = await connection.fetchrow(SERVER_VERSION_SQL)
        count_row = await connection.fetchrow(TABLE_COUNT_SQL)
    except (OSError, TimeoutError, asyncpg.PostgresError):
        return None, None, ()
    finally:
        await connection.close()

    server_version = (
        str(version_row["server_version"]) if version_row is not None else None
    )
    table_count = int(count_row["table_count"]) if count_row is not None else None
    readable_schemas = _normalize_schema_names(
        count_row["schema_names"] if count_row is not None else None
    )
    return server_version, table_count, readable_schemas


def _normalize_schema_names(names: object) -> tuple[str, ...]:
    """Sorted, deduped, capped-at-12 schema names — defensive against any
    shape the driver hands back (``None`` on an empty ``array_agg``, or
    anything else on a malformed row), since this must never be the reason a
    best-effort probe detail fails.
    """
    if not isinstance(names, (list, tuple)):
        return ()
    unique = {str(name) for name in names if name}
    return tuple(sorted(unique)[:MAX_READABLE_SCHEMAS])


async def _fetch(
    target: ConnectionTarget,
    connector: SupportsConnector | None,
    query: str,
    *args: str,
) -> list[Any]:
    try:
        conn = await _connect(target, connector, command_timeout=30.0)
    except (OSError, asyncpg.PostgresError) as exc:
        raise CustomerDBQueryError("Unable to connect to database.") from exc
    try:
        return await conn.fetch(query, *args)
    except (OSError, asyncpg.PostgresError) as exc:
        raise CustomerDBQueryError("Unable to inspect database schema.") from exc
    finally:
        await conn.close()


async def list_relations(
    target: ConnectionTarget, connector: SupportsConnector | None
) -> list[Relation]:
    rows = await _fetch(target, connector, RELATIONS_SQL)
    return [
        Relation(
            schema_name=row["schema_name"],
            relation_name=row["table_name"],
            kind=row["kind"],
            row_estimate=int(row["row_estimate"] or 0),
        )
        for row in rows
    ]


async def list_columns(
    target: ConnectionTarget,
    schema_name: str,
    table_name: str,
    connector: SupportsConnector | None,
) -> list[Column]:
    rows = await _fetch(target, connector, LIST_COLUMNS_SQL, schema_name, table_name)
    return [
        Column(
            name=row["column_name"],
            data_type=row["data_type"],
            is_nullable=bool(row["is_nullable"]),
            column_default=row["column_default"],
        )
        for row in rows
    ]


@cache
def _readonly_role_template() -> str:
    path = Path(__file__).resolve().parents[1] / "templates" / "readonly_role.sql"
    return path.read_text(encoding="utf-8")


def privilege_snippet(
    database_name: str, role_name: str, *, existing_reader: bool
) -> str:
    role = quote_identifier(role_name)
    if existing_reader:
        return (
            "-- Run in the connected database for an approved schema and table.\n"
            f'GRANT USAGE ON SCHEMA "your_schema" TO {role};\n'
            f'GRANT SELECT ON TABLE "your_schema"."your_table" TO {role};\n'
        )
    return _readonly_role_template().format(
        database_name=quote_identifier(database_name),
        role_name=role,
    )
