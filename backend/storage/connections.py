from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models import Connection
from backend.models.schema import (
    JobState,
    audit_log_entries_table,
    connections_table,
    conversations_table,
    dashboards_table,
    datasets_table,
    jobs_table,
    pins_table,
    query_executions_table,
)
from backend.query.adapters.registry import TlsMode, resolve_tls
from backend.query.connection_activity import AuditEvent
from backend.query.connection_health import ConnectionHealthStatus, HealthVerdict
from backend.query.connection_validator import ConnectionEngine, ValidationStatus
from backend.shared.db import metadata_session
from backend.shared.errors import (
    ConnectionChanged,
    ConnectionValidationFailed,
    CredentialDecryptionFailed,
    PermissionDenied,
)
from backend.storage import connection_probes
from backend.storage.credentials import CredentialVault, EncryptedBlob


@dataclass(frozen=True, slots=True)
class ConnectionDraft:
    name: str
    host: str
    port: int
    database_name: str
    username: str
    password: str = field(repr=False)
    engine: str = "postgresql"
    tls: bool | None = None
    tls_mode: TlsMode | None = None
    tls_ca_pem: str | None = field(default=None, repr=False)


class Unchanged(Enum):
    CA = "unchanged"


@dataclass(frozen=True, slots=True)
class ConnectionCredentialUpdate:
    """Every field optional — only the ones a PATCH actually sends are set."""

    name: str | None = None
    host: str | None = None
    port: int | None = None
    database_name: str | None = None
    username: str | None = None
    password: str | None = field(default=None, repr=False)
    tls: bool | None = None
    tls_mode: TlsMode | None = None
    tls_ca_pem: str | None | Unchanged = field(default=Unchanged.CA, repr=False)

    def resolve_policy(
        self, engine: str, current_mode: TlsMode, current_ca: str | None
    ) -> tuple[TlsMode, str | None]:
        mode = self.tls_mode
        if mode is None and self.tls is None:
            mode = current_mode
        ca = self.tls_ca_pem
        if ca is Unchanged.CA:
            ca = (
                current_ca
                if resolve_tls(engine, self.tls, mode)[0] == "verify_identity"
                else None
            )
        return resolve_tls(engine, self.tls, mode, ca)


@dataclass(frozen=True, slots=True)
class StoredConnection:
    id: uuid.UUID
    workspace_id: uuid.UUID
    name: str
    host: str
    port: int
    database_name: str
    username: str
    is_sample: bool
    health_status: str
    health_latency_ms: int | None
    health_checked_at: datetime | None
    health_server_version: str | None
    health_error_code: str | None
    health_error_detail: str | None
    created_at: datetime
    engine: ConnectionEngine = "postgresql"
    tls: bool = False
    tls_mode: TlsMode | None = None
    tls_ca_pem: str | None = field(default=None, repr=False)
    credential_revision: bytes = field(default=b"", repr=False, compare=False)


@dataclass(frozen=True, slots=True)
class ConnectionUsageStats:
    """How much a connection is actually used, for the connections list.

    ``last_query_at`` is the most recent ``query_executions`` row across all
    of the connection's live (non-soft-deleted) Datasets — the actual moment
    something last queried through this connection, not merely when a
    conversation was opened.
    """

    dataset_count: int
    dashboard_count: int
    last_query_at: datetime | None


EMPTY_CONNECTION_USAGE_STATS = ConnectionUsageStats(
    dataset_count=0,
    dashboard_count=0,
    last_query_at=None,
)


@dataclass(frozen=True, slots=True)
class StoredConnectionSecret:
    id: uuid.UUID
    workspace_id: uuid.UUID
    name: str
    host: str
    port: int
    database_name: str
    username: str
    password: str = field(repr=False)
    created_at: datetime
    engine: ConnectionEngine = "postgresql"
    tls: bool = False
    tls_mode: TlsMode | None = None
    tls_ca_pem: str | None = field(default=None, repr=False)
    credential_revision: bytes = field(default=b"", repr=False, compare=False)


