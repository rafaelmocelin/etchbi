"""Sample-mode provisioning (PRD story 22 / slice 18).

Provisions a connection to the hosted sample e-commerce Postgres plus one
preconfigured Dataset (``public.orders``) with a pre-written semantic layer,
so an evaluating admin can chat immediately without running the Configurator.

Sample Datasets are evaluation-only: ``is_sample=True`` blocks pins and
dashboards at the storage layer. Provisioning is idempotent — ids are
uuid5-derived from the workspace id, and inserts use ON CONFLICT DO NOTHING.
"""

from __future__ import annotations

import uuid

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert

from backend.models.schema import connections_table, datasets_table
from backend.semantic.fixtures.sample_dataset import SAMPLE_ORDERS_FIXTURE
from backend.shared.config import get_settings
from backend.shared.db import metadata_session
from backend.storage.credentials import CredentialVault

SAMPLE_CONNECTION_NAME = "Sample e-commerce"
_SAMPLE_NAMESPACE = uuid.UUID("9b1deb4d-3b7d-4bad-9bdd-2b0d7b3dcb6d")
_SAMPLE_ADVISORY_LOCK_KEY = 220167


def sample_connection_id(workspace_id: uuid.UUID) -> uuid.UUID:
    return uuid.uuid5(_SAMPLE_NAMESPACE, f"sample-connection:{workspace_id}")


def sample_dataset_id(workspace_id: uuid.UUID) -> uuid.UUID:
    return uuid.uuid5(_SAMPLE_NAMESPACE, f"sample-dataset:{workspace_id}")


async def provision_sample_dataset(
    workspace_id: uuid.UUID,
    *,
    vault: CredentialVault | None = None,
) -> uuid.UUID:
    """Provision the sample connection + Dataset for a workspace.

    Returns the sample Dataset id. Safe to call repeatedly.
    """
    settings = get_settings()
    connection_id = sample_connection_id(workspace_id)
    dataset_id = sample_dataset_id(workspace_id)

    encrypted = (vault or CredentialVault()).encrypt(
        workspace_id,
        settings.etchbi_sample_db_password.encode("utf-8"),
    )

    async with metadata_session() as session:
        await session.execute(
            sa.text("SELECT pg_advisory_xact_lock(:lock_key)"),
            {"lock_key": _SAMPLE_ADVISORY_LOCK_KEY},
        )
        await session.execute(
            pg_insert(connections_table)
            .values(
                id=connection_id,
                workspace_id=workspace_id,
                name=SAMPLE_CONNECTION_NAME,
                host=settings.etchbi_sample_db_host,
                port=settings.etchbi_sample_db_port,
                database_name=settings.etchbi_sample_db_name,
                username=settings.etchbi_sample_db_username,
                password_ciphertext=encrypted.ciphertext,
                password_nonce=encrypted.nonce,
                password_key_version=encrypted.key_version,
                is_sample=True,
            )
            .on_conflict_do_nothing(index_elements=[connections_table.c.id])
        )
        await session.execute(
            pg_insert(datasets_table)
            .values(
                id=dataset_id,
                workspace_id=workspace_id,
                connection_id=connection_id,
                schema_name=SAMPLE_ORDERS_FIXTURE.schema_name,
                table_name=SAMPLE_ORDERS_FIXTURE.table_name,
                kind="table",
                admin_only=False,
                is_sample=True,
                semantic_layer=SAMPLE_ORDERS_FIXTURE.semantic_layer,
                quality_score=SAMPLE_ORDERS_FIXTURE.quality_score,
                starter_questions=SAMPLE_ORDERS_FIXTURE.starter_questions,
                configurator_state="ready",
            )
            .on_conflict_do_nothing(index_elements=[datasets_table.c.id])
        )
        await session.commit()

    return dataset_id
