"""
`model-check setup`: provision the built-in model-check data on the metadata database.

Idempotent, so it is safe on every deploy. In one transaction under an advisory lock it:

1. creates schema ``etchbi_model_check`` and table ``"gold.daily_kpis"`` and loads
the generated rows only when the stored count or checksum differs from the generator's;
2. creates the read-only login role and rotates its password on every run, granting
USAGE and SELECT on that schema only; 3. creates the hidden system workspace, with no
human members; 4. creates the ordinary Connection to the metadata database as that role,
its password encrypted through the credential vault and rewritten on every run; 5.
creates the Dataset on the built-in table from the committed fixture; 6. creates the
internal model-check user, a member of the system workspace only, with an unusable
login.

Nothing here is customer data. The metadata DB host, port and database come from
DATABASE_URL.
"""

from __future__ import annotations

import json
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import asyncpg  # type: ignore[import-untyped]
from sqlalchemy.engine import URL, make_url

from backend.auth.passwords import hash_password
from backend.evaluation.model_check.data import (
    COLUMNS,
    TABLE,
    create_table_sql,
    generate_rows,
    quoted_relation,
    rows_checksum,
)
from backend.evaluation.model_check.fixture import (
    load_fixture,
    rewrite_table_references,
)
from backend.evaluation.model_check.ids import (
    MODEL_CHECK_CONNECTION_ID,
    MODEL_CHECK_CONNECTION_NAME,
    MODEL_CHECK_DATASET_ID,
    MODEL_CHECK_SCHEMA,
    MODEL_CHECK_USER_EMAIL,
    MODEL_CHECK_USER_ID,
    MODEL_CHECK_USER_NAME,
    MODEL_CHECK_WORKSPACE_ID,
    MODEL_CHECK_WORKSPACE_NAME,
    MODEL_CHECK_WORKSPACE_SLUG,
    reader_role_for,
)
from backend.query.connection_health import ConnectionHealthProber
from backend.query.connection_validator import ConnectionTarget
from backend.shared.config import get_settings
from backend.shared.errors import ModelCheckSetupError
from backend.storage import connections as connections_storage
from backend.storage.credentials import CredentialVault

#: Serialises concurrent setup runs (distinct from the ops provisioning lock, 120167).
SETUP_LOCK_KEY = 120168
_SAFE_PASSWORD = re.compile(r"^[A-Za-z0-9_-]+$")


@dataclass(frozen=True, slots=True)
class ModelCheckSetupReport:
    table_action: str  # "loaded" or "unchanged"
    table_rows: int
    table_checksum: str
    reader_role: str
    workspace_id: str
    connection_id: str
    dataset_id: str
    user_id: str
    dataset_rewritten_references: int
    connection_health: str
    metadata_host: str
    metadata_port: int
    metadata_database: str

    def as_dict(self) -> dict[str, object]:
        return {
            "table": {
                "schema": MODEL_CHECK_SCHEMA,
                "name": TABLE,
                "action": self.table_action,
                "rows": self.table_rows,
                "checksum": self.table_checksum,
            },
            "reader_role": self.reader_role,
            "workspace_id": self.workspace_id,
            "connection_id": self.connection_id,
            "dataset_id": self.dataset_id,
            "user_id": self.user_id,
            "dataset_rewritten_references": self.dataset_rewritten_references,
            "connection_health": self.connection_health,
            "metadata_connection": {
                "host": self.metadata_host,
                "port": self.metadata_port,
                "database": self.metadata_database,
            },
        }