async def create(
    workspace_id: uuid.UUID,
    draft: ConnectionDraft,
    *,
    vault: CredentialVault | None = None,
) -> StoredConnection:
    mode, ca = resolve_tls(draft.engine, draft.tls, draft.tls_mode, draft.tls_ca_pem)

    resolved_vault = vault or CredentialVault()
    encrypted = resolved_vault.encrypt(workspace_id, draft.password.encode("utf-8"))
    model = Connection(
        workspace_id=workspace_id,
        name=draft.name,
        host=draft.host,
        port=draft.port,
        database_name=draft.database_name,
        username=draft.username,
        engine=draft.engine,
        tls=mode == "verify_identity",
        tls_mode=mode,
        tls_ca_pem=ca,
        password_ciphertext=encrypted.ciphertext,
        password_nonce=encrypted.nonce,
        password_key_version=encrypted.key_version,
    )

    async with metadata_session() as session:
        session.add(model)
        await session.commit()
        await session.refresh(model)

    return _to_stored_connection(model)


async def get(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    *,
    vault: CredentialVault | None = None,
) -> StoredConnectionSecret | None:
    async with metadata_session() as session:
        row = await session.execute(
            sa.select(Connection).where(
                connections_table.c.workspace_id == workspace_id,
                connections_table.c.id == connection_id,
            )
        )
        model = row.scalar_one_or_none()

    if model is None:
        return None

    resolved_vault = vault or CredentialVault()
    blob = EncryptedBlob(
        ciphertext=model.password_ciphertext,
        nonce=model.password_nonce,
        key_version=model.password_key_version,
    )
    try:
        password = resolved_vault.decrypt(workspace_id, blob).decode("utf-8")
    except Exception as exc:  # noqa: BLE001 — any decode failure is the same fault
        # A wrong/rotated master key raises InvalidTag; a blob written by
        # something other than the vault raises a ValueError about nonce length.
        # Both mean the same thing to every caller, and neither is a customer
        # database failure — leaving them untyped recorded "Customer database
        # query failed" for a secret we could not read.
        raise CredentialDecryptionFailed(
            f"Stored credentials for connection {connection_id} could not be "
            "decrypted. The encryption key may have changed since they were saved."
        ) from exc

    return StoredConnectionSecret(
        id=model.id,
        workspace_id=model.workspace_id,
        name=model.name,
        host=model.host,
        port=model.port,
        database_name=model.database_name,
        username=model.username,
        password=password,
        created_at=model.created_at,
        engine=model.engine,
        tls=model.tls,
        tls_mode=model.tls_mode,
        tls_ca_pem=model.tls_ca_pem,
        credential_revision=model.password_nonce,
    )


async def dataset_database(
    workspace_id: uuid.UUID, connection_id: uuid.UUID, dataset_id: uuid.UUID
) -> str | None:
    """The StarRocks database of this Dataset, independent of the login default."""
    d = datasets_table.c
    async with metadata_session() as session:
        return await session.scalar(
            sa.select(d.schema_name).where(
                d.workspace_id == workspace_id,
                d.connection_id == connection_id,
                d.id == dataset_id,
                d.soft_deleted_at.is_(None),
            )
        )


async def get_public(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
) -> StoredConnection | None:
    """Like ``get``, but never touches the credential vault.

    For read paths that only need the public fields — health, usage, the
    PATCH response after a rotation — so a probe/rotation flow that already
    holds the decrypted secret doesn't need to decrypt it a second time just
    to render a response.
    """
    async with metadata_session() as session:
        row = await session.execute(
            sa.select(Connection).where(
                connections_table.c.workspace_id == workspace_id,
                connections_table.c.id == connection_id,
            )
        )
        model = row.scalar_one_or_none()

    if model is None:
        return None

    return _to_stored_connection(model)


