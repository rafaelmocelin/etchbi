"""Developer-only metadata backup and isolated restore.

This is not a product compatibility path. It exports EtchBI's metadata Postgres
(conversations, typed or legacy memory, Kept Answers, reports, briefs,
operations, Configurator state, and related rows) using the source database's
actual schema so a migration can change columns without losing a restore point.

Restore never targets the live ``etchbi`` database. Isolated verification uses a
throwaway ``etchbi_restore_*`` database on loopback.
"""

from __future__ import annotations

import base64
import gzip
import json
import os
import re
import subprocess
import sys
import uuid
import warnings
from collections.abc import Mapping
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

import asyncpg  # type: ignore[import-untyped]
from sqlalchemy import MetaData, Table, select, text
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.engine import Connection, make_url

from backend.models.schema import metadata as app_metadata
from backend.shared.config import get_settings
from backend.shared.db import get_engine, metadata_session

ARCHIVE_FORMAT: Final = "etchbi-metadata-backup@1"
RESTORE_NAME_PREFIX: Final = "etchbi_restore_"
PROTECTED_DATABASE_NAMES: Final = frozenset(
    {"etchbi", "postgres", "template0", "template1"}
)
LOOPBACK_HOSTS: Final = frozenset({"localhost", "127.0.0.1", "::1", "postgres"})
_RESTORE_NAME_RE = re.compile(r"^etchbi_restore_[a-z0-9]+$")
_BYTES_KEY = "__bytes__"
_DATETIME_KEY = "__datetime__"
_DATE_KEY = "__date__"
_DECIMAL_KEY = "__decimal__"

REPO_ROOT = Path(__file__).resolve().parents[2]
ALEMBIC_INI = REPO_ROOT / "backend" / "alembic.ini"


class MetadataBackupError(ValueError):
    """Invalid archive, unsafe restore target, or failed verification."""


def backup_tables(meta: MetaData | None = None) -> tuple[Table, ...]:
    source = meta if meta is not None else app_metadata
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="Cannot correctly sort tables")
        return tuple(source.sorted_tables)


def _reflect_backup_tables(connection: Connection) -> tuple[Table, ...]:
    """Use the database's actual revision, including columns about to migrate."""
    reflected = MetaData()
    reflected.reflect(bind=connection)
    return backup_tables(reflected)


def default_backup_path(now: datetime | None = None) -> Path:
    stamp = (now or datetime.now(UTC)).strftime("%Y%m%dT%H%M%SZ")
    return REPO_ROOT / "var" / "backups" / f"etchbi-metadata-{stamp}.json.gz"


def _url_parts() -> tuple[str, int, str, str | None, str | None]:
    url = make_url(get_settings().database_url)
    host = url.host or "localhost"
    port = int(url.port or 5432)
    database = url.database or "etchbi"
    return host, port, database, url.username, url.password


def assert_loopback_host(host: str) -> None:
    if host not in LOOPBACK_HOSTS:
        raise MetadataBackupError(
            f"metadata restore is only allowed on loopback hosts, not {host!r}"
        )


def assert_safe_restore_database(name: str) -> None:
    if name in PROTECTED_DATABASE_NAMES:
        raise MetadataBackupError(
            f"refusing to restore onto protected database {name!r}"
        )
    if not _RESTORE_NAME_RE.fullmatch(name):
        raise MetadataBackupError(
            "restore database name must match etchbi_restore_<lowercase>"
        )


def encode_cell(value: object) -> object:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, bytes):
        return {_BYTES_KEY: base64.b64encode(value).decode("ascii")}
    if isinstance(value, datetime):
        return {_DATETIME_KEY: value.isoformat()}
    if isinstance(value, date):
        return {_DATE_KEY: value.isoformat()}
    if isinstance(value, Decimal):
        return {_DECIMAL_KEY: str(value)}
    if isinstance(value, (dict, list)):
        return json.loads(json.dumps(value, default=str))
    return str(value)


def decode_cell(value: object) -> object:
    if isinstance(value, dict):
        if _BYTES_KEY in value:
            return base64.b64decode(str(value[_BYTES_KEY]))
        if _DATETIME_KEY in value:
            return datetime.fromisoformat(str(value[_DATETIME_KEY]))
        if _DATE_KEY in value:
            return date.fromisoformat(str(value[_DATE_KEY]))
        if _DECIMAL_KEY in value:
            return Decimal(str(value[_DECIMAL_KEY]))
    return value


def _row_payload(mapping: Any) -> dict[str, object]:
    return {str(key): encode_cell(value) for key, value in dict(mapping).items()}


