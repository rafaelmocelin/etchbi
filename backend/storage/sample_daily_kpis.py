"""C-4/C-6: sample `daily_kpis` data and a prebuilt Report for a workspace.

`model-check setup` loads the synthetic `gold.daily_kpis` table into schema
`etchbi_model_check` on the metadata database. This module gives a workspace that
same table as an ordinary Dataset, so a fresh install has data to chat with, and
Reports can be built on it. The Dataset is not `is_sample`, because `is_sample`
blocks Reports.

Per metadata database it keeps one read-only login role,
`etchbi_sample_reader_<digest>`: LOGIN, USAGE on the schema, SELECT on the table
only. Every run rotates its password. The role is shared by every workspace of the
database, so each run rewrites the encrypted password on every existing sample
Connection in the same transaction, each under its own workspace key.

Per workspace it creates a Connection named "Sample data" and a ready Dataset,
both with uuid5-derived ids, followed by a sample Report and Conversation. Re-running
rotates the password and fills in missing samples, but never overwrites a Dataset
or sample an admin has since edited. Admins see every Dataset in
the workspace without a grant (`list_viewable_for_user`), so no `dataset_members`
rows are written.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import uuid
from dataclasses import dataclass

import asyncpg  # type: ignore[import-untyped]
from sqlalchemy.engine import make_url

from backend.evaluation.model_check.data import TABLE, quoted_relation
from backend.evaluation.model_check.fixture import (
    load_fixture,
    rewrite_table_references,
)
from backend.evaluation.model_check.ids import MODEL_CHECK_SCHEMA
from backend.evaluation.model_check.setup import (
    ensure_login_role,
    fixture_dataset_columns,
    metadata_connect_kwargs,
    setup_model_check,
)
from backend.query.connection_health import ConnectionHealthProber
from backend.query.connection_validator import ConnectionTarget
from backend.shared.config import get_settings
from backend.shared.errors import SampleDataError
from backend.storage import connections as connections_storage
from backend.storage.credentials import CredentialVault
from backend.storage.sample_conversation import provision_sample_conversation
from backend.storage.sample_ids import daily_kpis_connection_id, daily_kpis_dataset_id
from backend.storage.sample_report import provision_sample_report

SAMPLE_CONNECTION_NAME = "Sample data"
SAMPLE_ROLE_PREFIX = "etchbi_sample_reader"
#: Serialises provisioning runs. Distinct from the ops lock (120167), the model-check
#: setup lock (120168) and the sample e-commerce lock (220167).
SAMPLE_LOCK_KEY = 120170
_SAFE_PASSWORD = re.compile(r"^[A-Za-z0-9_-]+$")


def sample_reader_role_for(database_name: str) -> str:
    """The sample reader role for one metadata database.

    Roles are cluster-wide, so each database gets its own role, as the model-check
    reader does. Rotating one database's sample password never breaks another's.
    """
    digest = hashlib.sha256(database_name.encode("utf-8")).hexdigest()[:10]
    return f"{SAMPLE_ROLE_PREFIX}_{digest}"


# Password, host and port change on every run. The name is set once, so an admin's
# rename survives a rotation. Health is reset because the verdict described the old
# password.
_UPSERT_CONNECTION_SQL = """
    INSERT INTO connections (
        id, workspace_id, name, host, port, database_name, username,
        password_ciphertext, password_nonce, password_key_version, is_sample
    )
    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, false)
    ON CONFLICT (id) DO UPDATE SET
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
"""

# DO NOTHING on any conflict: an existing Dataset (possibly admin-edited, or
# soft-deleted by an admin) is never overwritten. RETURNING id is empty exactly when
# it was kept.
_INSERT_DATASET_SQL = """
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
    ON CONFLICT DO NOTHING
    RETURNING id