async def _lock_connection(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    expected_revision: bytes | None,
) -> Connection | None:
    # Every target change encrypts a supplied password with a fresh nonce.
    # Compare that revision under the row lock, after all network I/O is over.
    model = await session.scalar(
        sa.select(Connection)
        .where(
            connections_table.c.workspace_id == workspace_id,
            connections_table.c.id == connection_id,
        )
        .with_for_update()
    )
    if model is not None and expected_revision is not None:
        if model.password_nonce != expected_revision:
            raise ConnectionChanged(
                "The connection changed during the test. Reload it and try again."
            )
    return model


async def _store_verdict(
    session: AsyncSession, model: Connection, verdict: HealthVerdict
) -> None:
    checked_at = datetime.now(UTC)
    model.health_status = verdict.health.value
    model.health_latency_ms = verdict.latency_ms
    model.health_checked_at = checked_at
    model.health_server_version = verdict.server_version
    model.health_error_code = verdict.error_code
    model.health_error_detail = verdict.error_detail
    await connection_probes.record_in(
        session, model.workspace_id, model.id, verdict, now=checked_at
    )


async def update_credentials(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    update: ConnectionCredentialUpdate,
    *,
    vault: CredentialVault | None = None,
    expected_revision: bytes | None = None,
    verdict: HealthVerdict | None = None,
) -> StoredConnection | None:
    """Commit a rotation, its health and probe history as one metadata write."""
    async with metadata_session() as session:
        model = await _lock_connection(
            session, workspace_id, connection_id, expected_revision
        )
        if model is None:
            return None
        if model.engine == "file":
            raise PermissionDenied(
                "File connections are managed through their Dataset."
            )
        if update.password is None and (
            update.tls_ca_pem is not Unchanged.CA
            or any(
                field is not None
                for field in (
                    update.host,
                    update.port,
                    update.database_name,
                    update.username,
                    update.tls,
                    update.tls_mode,
                )
            )
        ):
            raise ConnectionValidationFailed(
                "Enter the password to change database credentials."
            )

        if update.name is not None:
            model.name = update.name
        if update.host is not None:
            model.host = update.host
        if update.port is not None:
            model.port = update.port
        if update.database_name is not None:
            model.database_name = update.database_name
        if update.username is not None:
            model.username = update.username
        if update.password is not None:
            model.tls_mode, model.tls_ca_pem = update.resolve_policy(
                model.engine, model.tls_mode, model.tls_ca_pem
            )
            model.tls = model.tls_mode == "verify_identity"
            resolved_vault = vault or CredentialVault()
            encrypted = resolved_vault.encrypt(
                workspace_id, update.password.encode("utf-8")
            )
            model.password_ciphertext = encrypted.ciphertext
            model.password_nonce = encrypted.nonce
            model.password_key_version = encrypted.key_version

        if verdict is not None:
            await _store_verdict(session, model, verdict)
        await session.commit()
        return _to_stored_connection(model)


async def save_health(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    verdict: HealthVerdict,
    *,
    expected_revision: bytes | None = None,
) -> bool:
    """Store a probe only if it still describes the saved target."""
    async with metadata_session() as session:
        model = await _lock_connection(
            session, workspace_id, connection_id, expected_revision
        )
        if model is None:
            return False
        await _store_verdict(session, model, verdict)
        await session.commit()
        return True