async def setup_model_check(
    *,
    database_url: str | None = None,
    vault: CredentialVault | None = None,
) -> ModelCheckSetupReport:
    """Create or refresh every piece of the model check on the metadata database."""
    url = make_url(database_url or get_settings().database_url)
    if not url.host or not url.database or not url.username:
        raise ModelCheckSetupError(
            "DATABASE_URL must include host, database and user for model-check setup."
        )
    fixture = load_fixture()
    if fixture["table"].get("table_name") != TABLE:
        raise ModelCheckSetupError("Model-check fixture is for a different table.")
    dataset_block, rewritten = rewrite_table_references(
        fixture["dataset"], schema=MODEL_CHECK_SCHEMA
    )

    reader_role = reader_role_for(url.database or "")
    rows = generate_rows()
    checksum = rows_checksum(rows)
    password = secrets.token_urlsafe(32)
    if not _SAFE_PASSWORD.match(password):  # pragma: no cover - urlsafe alphabet
        raise ModelCheckSetupError("Generated role password has unsafe characters.")
    encrypted = (vault or CredentialVault()).encrypt(
        MODEL_CHECK_WORKSPACE_ID, password.encode("utf-8")
    )

    conn = await asyncpg.connect(**metadata_connect_kwargs(url))
    try:
        async with conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock($1)", SETUP_LOCK_KEY)
            table_action, table_rows = await _ensure_table(conn, rows, checksum)
            await _ensure_role(conn, reader_role, password)
            await _ensure_workspace(conn)
            await _ensure_connection(conn, url, reader_role, encrypted)
            await _ensure_identity(conn)
            await _ensure_dataset(conn, dataset_block)
    finally:
        await conn.close()

    # Rotation makes the cached verdict stale. Probe the reader the product's way and
    # store the result, so the Connection shows its real state.
    verdict = await ConnectionHealthProber().probe(
        ConnectionTarget(
            host=url.host,
            port=url.port or 5432,
            database_name=url.database,
            username=reader_role,
            password=password,
        )
    )
    await connections_storage.save_health(
        MODEL_CHECK_WORKSPACE_ID, MODEL_CHECK_CONNECTION_ID, verdict
    )

    return ModelCheckSetupReport(
        table_action=table_action,
        table_rows=table_rows,
        table_checksum=checksum,
        reader_role=reader_role,
        workspace_id=str(MODEL_CHECK_WORKSPACE_ID),
        connection_id=str(MODEL_CHECK_CONNECTION_ID),
        dataset_id=str(MODEL_CHECK_DATASET_ID),
        user_id=str(MODEL_CHECK_USER_ID),
        dataset_rewritten_references=rewritten,
        connection_health=verdict.health.value,
        metadata_host=url.host,
        metadata_port=url.port or 5432,
        metadata_database=url.database,
    )


def metadata_connect_kwargs(url: URL) -> dict[str, Any]:
    """
    asyncpg connection arguments for the metadata database, without rendering the URL.
    """
    return {
        "host": url.host,
        "port": url.port or 5432,
        "user": url.username,
        "password": url.password,
        "database": url.database,
    }


async def _ensure_table(
    conn: asyncpg.Connection,
    rows: list[tuple[object, ...]],
    checksum: str,
) -> tuple[str, int]:
    rel = quoted_relation(MODEL_CHECK_SCHEMA)
    # Schema, table and column names are module constants.
    # nosemgrep
    await conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{MODEL_CHECK_SCHEMA}"')
    await conn.execute(create_table_sql(MODEL_CHECK_SCHEMA))
    # Schema, table and column names are module constants.
    # nosemgrep
    current = await conn.fetch(f"SELECT {', '.join(COLUMNS)} FROM {rel}")
    if len(current) == len(rows) and rows_checksum(current) == checksum:
        return "unchanged", len(rows)
    # Schema, table and column names are module constants.
    # nosemgrep
    await conn.execute(f"TRUNCATE {rel}")
    await conn.copy_records_to_table(
        TABLE,
        schema_name=MODEL_CHECK_SCHEMA,
        records=rows,
        columns=COLUMNS,
    )
    return "loaded", len(rows)


async def _ensure_role(
    conn: asyncpg.Connection, reader_role: str, password: str
) -> None:
    await ensure_login_role(conn, reader_role, password)
    await conn.execute(
        f'GRANT SELECT ON ALL TABLES IN SCHEMA "{MODEL_CHECK_SCHEMA}"'
        f' TO "{reader_role}"'
    )