async def build_archive(
    *,
    tables: tuple[Table, ...] | None = None,
    source_database: str | None = None,
) -> dict[str, object]:
    host, _port, database, _user, _password = _url_parts()
    payload_tables: dict[str, list[dict[str, object]]] = {}
    async with metadata_session() as session:
        connection = await session.connection()
        selected = (
            tables
            if tables is not None
            else await connection.run_sync(_reflect_backup_tables)
        )
        for table in selected:
            result = await session.execute(select(table))
            payload_tables[table.name] = [
                _row_payload(row) for row in result.mappings()
            ]
    return {
        "format": ARCHIVE_FORMAT,
        "created_at": datetime.now(UTC).isoformat(),
        "source_host": host,
        "source_database": source_database or database,
        "table_order": [table.name for table in selected],
        "tables": payload_tables,
    }


def write_archive(archive: Mapping[str, object], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(archive, indent=2, sort_keys=True).encode("utf-8")
    path.write_bytes(gzip.compress(encoded))
    return path


def load_archive(path: Path) -> dict[str, object]:
    raw = path.read_bytes()
    if path.suffix == ".gz" or raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    try:
        payload = json.loads(raw.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise MetadataBackupError("backup archive is not valid JSON") from exc
    if not isinstance(payload, dict) or payload.get("format") != ARCHIVE_FORMAT:
        raise MetadataBackupError(f"backup archive format must be {ARCHIVE_FORMAT}")
    tables = payload.get("tables")
    if not isinstance(tables, dict):
        raise MetadataBackupError("backup archive is missing tables")
    return payload


async def export_metadata(path: Path | None = None) -> Path:
    archive = await build_archive()
    return write_archive(archive, path or default_backup_path())


def _admin_dsn(database: str = "postgres") -> str:
    host, port, _name, user, password = _url_parts()
    user = user or "postgres"
    password = password or ""
    return f"postgresql://{user}:{password}@{host}:{port}/{database}"


def _async_database_url(database: str) -> str:
    host, port, _name, user, password = _url_parts()
    user = user or "postgres"
    password = password or "postgres"
    return f"postgresql+asyncpg://{user}:{password}@{host}:{port}/{database}"


async def _connect_admin() -> asyncpg.Connection:
    host, port, _name, user, password = _url_parts()
    assert_loopback_host(host)
    return await asyncpg.connect(
        host=host,
        port=port,
        user=user or "postgres",
        password=password,
        database="postgres",
    )


async def create_restore_database(name: str) -> None:
    assert_safe_restore_database(name)
    conn = await _connect_admin()
    try:
        exists = await conn.fetchval(
            "SELECT 1 FROM pg_database WHERE datname = $1", name
        )
        if exists:
            await conn.execute(
                """
                SELECT pg_terminate_backend(pid)
                FROM pg_stat_activity
                WHERE datname = $1 AND pid <> pg_backend_pid()
                """,
                name,
            )
            # Identifier cannot be bound; assert_safe_restore_database matched it above.
            # nosemgrep
            await conn.execute(f'DROP DATABASE "{name}"')
        # Identifier cannot be bound; assert_safe_restore_database matched it above.
        # nosemgrep
        await conn.execute(f'CREATE DATABASE "{name}"')
    finally:
        await conn.close()


async def drop_restore_database(name: str) -> None:
    assert_safe_restore_database(name)
    conn = await _connect_admin()
    try:
        await conn.execute(
            """
            SELECT pg_terminate_backend(pid)
            FROM pg_stat_activity
            WHERE datname = $1 AND pid <> pg_backend_pid()
            """,
            name,
        )
        # Identifier cannot be bound; assert_safe_restore_database matched it above.
        # nosemgrep
        await conn.execute(f'DROP DATABASE IF EXISTS "{name}"')
    finally:
        await conn.close()


def migrate_restore_database(database: str, revision: str = "head") -> None:
    assert_safe_restore_database(database)
    env = os.environ.copy()
    env["DATABASE_URL"] = _async_database_url(database)
    env["ETCHBI_IGNORE_DOTENV"] = "1"
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "alembic",
            "-c",
            str(ALEMBIC_INI),
            "upgrade",
            revision,
        ],
        cwd=REPO_ROOT,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        raise MetadataBackupError(
            "alembic upgrade failed for restore database: "
            + (completed.stderr or completed.stdout)
        )


def _table_by_name() -> dict[str, Table]:
    return {table.name: table for table in backup_tables()}


def _decoded_row(table: Table, row: dict[str, object]) -> dict[str, object]:
    decoded: dict[str, object] = {}
    for key, value in row.items():
        if key not in table.c:
            continue
        column = table.c[key]
        # Archives include generated values, but PostgreSQL must recompute them.
        if column.computed is not None:
            continue
        cell = decode_cell(value)
        if isinstance(column.type, PGUUID) and isinstance(cell, str):
            cell = uuid.UUID(cell)
        decoded[key] = cell
    return decoded


async def restore_archive(archive: dict[str, object], database: str) -> None:
    assert_safe_restore_database(database)
    host, _port, _source, _user, _password = _url_parts()
    assert_loopback_host(host)
    tables_payload = archive["tables"]
    if not isinstance(tables_payload, dict):
        raise MetadataBackupError("backup archive is missing tables")
    order = archive.get("table_order")
    names = (
        [str(name) for name in order]
        if isinstance(order, list)
        else list(tables_payload)
    )
    previous = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = _async_database_url(database)
    get_settings.cache_clear()
    get_engine.cache_clear()
    try:
        async with metadata_session() as session:
            connection = await session.connection()
            known = {
                table.name: table
                for table in await connection.run_sync(_reflect_backup_tables)
            }
            await session.execute(text("SET session_replication_role = replica"))
            existing = [name for name in known if name != "alembic_version"]
            if existing:
                quoted = ", ".join(f'"{name}"' for name in existing)
                await session.execute(
                    # Table names come from reflecting this database's own schema.
                    # nosemgrep
                    text(f"TRUNCATE TABLE {quoted} RESTART IDENTITY CASCADE")
                )
            for name in names:
                if name == "alembic_version":
                    continue
                table = known.get(name)
                if table is None:
                    continue
                rows = tables_payload.get(name) or []
                if not isinstance(rows, list) or not rows:
                    continue
                payload = [_decoded_row(table, row) for row in rows]
                await session.execute(table.insert(), payload)
            await session.execute(text("SET session_replication_role = origin"))
            await session.commit()
    finally:
        await get_engine().dispose()
        get_engine.cache_clear()
        get_settings.cache_clear()
        if previous is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous
        get_settings.cache_clear()


async def restore_and_verify(
    path: Path,
    *,
    database: str | None = None,
    keep_database: bool = False,
) -> dict[str, object]:
    archive = load_archive(path)
    revision = _archive_revision(archive)
    name = database or f"{RESTORE_NAME_PREFIX}{uuid.uuid4().hex[:12]}"
    assert_safe_restore_database(name)
    await create_restore_database(name)
    try:
        migrate_restore_database(name, revision)
        await restore_archive(archive, name)
        if revision != "head":
            migrate_restore_database(name)
        proof = await _verify_restored_primary_keys(name, archive)
    except Exception:
        if not keep_database:
            await drop_restore_database(name)
        raise
    if not keep_database:
        await drop_restore_database(name)
    return {
        "database": name,
        "kept": keep_database,
        "tables_verified": proof,
    }


def _archive_revision(archive: Mapping[str, object]) -> str:
    tables = archive.get("tables")
    if not isinstance(tables, dict):
        raise MetadataBackupError("backup archive is missing tables")
    versions = tables.get("alembic_version")
    if versions is None:
        return "head"
    if not isinstance(versions, list) or len(versions) != 1:
        raise MetadataBackupError("backup archive has an invalid schema revision")
    row = versions[0]
    revision = row.get("version_num") if isinstance(row, dict) else None
    if not isinstance(revision, str) or not re.fullmatch(
        r"[0-9]{4}_[a-z0-9_]+", revision
    ):
        raise MetadataBackupError("backup archive has an invalid schema revision")
    return revision


async def _verify_restored_primary_keys(
    database: str,
    archive: dict[str, object],
) -> dict[str, int]:
    tables_payload = archive["tables"]
    assert isinstance(tables_payload, dict)
    known = _table_by_name()
    conn = await asyncpg.connect(_admin_dsn(database))
    try:
        counts: dict[str, int] = {}
        for name, rows in tables_payload.items():
            if not isinstance(rows, list) or not rows:
                continue
            table = known.get(name)
            if table is None:
                continue
            pk_cols = [column.name for column in table.primary_key.columns]
            if not pk_cols:
                raise MetadataBackupError(f"table {name} has no primary key")
            quoted = name.replace('"', "")
            for row in rows:
                decoded = _decoded_row(table, row)
                clauses = []
                values: list[object] = []
                for index, column in enumerate(pk_cols, start=1):
                    clauses.append(f'"{column}" = ${index}')
                    values.append(decoded[column])
                # Only reflected tables reach here; key values are bound parameters.
                # nosemgrep
                found = await conn.fetchval(
                    f'SELECT 1 FROM "{quoted}" WHERE {" AND ".join(clauses)}',
                    *values,
                )
                if not found:
                    raise MetadataBackupError(
                        f"restore verification failed for {name}: missing {values}"
                    )
            counts[name] = len(rows)
        return counts
    finally:
        await conn.close()