async def list_usage_stats(
    connection_ids: Sequence[uuid.UUID],
) -> dict[uuid.UUID, ConnectionUsageStats]:
    """Batch per-connection usage stats for the whole id list.

    Exactly three grouped aggregates run regardless of how many ids are
    passed — never one query per connection. Every requested id gets an
    entry (zeros / ``None`` when there is nothing), so callers never need a
    fallback default. Soft-deleted Datasets and dashboards are invisible.

    ``dashboard_count`` is distinct dashboards whose Dataset sits on this
    connection. ``last_query_at`` is ``max(query_executions.started_at)``
    across the connection's Datasets — the actual moment something last
    queried through it.
    """
    unique_ids = list(dict.fromkeys(connection_ids))
    if not unique_ids:
        return {}

    dataset_counts: dict[uuid.UUID, int] = {}
    dashboard_counts: dict[uuid.UUID, int] = {}
    last_query_at: dict[uuid.UUID, datetime] = {}

    async with metadata_session() as session:
        dataset_rows = await session.execute(
            sa.select(
                datasets_table.c.connection_id,
                sa.func.count().label("dataset_count"),
            )
            .where(
                datasets_table.c.connection_id.in_(unique_ids),
                datasets_table.c.soft_deleted_at.is_(None),
            )
            .group_by(datasets_table.c.connection_id)
        )
        for dataset_row in dataset_rows:
            dataset_counts[dataset_row.connection_id] = int(dataset_row.dataset_count)

        dashboard_rows = await session.execute(
            sa.select(
                datasets_table.c.connection_id,
                sa.func.count(sa.func.distinct(dashboards_table.c.id)).label(
                    "dashboard_count"
                ),
            )
            .select_from(
                dashboards_table.join(
                    datasets_table,
                    dashboards_table.c.dataset_id == datasets_table.c.id,
                )
            )
            .where(
                datasets_table.c.connection_id.in_(unique_ids),
                dashboards_table.c.soft_deleted_at.is_(None),
                datasets_table.c.soft_deleted_at.is_(None),
            )
            .group_by(datasets_table.c.connection_id)
        )
        for dashboard_row in dashboard_rows:
            dashboard_counts[dashboard_row.connection_id] = int(
                dashboard_row.dashboard_count
            )

        activity_rows = await session.execute(
            sa.select(
                datasets_table.c.connection_id,
                sa.func.max(query_executions_table.c.started_at).label("last_query_at"),
            )
            .select_from(
                query_executions_table.join(
                    datasets_table,
                    query_executions_table.c.dataset_id == datasets_table.c.id,
                )
            )
            .where(datasets_table.c.connection_id.in_(unique_ids))
            .group_by(datasets_table.c.connection_id)
        )
        for activity_row in activity_rows:
            if activity_row.last_query_at is not None:
                last_query_at[activity_row.connection_id] = activity_row.last_query_at

    return {
        connection_id: ConnectionUsageStats(
            dataset_count=dataset_counts.get(connection_id, 0),
            dashboard_count=dashboard_counts.get(connection_id, 0),
            last_query_at=last_query_at.get(connection_id),
        )
        for connection_id in unique_ids
    }


@dataclass(frozen=True, slots=True)
class ConnectionDatasetRow:
    """One dataset's detail row for the connection detail page.

    ``semantic_layer``/``drift_summary`` are handed back raw (dicts, as
    stored) — the route derives ``has_semantic_layer``/
    ``described_column_count``/``drift_column_count`` through the pure
    helpers in ``semantic.schema`` rather than this storage layer owning
    that judgment.
    """

    id: uuid.UUID
    schema_name: str
    table_name: str
    kind: str
    admin_only: bool
    semantic_layer: dict[str, object]
    row_estimate: int | None
    drift_summary: dict[str, object] | None
    drift_detected_at: datetime | None
    dashboard_count: int
    pin_count: int
    failed_pin_count: int
    last_refreshed_at: datetime | None