async def ensure_login_role(
    conn: asyncpg.Connection,
    role_name: str,
    password: str,
    *,
    schema: str = MODEL_CHECK_SCHEMA,
) -> None:
    """Create a read-only login role if needed, and rotate its password.

    Shared by every provisioner of a reader role. The role is read-only by default,
    PUBLIC loses all access to ``schema``, and the role gets USAGE on ``schema`` only.
    The caller grants SELECT on the tables it may read.
    """
    role = f'"{role_name}"'
    schema_sql = f'"{schema}"'
    exists = await conn.fetchval("SELECT 1 FROM pg_roles WHERE rolname = $1", role_name)
    if not exists:
        # Role name is derived from the database name; identifiers cannot be bound.
        # nosemgrep
        await conn.execute(f"CREATE ROLE {role} LOGIN")
    # The password is URL-safe base64 (the caller checks), so a quoted literal is safe.
    await conn.execute(
        f"ALTER ROLE {role} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS "
        f"PASSWORD '{password}'"
    )
    # Role name is derived from the database name; identifiers cannot be bound.
    # nosemgrep
    await conn.execute(f"ALTER ROLE {role} SET default_transaction_read_only = on")
    # Schema is a module constant; identifiers cannot be bound.
    # nosemgrep
    await conn.execute(f"REVOKE ALL ON SCHEMA {schema_sql} FROM PUBLIC")
    # Schema is a module constant; identifiers cannot be bound.
    # nosemgrep
    await conn.execute(f"GRANT USAGE ON SCHEMA {schema_sql} TO {role}")


async def _ensure_workspace(conn: asyncpg.Connection) -> None:
    # No membership rows here: the one member added later is the internal identity.
    await conn.execute(
        """
        INSERT INTO workspaces (id, name, slug, tagging)
        VALUES ($1, $2, $3, 'internal')
        ON CONFLICT (id) DO UPDATE SET
            name = EXCLUDED.name,
            slug = EXCLUDED.slug,
            tagging = EXCLUDED.tagging
        """,
        MODEL_CHECK_WORKSPACE_ID,
        MODEL_CHECK_WORKSPACE_NAME,
        MODEL_CHECK_WORKSPACE_SLUG,
    )


async def _ensure_connection(
    conn: asyncpg.Connection,
    url: URL,
    reader_role: str,
    encrypted: Any,
) -> None:
    await conn.execute(
        """
        INSERT INTO connections (
            id, workspace_id, name, host, port, database_name, username,
            password_ciphertext, password_nonce, password_key_version, is_sample
        )
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, false)
        ON CONFLICT (id) DO UPDATE SET
            name = EXCLUDED.name,
            host = EXCLUDED.host,
            port = EXCLUDED.port,
            database_name = EXCLUDED.database_name,
            username = EXCLUDED.username,
            password_ciphertext = EXCLUDED.password_ciphertext,
            password_nonce = EXCLUDED.password_nonce,
            password_key_version = EXCLUDED.password_key_version,
            health_status = 'untested',
            health_latency_ms = NULL,
            health_checked_at = NULL,
            health_server_version = NULL,
            health_error_code = NULL,
            health_error_detail = NULL
        """,
        MODEL_CHECK_CONNECTION_ID,
        MODEL_CHECK_WORKSPACE_ID,
        MODEL_CHECK_CONNECTION_NAME,
        url.host,
        url.port or 5432,
        url.database,
        reader_role,
        encrypted.ciphertext,
        encrypted.nonce,
        encrypted.key_version,
    )


async def _ensure_identity(conn: asyncpg.Connection) -> None:
    # A PBKDF2 hash of a random secret nobody holds, so the login cannot be used.
    # Sessions for this
    # user are minted in process (identity.py), never through a password.
    unusable = hash_password(secrets.token_urlsafe(48))
    await conn.execute(
        """
        INSERT INTO users (id, email, display_name, hashed_password)
        VALUES ($1, $2, $3, $4)
        ON CONFLICT (id) DO NOTHING
        """,
        MODEL_CHECK_USER_ID,
        MODEL_CHECK_USER_EMAIL,
        MODEL_CHECK_USER_NAME,
        unusable,
    )
    await conn.execute(
        """
        INSERT INTO workspace_members (workspace_id, user_id, role)
        VALUES ($1, $2, 'member')
        ON CONFLICT (workspace_id, user_id) DO UPDATE SET role = EXCLUDED.role
        """,
        MODEL_CHECK_WORKSPACE_ID,
        MODEL_CHECK_USER_ID,
    )


