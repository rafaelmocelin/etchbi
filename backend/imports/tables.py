"""PostgreSQL storage for an approved snapshot, inside the metadata transaction."""

from __future__ import annotations

import secrets
import uuid
from dataclasses import dataclass

import asyncpg  # type: ignore[import-untyped]
import sqlalchemy as sa
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.schema import Connection
from backend.query.identifiers import quote_identifier, quoted_relation
from backend.shared.config import get_settings
from backend.shared.errors import ImportStorageError, ReadOnlyRoleRequired
from backend.storage.credentials import CredentialVault

from .files import FileProblem, ImportTable

_TYPES = {"text", "bigint", "numeric", "date", "timestamp", "boolean"}


def _target() -> tuple[str, int, str]:
    url = make_url(get_settings().database_url)
    if not url.host or not url.database:
        raise ImportStorageError(
            "This installation needs a database hostname for file readers."
        )
    return url.host, url.port or 5432, url.database


# Use the same effective-privilege test at provisioning and on every lease.
# A new PUBLIC grant can silently change the reach of an existing login.
_ISOLATED_READER = """
SELECT r.rolname ~ '^etchbi_file_[0-9a-f]{32}$'
    AND r.rolcanlogin
    AND NOT (r.rolsuper OR r.rolcreaterole OR r.rolcreatedb OR r.rolreplication
             OR r.rolbypassrls OR r.rolinherit)
    AND NOT EXISTS (SELECT 1 FROM pg_auth_members WHERE member = r.oid)
    AND NOT has_database_privilege(r.oid, current_database(), 'CREATE')
    AND NOT EXISTS (
        SELECT 1 FROM pg_namespace AS n
        WHERE n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
          AND has_schema_privilege(r.oid, n.oid, 'CREATE')
    )
    AND (
        SELECT count(*) = 1 AND bool_and(
            n.nspname = substr(r.rolname::text, length('etchbi_') + 1)
            AND c.relkind = 'r'
            AND has_table_privilege(r.oid, c.oid, 'SELECT')
            AND NOT has_table_privilege(r.oid, c.oid, 'DELETE,TRUNCATE,TRIGGER')
            AND NOT has_any_column_privilege(r.oid, c.oid, 'INSERT,UPDATE,REFERENCES')
        )
        FROM pg_class AS c JOIN pg_namespace AS n ON n.oid = c.relnamespace
        WHERE n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
          AND c.relkind IN ('r', 'v', 'm', 'p', 'f')
          AND has_schema_privilege(r.oid, n.oid, 'USAGE')
          AND (has_any_column_privilege(r.oid, c.oid, 'SELECT,INSERT,UPDATE,REFERENCES')
               OR has_table_privilege(r.oid, c.oid, 'DELETE,TRUNCATE,TRIGGER'))
    )
    AND NOT EXISTS (
        SELECT 1 FROM pg_proc AS p JOIN pg_namespace AS n ON n.oid = p.pronamespace
        WHERE p.prosecdef AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
          AND has_schema_privilege(r.oid, n.oid, 'USAGE')
          AND has_function_privilege(r.oid, p.oid, 'EXECUTE')
    )
FROM pg_roles AS r
WHERE r.rolname = COALESCE($1::name, current_user)
"""


async def check_reader(connection: asyncpg.Connection) -> None:
    """asyncpg runs setup after acquisition even on a warm pool."""
    if not await connection.fetchval(_ISOLATED_READER, None):
        raise ReadOnlyRoleRequired(
            "The file reader's grants changed. Ask the operator to check its access."
        )


async def driver(session: AsyncSession) -> asyncpg.Connection:
    # A SQLAlchemy statement starts the driver transaction before raw COPY.
    await session.execute(sa.text("SET LOCAL lock_timeout = '5s'"))
    raw = await (await session.connection()).get_raw_connection()
    return raw.driver_connection


@dataclass(frozen=True, slots=True)
class Table:
    dataset_id: uuid.UUID
    name: str

    @property
    def role(self) -> str:
        return "etchbi_file_" + self.dataset_id.hex

    @property
    def schema(self) -> str:
        return "file_" + self.dataset_id.hex

    @property
    def relation(self) -> str:
        return quoted_relation(self.schema, self.name)

    async def create(
        self,
        db: asyncpg.Connection,
        workspace_id: uuid.UUID,
        name: str,
        table: ImportTable,
    ) -> Connection:
        host, port, database = _target()
        password = secrets.token_urlsafe(36)
        encrypted = CredentialVault().encrypt(workspace_id, password.encode())
        role = quote_identifier(self.role)
        schema = quote_identifier(self.schema)
        if any(c.data_type not in _TYPES for c in table.columns):
            raise FileProblem("This table contains an unsupported column type.")
        fields = ", ".join(
            f"{quote_identifier(c.name)} {c.data_type}" for c in table.columns
        )
        # CREATE ROLE cannot bind a password. Keep the server-generated URL-safe
        # token in its own statement. The role name comes from the Dataset UUID.
        # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query, asyncpg-sqli
        await db.execute(f"CREATE ROLE {role} LOGIN NOINHERIT PASSWORD '{password}'")
        # One round trip for the fixed DDL. Every identifier is quoted, types
        # come from _TYPES and all cell values go through binary COPY below.
        await db.execute(
            f"ALTER ROLE {role} SET default_transaction_read_only = on; "
            f"ALTER ROLE {role} SET search_path = {schema}, pg_catalog; "
            f"CREATE SCHEMA {schema}; "
            f"REVOKE ALL ON SCHEMA {schema} FROM PUBLIC; "
            f"CREATE TABLE {self.relation} ({fields}); "
            f"REVOKE ALL ON TABLE {self.relation} FROM PUBLIC; "
            f"GRANT CONNECT ON DATABASE {quote_identifier(database)} TO {role}; "
            f"GRANT USAGE ON SCHEMA {schema} TO {role}; "
            f"GRANT SELECT ON TABLE {self.relation} TO {role}"
        )
        if not await db.fetchval(_ISOLATED_READER, self.role):
            raise ImportStorageError(
                "This installation grants broad database access to new readers. "
                "An operator must isolate file readers before importing."
            )
        await self.load(db, table)
        return Connection(
            id=uuid.uuid4(),
            workspace_id=workspace_id,
            engine="file",
            tls=False,
            name=name,
            host=host,
            port=port,
            database_name=database,
            username=self.role,
            password_ciphertext=encrypted.ciphertext,
            password_nonce=encrypted.nonce,
            password_key_version=encrypted.key_version,
        )

    async def load(self, db: asyncpg.Connection, table: ImportTable) -> None:
        await db.copy_records_to_table(
            self.name,
            schema_name=self.schema,
            columns=[c.name for c in table.columns],
            records=table.rows,
            timeout=30,
        )
        # The schema and table are separately quoted identifiers.
        # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query, asyncpg-sqli
        await db.execute(f"ANALYZE {self.relation}")

    async def drop(self, db: asyncpg.Connection) -> None:
        # No CASCADE. Unexpected objects or grants abort removal and roll back.
        role = quote_identifier(self.role)
        database = quote_identifier(await db.fetchval("SELECT current_database()"))
        # Only quoted identifiers from the locked Dataset and current database.
        await db.execute(
            f"DROP TABLE {self.relation}; "
            f"DROP SCHEMA {quote_identifier(self.schema)}; "
            f"REVOKE CONNECT ON DATABASE {database} FROM {role}; "
            f"DROP ROLE {role}"
        )