async def list_dataset_rows_for_connection(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
) -> list[ConnectionDatasetRow]:
    """Batched per-dataset rows for one connection's detail page.

    Exactly three queries regardless of dataset count: the dataset rows
    themselves, then grouped aggregates for dashboards and pins — the same
    batched-aggregate shape as ``list_usage_stats``, never one query per
    dataset. Soft-deleted datasets/dashboards/pins are invisible. Never
    touches the customer database — every field here is EtchBI's own
    metadata, so this works even while the connection is unreachable.
    """
    async with metadata_session() as session:
        dataset_rows = list(
            await session.execute(
                sa.select(
                    datasets_table.c.id,
                    datasets_table.c.schema_name,
                    datasets_table.c.table_name,
                    datasets_table.c.kind,
                    datasets_table.c.admin_only,
                    datasets_table.c.semantic_layer,
                    datasets_table.c.profiling,
                    datasets_table.c.drift_summary,
                    datasets_table.c.drift_detected_at,
                )
                .where(
                    datasets_table.c.workspace_id == workspace_id,
                    datasets_table.c.connection_id == connection_id,
                    datasets_table.c.soft_deleted_at.is_(None),
                )
                .order_by(datasets_table.c.schema_name, datasets_table.c.table_name)
            )
        )
        dataset_ids = [row.id for row in dataset_rows]

        dashboard_counts: dict[uuid.UUID, int] = {}
        pin_counts: dict[uuid.UUID, int] = {}
        failed_pin_counts: dict[uuid.UUID, int] = {}
        last_refreshed_at: dict[uuid.UUID, datetime] = {}

        if dataset_ids:
            dashboard_rows = await session.execute(
                sa.select(
                    dashboards_table.c.dataset_id,
                    sa.func.count().label("dashboard_count"),
                )
                .where(
                    dashboards_table.c.dataset_id.in_(dataset_ids),
                    dashboards_table.c.soft_deleted_at.is_(None),
                )
                .group_by(dashboards_table.c.dataset_id)
            )
            for dashboard_row in dashboard_rows:
                dashboard_counts[dashboard_row.dataset_id] = int(
                    dashboard_row.dashboard_count
                )

            pin_rows = await session.execute(
                sa.select(
                    pins_table.c.dataset_id,
                    sa.func.count().label("pin_count"),
                    sa.func.sum(
                        sa.case(
                            (pins_table.c.last_refresh_error.is_not(None), 1),
                            else_=0,
                        )
                    ).label("failed_pin_count"),
                    sa.func.max(pins_table.c.last_refreshed_at).label(
                        "last_refreshed_at"
                    ),
                )
                .where(
                    pins_table.c.dataset_id.in_(dataset_ids),
                    pins_table.c.soft_deleted_at.is_(None),
                )
                .group_by(pins_table.c.dataset_id)
            )
            for pin_row in pin_rows:
                pin_counts[pin_row.dataset_id] = int(pin_row.pin_count)
                failed_pin_counts[pin_row.dataset_id] = int(
                    pin_row.failed_pin_count or 0
                )
                if pin_row.last_refreshed_at is not None:
                    last_refreshed_at[pin_row.dataset_id] = pin_row.last_refreshed_at

    return [
        ConnectionDatasetRow(
            id=row.id,
            schema_name=row.schema_name,
            table_name=row.table_name,
            kind=row.kind,
            admin_only=row.admin_only,
            semantic_layer=dict(row.semantic_layer or {}),
            row_estimate=_row_estimate(row.profiling),
            drift_summary=dict(row.drift_summary) if row.drift_summary else None,
            drift_detected_at=row.drift_detected_at,
            dashboard_count=dashboard_counts.get(row.id, 0),
            pin_count=pin_counts.get(row.id, 0),
            failed_pin_count=failed_pin_counts.get(row.id, 0),
            last_refreshed_at=last_refreshed_at.get(row.id),
        )
        for row in dataset_rows
    ]


def _row_estimate(profiling: dict[str, object] | None) -> int | None:
    """``None`` when the dataset was never profiled, or Postgres has no
    statistics for it (``row_count`` at rest is 0 in both cases) — the
    connection detail page renders that as "not analyzed", not a literal 0.
    """
    if not isinstance(profiling, dict):
        return None
    row_count = profiling.get("row_count")
    if not isinstance(row_count, int) or row_count == 0:
        return None
    return row_count