@dataclass(frozen=True, slots=True)
class FixtureDatasetColumns:
    """The Dataset columns the committed fixture supplies, in the shape SQL takes."""

    profiling: str
    semantic_layer: str
    quality_score: int | None
    starter_questions: str
    schema_version: str
    latest_data_date: datetime | None
    latest_data_date_computed_at: datetime | None


def fixture_dataset_columns(block: dict[str, Any]) -> FixtureDatasetColumns:
    """Map one fixture Dataset block onto its columns. Shared by every provisioner."""
    latest = block.get("latest_data_date")
    latest_at = datetime.fromisoformat(latest) if isinstance(latest, str) else None
    return FixtureDatasetColumns(
        profiling=_json(block.get("profiling", {})),
        semantic_layer=_json(block.get("semantic_layer", {})),
        quality_score=block.get("quality_score"),
        starter_questions=_json(block.get("starter_questions") or []),
        schema_version=block.get("schema_version", "v1"),
        latest_data_date=latest_at,
        latest_data_date_computed_at=(
            datetime.now(UTC) if latest_at is not None else None
        ),
    )


async def _ensure_dataset(conn: asyncpg.Connection, block: dict[str, Any]) -> None:
    cols = fixture_dataset_columns(block)
    await conn.execute(
        """
        INSERT INTO datasets (
            id, workspace_id, connection_id, schema_name, table_name, kind,
            admin_only, is_sample, profiling, semantic_layer, quality_score,
            starter_questions, schema_version, configurator_state, soft_deleted_at,
            latest_data_date, latest_data_date_computed_at
        )
        VALUES (
            $1, $2, $3, $4, $5, 'table',
            false, false, $6::jsonb, $7::jsonb, $8,
            $9::jsonb, $10, 'ready', NULL,
            $11, $12
        )
        ON CONFLICT (id) DO UPDATE SET
            workspace_id = EXCLUDED.workspace_id,
            connection_id = EXCLUDED.connection_id,
            schema_name = EXCLUDED.schema_name,
            table_name = EXCLUDED.table_name,
            kind = EXCLUDED.kind,
            admin_only = EXCLUDED.admin_only,
            is_sample = EXCLUDED.is_sample,
            profiling = EXCLUDED.profiling,
            semantic_layer = EXCLUDED.semantic_layer,
            quality_score = EXCLUDED.quality_score,
            starter_questions = EXCLUDED.starter_questions,
            schema_version = EXCLUDED.schema_version,
            configurator_state = EXCLUDED.configurator_state,
            soft_deleted_at = NULL,
            latest_data_date = EXCLUDED.latest_data_date,
            latest_data_date_computed_at = EXCLUDED.latest_data_date_computed_at
        """,
        MODEL_CHECK_DATASET_ID,
        MODEL_CHECK_WORKSPACE_ID,
        MODEL_CHECK_CONNECTION_ID,
        MODEL_CHECK_SCHEMA,
        TABLE,
        cols.profiling,
        cols.semantic_layer,
        cols.quality_score,
        cols.starter_questions,
        cols.schema_version,
        cols.latest_data_date,
        cols.latest_data_date_computed_at,
    )
    await conn.execute(
        """
        INSERT INTO dataset_members
            (dataset_id, user_id, workspace_id, can_view, can_chat)
        VALUES ($1, $2, $3, true, true)
        ON CONFLICT (dataset_id, user_id) DO UPDATE SET
            workspace_id = EXCLUDED.workspace_id,
            can_view = true,
            can_chat = true
        """,
        MODEL_CHECK_DATASET_ID,
        MODEL_CHECK_USER_ID,
        MODEL_CHECK_WORKSPACE_ID,
    )


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, default=str)