"""


@dataclass(frozen=True, slots=True)
class SampleProvisionReport:
    table_action: str  # "present", or "set_up" when model-check setup had to run first
    reader_role: str
    workspace_id: str
    connection_id: str
    connection_action: str  # "created" or "updated"
    dataset_id: str
    dataset_action: str  # "created", or "kept" when a Dataset already exists
    connections_rewritten: int  # every sample Connection on this database, rotated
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
            },
            "reader_role": self.reader_role,
            "workspace_id": self.workspace_id,
            "connection": {
                "id": self.connection_id,
                "action": self.connection_action,
                "health": self.connection_health,
            },
            "dataset": {
                "id": self.dataset_id,
                "action": self.dataset_action,
                "rewritten_references": self.dataset_rewritten_references,
            },
            "connections_rewritten": self.connections_rewritten,
            "metadata_connection": {
                "host": self.metadata_host,
                "port": self.metadata_port,
                "database": self.metadata_database,
            },
        }


async def provision_sample_daily_kpis(
    workspace_id: uuid.UUID,
    *,
    database_url: str | None = None,
    vault: CredentialVault | None = None,
) -> SampleProvisionReport:
    """Create or refresh the sample Connection and Dataset for one workspace.

    Also rotates the reader password and rewrites every other sample Connection on the
    same database. Safe to call repeatedly.
    """
    raw_url = database_url or get_settings().database_url
    url = make_url(raw_url)
    if not url.host or not url.database or not url.username:
        raise SampleDataError(
            "DATABASE_URL must include host, database and user for sample data."
        )
    fixture = load_fixture()
    if fixture["table"].get("table_name") != TABLE:
        raise SampleDataError("Model-check fixture is for a different table.")
    dataset_block, rewritten = rewrite_table_references(
        fixture["dataset"], schema=MODEL_CHECK_SCHEMA
    )
    columns = fixture_dataset_columns(dataset_block)
    vault = vault or CredentialVault()
    role = sample_reader_role_for(url.database)
    port = url.port or 5432

    table_action = "present"
    conn = await asyncpg.connect(**metadata_connect_kwargs(url))
    try:
        present = await conn.fetchval(
            "SELECT to_regclass($1) IS NOT NULL", quoted_relation(MODEL_CHECK_SCHEMA)
        )
    finally:
        await conn.close()
    if not present:
        # The table is loaded by model-check setup, which also owns the system workspace
        # the table is hidden in. Run it rather than fail: an operator who reaches this
        # command has no other way to get the data this Dataset reads.
        await setup_model_check(database_url=raw_url, vault=vault)
        table_action = "set_up"

    password = secrets.token_urlsafe(32)
    if not _SAFE_PASSWORD.match(password):  # pragma: no cover - urlsafe alphabet
        raise SampleDataError("Generated reader password has unsafe characters.")

    conn = await asyncpg.connect(**metadata_connect_kwargs(url))
    try:
        async with conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock($1)", SAMPLE_LOCK_KEY)
            workspace_found = await conn.fetchval(
                "SELECT 1 FROM workspaces WHERE id = $1", workspace_id
            )
            if workspace_found is None:
                raise SampleDataError(f"Workspace {workspace_id} does not exist.")

            await ensure_login_role(conn, role, password)
            # Schema is a constant; the role name is derived from the database name.
            # nosemgrep
            await conn.execute(
                f'GRANT SELECT ON {quoted_relation(MODEL_CHECK_SCHEMA)} TO "{role}"'
            )

            # Every sample Connection on this database uses this role. A Connection
            # counts as a sample one when its id is the derived id for its own
            # workspace, so a renamed Connection is still rotated.
            existing = await conn.fetch(
                "SELECT id, workspace_id FROM connections"
                " WHERE username = $1 AND database_name = $2",
                role,
                url.database,
            )
            sample_workspaces = {
                row["workspace_id"]
                for row in existing
                if row["id"] == daily_kpis_connection_id(row["workspace_id"])
            }
            connection_action = (
                "updated" if workspace_id in sample_workspaces else "created"
            )
            targets = sample_workspaces | {workspace_id}

            for target_ws in sorted(targets, key=str):
                encrypted = vault.encrypt(target_ws, password.encode("utf-8"))
                await conn.execute(
                    _UPSERT_CONNECTION_SQL,
                    daily_kpis_connection_id(target_ws),
                    target_ws,
                    SAMPLE_CONNECTION_NAME,
                    url.host,
                    port,
                    url.database,
                    role,
                    encrypted.ciphertext,
                    encrypted.nonce,
                    encrypted.key_version,
                )

            inserted = await conn.fetchval(
                _INSERT_DATASET_SQL,
                daily_kpis_dataset_id(workspace_id),
                workspace_id,
                daily_kpis_connection_id(workspace_id),
                MODEL_CHECK_SCHEMA,
                TABLE,
                columns.profiling,
                columns.semantic_layer,
                columns.quality_score,
                columns.starter_questions,
                columns.schema_version,
                columns.latest_data_date,
                columns.latest_data_date_computed_at,
            )
    finally:
        await conn.close()

    # Rotation makes every cached verdict stale. Probe the reader the product's way
    # once, then store the same verdict on each sample Connection.
    verdict = await ConnectionHealthProber().probe(
        ConnectionTarget(
            host=url.host,
            port=port,
            database_name=url.database,
            username=role,
            password=password,
        )
    )
    for target_ws in sorted(targets, key=str):
        await connections_storage.save_health(
            target_ws, daily_kpis_connection_id(target_ws), verdict
        )

    await provision_sample_report(
        workspace_id, daily_kpis_dataset_id(workspace_id), database_url=raw_url
    )
    await provision_sample_conversation(
        workspace_id, daily_kpis_dataset_id(workspace_id), database_url=raw_url
    )

    return SampleProvisionReport(
        table_action=table_action,
        reader_role=role,
        workspace_id=str(workspace_id),
        connection_id=str(daily_kpis_connection_id(workspace_id)),
        connection_action=connection_action,
        dataset_id=str(daily_kpis_dataset_id(workspace_id)),
        dataset_action="created" if inserted is not None else "kept",
        connections_rewritten=len(targets),
        dataset_rewritten_references=rewritten,
        connection_health=verdict.health.value,
        metadata_host=url.host,
        metadata_port=port,
        metadata_database=url.database,
    )