async def list_audit_events_for_connection(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    *,
    limit: int = 50,
) -> list[AuditEvent]:
    """The connection's own audit trail — ``connection.created``,
    ``connection.credentials_rotated``, etc. — newest first, for
    ``query.connection_activity.build_activity`` to merge with probe
    transitions.
    """
    async with metadata_session() as session:
        rows = await session.execute(
            sa.select(
                audit_log_entries_table.c.event_type,
                audit_log_entries_table.c.created_at,
                audit_log_entries_table.c.payload,
            )
            .where(
                audit_log_entries_table.c.workspace_id == workspace_id,
                audit_log_entries_table.c.target_type == "connection",
                audit_log_entries_table.c.target_id == str(connection_id),
            )
            .order_by(audit_log_entries_table.c.created_at.desc())
            .limit(limit)
        )
        return [
            AuditEvent(
                event_type=row.event_type,
                at=row.created_at,
                payload=dict(row.payload or {}),
            )
            for row in rows
        ]


# Job states that still represent live/queued work — a job in one of these
# states is a real dependent (it will be orphaned, not cascade-deleted, if
# the Connection goes away, because `jobs` carries no FK to Connection or
# Dataset at all). Terminal states (done/failed/cancelled) are history, not
# a reason to block removal.
_ACTIVE_JOB_STATES = (JobState.PENDING.value, JobState.CLAIMED.value)


@dataclass(frozen=True, slots=True)
class ConnectionRemovalImpact:
    """Exact counts of what a hard delete of this Connection destroys or
    orphans today, computed live from storage — never a hand-maintained
    list that can drift from the real ``ON DELETE`` behavior declared in
    ``models/schema.py``.

    ``dataset_count``/``conversation_count``/``pin_count``/``dashboard_count``
    are rows genuinely removed by cascade: ``datasets.connection_id`` is
    ``ON DELETE CASCADE`` from ``connections``, and
    ``conversations.dataset_id`` / ``pins.dataset_id`` / ``dashboards.dataset_id``
    are each ``ON DELETE CASCADE`` from ``datasets`` in turn — so deleting the
    Connection row deletes every Dataset under it, which deletes every
    Conversation, Pin, and Dashboard under those Datasets, transitively.

    ``active_job_count`` is different in kind: the ``jobs`` table has no
    foreign key to Connection, Dataset, or Pin at all (job targets live only
    in a JSONB payload), so cascade never touches it. A queued/claimed job
    referencing one of this Connection's Datasets or Pins would simply be
    orphaned — its target silently gone — which is exactly why it still
    counts as a dependent for the removal guard.
    """

    dataset_count: int
    conversation_count: int
    pin_count: int
    dashboard_count: int
    active_job_count: int

    @property
    def has_dependents(self) -> bool:
        return (
            self.dataset_count > 0
            or self.conversation_count > 0
            or self.pin_count > 0
            or self.dashboard_count > 0
            or self.active_job_count > 0
        )

    def as_payload(self) -> dict[str, int]:
        """Audit/response payload — integer counts only, never any of the
        Connection's own fields (host/username/DSN/credentials).
        """
        return {
            "dataset_count": self.dataset_count,
            "conversation_count": self.conversation_count,
            "pin_count": self.pin_count,
            "dashboard_count": self.dashboard_count,
            "active_job_count": self.active_job_count,
        }


EMPTY_CONNECTION_REMOVAL_IMPACT = ConnectionRemovalImpact(
    dataset_count=0,
    conversation_count=0,
    pin_count=0,
    dashboard_count=0,
    active_job_count=0,
)


async def compute_removal_impact(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
) -> ConnectionRemovalImpact:
    """Workspace-scoped, storage-derived removal-impact preview.

    Not filtered by ``soft_deleted_at`` anywhere: a hard delete of the
    Connection cascades over every Dataset row regardless of its soft-delete
    flag, so a soft-deleted Dataset (and its own Conversations/Pins/
    Dashboards) is still real cascade damage, not a candidate to exclude.
    """
    async with metadata_session() as session:
        dataset_ids = list(
            (
                await session.execute(
                    sa.select(datasets_table.c.id).where(
                        datasets_table.c.workspace_id == workspace_id,
                        datasets_table.c.connection_id == connection_id,
                    )
                )
            ).scalars()
        )

        if not dataset_ids:
            return EMPTY_CONNECTION_REMOVAL_IMPACT

        conversation_count = (
            await session.execute(
                sa.select(sa.func.count())
                .select_from(conversations_table)
                .where(conversations_table.c.dataset_id.in_(dataset_ids))
            )
        ).scalar_one()

        pin_ids = list(
            (
                await session.execute(
                    sa.select(pins_table.c.id).where(
                        pins_table.c.dataset_id.in_(dataset_ids)
                    )
                )
            ).scalars()
        )

        dashboard_count = (
            await session.execute(
                sa.select(sa.func.count())
                .select_from(dashboards_table)
                .where(dashboards_table.c.dataset_id.in_(dataset_ids))
            )
        ).scalar_one()

        job_target_filters = [
            jobs_table.c.payload["dataset_id"].astext.in_(
                [str(dataset_id) for dataset_id in dataset_ids]
            )
        ]
        if pin_ids:
            job_target_filters.append(
                jobs_table.c.payload["pin_id"].astext.in_(
                    [str(pin_id) for pin_id in pin_ids]
                )
            )

        active_job_count = (
            await session.execute(
                sa.select(sa.func.count())
                .select_from(jobs_table)
                .where(
                    jobs_table.c.state.in_(_ACTIVE_JOB_STATES),
                    sa.or_(*job_target_filters),
                )
            )
        ).scalar_one()

    return ConnectionRemovalImpact(
        dataset_count=len(dataset_ids),
        conversation_count=int(conversation_count),
        pin_count=len(pin_ids),
        dashboard_count=int(dashboard_count),
        active_job_count=int(active_job_count),
    )


async def list_for_workspace(workspace_id: uuid.UUID) -> list[StoredConnection]:
    async with metadata_session() as session:
        rows = await session.execute(
            sa.select(Connection)
            .where(connections_table.c.workspace_id == workspace_id)
            .order_by(
                connections_table.c.created_at.desc(),
                connections_table.c.id.desc(),
            )
        )
        models = rows.scalars().all()

    return [_to_stored_connection(model) for model in models]


async def database_exists(workspace_id: uuid.UUID, connection_id: uuid.UUID) -> bool:
    """Only direct connections can be browsed or attached to another Dataset."""
    async with metadata_session() as session:
        row = await session.execute(
            sa.select(connections_table.c.id).where(
                connections_table.c.workspace_id == workspace_id,
                connections_table.c.id == connection_id,
                connections_table.c.engine != "file",
            )
        )
    return row.scalar_one_or_none() is not None


async def delete(workspace_id: uuid.UUID, connection_id: uuid.UUID) -> bool:
    async with metadata_session() as session:
        result = await session.execute(
            sa.delete(connections_table)
            .where(
                connections_table.c.workspace_id == workspace_id,
                connections_table.c.id == connection_id,
                connections_table.c.engine != "file",
            )
            .returning(connections_table.c.id)
        )
        await session.commit()

    return result.scalar_one_or_none() is not None


def _to_stored_connection(model: Connection) -> StoredConnection:
    return StoredConnection(
        id=model.id,
        workspace_id=model.workspace_id,
        name=model.name,
        host=model.host,
        port=model.port,
        database_name=model.database_name,
        username=model.username,
        is_sample=model.is_sample,
        # Older probes persisted ok/slow even when no table was readable.
        health_status=(
            ConnectionHealthStatus.MISSING_SELECT.value
            if model.health_error_code == ValidationStatus.MISSING_SELECT_PRIVILEGE
            and model.health_status in ("ok", "slow")
            else model.health_status
        ),
        health_latency_ms=model.health_latency_ms,
        health_checked_at=model.health_checked_at,
        health_server_version=model.health_server_version,
        health_error_code=model.health_error_code,
        health_error_detail=model.health_error_detail,
        created_at=model.created_at,
        engine=model.engine,
        tls=model.tls,
        tls_mode=model.tls_mode,
        tls_ca_pem=model.tls_ca_pem,
        credential_revision=model.password_nonce,
    )
