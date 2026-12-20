from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field

from backend.agents.model_config import ModelSetup, missing_model_setup
from backend.api.middleware.auth import require_workspace_scope
from backend.jobs.queue import enqueue
from backend.permissions import (
    DatasetAccess,
    require_capability,
    resolve_dataset_access,
)
from backend.permissions.resolver import Capability, resolve
from backend.query.adapters.registry import TlsMode, database_adapter
from backend.query.connection_activity import ActivityEvent, build_activity
from backend.query.connection_health import (
    ConnectionHealthProber,
    ConnectionHealthStatus,
    HealthVerdict,
)
from backend.query.connection_validator import (
    ConnectionEngine,
    ConnectionTarget,
    ConnectionValidator,
    DatabaseEngine,
    ValidationStatus,
)
from backend.query.probe_history import ProbeHistory, summarize
from backend.query.schema_browser import Column, Relation, list_columns, list_relations
from backend.semantic.schema import summarize_semantic_layer
from backend.shared.errors import (
    ConnectionValidationFailed,
    PermissionDenied,
    ReadOnlyRoleRequired,
)
from backend.storage import audit_log, connection_probes
from backend.storage.connections import (
    EMPTY_CONNECTION_USAGE_STATS,
    ConnectionCredentialUpdate,
    ConnectionDatasetRow,
    ConnectionDraft,
    ConnectionRemovalImpact,
    ConnectionUsageStats,
    StoredConnection,
    StoredConnectionSecret,
    Unchanged,
    compute_removal_impact,
    create,
    delete,
    get_public,
    list_audit_events_for_connection,
    list_dataset_rows_for_connection,
    list_for_workspace,
    list_usage_stats,
    save_health,
    update_credentials,
)
from backend.storage.connections import get as get_connection
from backend.storage.dataset_members import (
    accessible_dataset_ids,
    chat_accessible_dataset_ids,
)
from backend.storage.pins import list_refreshable_pin_ids, update_pin

# The window the verdict block's probe strip covers. `summarize()` still
# gets the connection's full retained (7-day) probe history, not just this
# window — `failing_since`/`consecutive_failures` need to see past it — only
# the buckets themselves are clipped to this many hours.
_PROBE_WINDOW_HOURS = 24

router = APIRouter(prefix="/api/workspaces/{workspace_id}/connections")


@contextmanager
def _tls_input_errors() -> Iterator[None]:
    try:
        yield
    except ConnectionValidationFailed as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


class ConnectionCreateRequest(BaseModel):
    name: str
    host: str
    port: int
    database_name: str
    username: str
    password: str = Field(repr=False)
    engine: DatabaseEngine = "postgresql"
    tls: bool | None = None
    tls_mode: TlsMode | None = None
    tls_ca_pem: str | None = Field(default=None, repr=False)

    def target(self) -> ConnectionTarget:
        with _tls_input_errors():
            return ConnectionTarget(
                host=self.host,
                port=self.port,
                database_name=self.database_name,
                username=self.username,
                password=self.password,
                engine=self.engine,
                tls=self.tls is not False,
                tls_mode=self.tls_mode,
                tls_ca_pem=self.tls_ca_pem,
            )


class ConnectionUpdateRequest(BaseModel):
    """Credential rotation — every field optional except the ones changing."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    host: str | None = None
    port: int | None = None
    database_name: str | None = None
    username: str | None = None
    password: str | None = Field(default=None, repr=False)
    tls: bool | None = None
    tls_mode: TlsMode | None = None
    tls_ca_pem: str | None = Field(default=None, repr=False)


class ConnectionResponse(BaseModel):
    model_setup: ModelSetup | None = Field(default=None, exclude_if=lambda v: v is None)
    id: uuid.UUID
    workspace_id: uuid.UUID
    name: str
    host: str
    port: int
    database_name: str
    username: str
    engine: ConnectionEngine = "postgresql"
    tls: bool = False
    tls_mode: TlsMode = "disabled"
    tls_ca_pem: str | None = None
    is_sample: bool
    dataset_count: int
    dashboard_count: int
    last_query_at: datetime | None
    health: ConnectionHealthStatus
    latency_ms: int | None
    checked_at: datetime | None
    server_version: str | None
    error_detail: str | None

    @classmethod
    def from_stored(
        cls,
        connection: StoredConnection,
        usage: ConnectionUsageStats,
        *,
        model_setup: ModelSetup | None = None,
    ) -> ConnectionResponse:
        is_file = connection.engine == "file"
        return cls(
            id=connection.id,
            workspace_id=connection.workspace_id,
            model_setup=model_setup,
            name=connection.name,
            host="" if is_file else connection.host,
            port=0 if is_file else connection.port,
            database_name="" if is_file else connection.database_name,
            username="" if is_file else connection.username,
            engine=connection.engine,
            tls=connection.tls,
            tls_mode=connection.tls_mode
            or ("verify_identity" if connection.tls else "disabled"),
            tls_ca_pem=connection.tls_ca_pem,
            is_sample=connection.is_sample,
            dataset_count=usage.dataset_count,
            dashboard_count=usage.dashboard_count,
            last_query_at=usage.last_query_at,
            health=ConnectionHealthStatus(connection.health_status),
            latency_ms=connection.health_latency_ms,
            checked_at=connection.health_checked_at,
            server_version=None if is_file else connection.health_server_version,
            error_detail=None if is_file else connection.health_error_detail,
        )


class ConnectionTestResponse(BaseModel):
    ok: bool
    health: ConnectionHealthStatus
    latency_ms: int | None
    server_version: str | None
    is_read_only: bool
    table_count: int | None
    readable_schemas: list[str]
    error_code: str | None
    error_detail: str | None

    @classmethod
    def from_verdict(cls, verdict: HealthVerdict) -> ConnectionTestResponse:
        return cls(
            ok=verdict.ok,
            health=verdict.health,
            latency_ms=verdict.latency_ms,
            server_version=verdict.server_version,
            is_read_only=verdict.is_read_only,
            table_count=verdict.table_count,
            readable_schemas=list(verdict.readable_schemas),
            error_code=verdict.error_code,
            error_detail=verdict.error_detail,
        )


class PrivilegeSnippetResponse(BaseModel):
    sql: str


class RelationResponse(BaseModel):
    schema_name: str
    relation_name: str
    kind: str
    row_estimate: int

    @classmethod
    def from_relation(cls, relation: Relation) -> RelationResponse:
        return cls(
            schema_name=relation.schema_name,
            relation_name=relation.relation_name,
            kind=relation.kind,
            row_estimate=relation.row_estimate,
        )


class ConnectionDatasetResponse(BaseModel):
    id: uuid.UUID
    schema_name: str
    table_name: str
    kind: str
    admin_only: bool
    has_semantic_layer: bool
    described_column_count: int
    row_estimate: int | None
    last_refreshed_at: datetime | None
    drift_column_count: int
    drift_detected_at: datetime | None
    dashboard_count: int
    pin_count: int
    failed_pin_count: int
    can_chat: bool

    @classmethod
    def from_row(
        cls,
        row: ConnectionDatasetRow,
        *,
        can_chat: bool,
    ) -> ConnectionDatasetResponse:
        semantic_summary = summarize_semantic_layer(row.semantic_layer)
        return cls(
            id=row.id,
            schema_name=row.schema_name,
            table_name=row.table_name,
            kind=row.kind,
            admin_only=row.admin_only,
            has_semantic_layer=semantic_summary.has_semantic_layer,
            described_column_count=semantic_summary.described_column_count,
            row_estimate=row.row_estimate,
            last_refreshed_at=row.last_refreshed_at,
            drift_column_count=_drift_column_count(row.drift_summary),
            drift_detected_at=row.drift_detected_at,
            dashboard_count=row.dashboard_count,
            pin_count=row.pin_count,
            failed_pin_count=row.failed_pin_count,
            can_chat=can_chat,
        )


def _drift_column_count(drift_summary: dict[str, object] | None) -> int:
    """The column count in a ``{additive, modifying, destructive}`` drift
    summary — 0 when there's no drift at all. A column can only appear in one
    of the three lists (the classifier partitions old/new column names), but
    dedupe by name anyway rather than trust that invariant here.
    """
    if not drift_summary:
        return 0
    names: set[str] = set()
    for key in ("additive", "modifying", "destructive"):
        value = drift_summary.get(key)
        if isinstance(value, list):
            names.update(str(item) for item in value)
    return len(names)


class ProbeBucketResponse(BaseModel):
    start: datetime
    ok_count: int
    failed_count: int


class ProbeHistoryResponse(BaseModel):
    window_hours: int
    buckets: list[ProbeBucketResponse]
    last_success_at: datetime | None
    failing_since: datetime | None
    consecutive_failures: int
    p50_latency_ms: int | None
    total_probes: int

    @classmethod
    def from_history(
        cls, history: ProbeHistory, *, window_hours: int
    ) -> ProbeHistoryResponse:
        return cls(
            window_hours=window_hours,
            buckets=[
                ProbeBucketResponse(
                    start=bucket.start,
                    ok_count=bucket.ok_count,
                    failed_count=bucket.failed_count,
                )
                for bucket in history.buckets
            ],
            last_success_at=history.last_success_at,
            failing_since=history.failing_since,
            consecutive_failures=history.consecutive_failures,
            p50_latency_ms=history.p50_latency_ms,
            total_probes=history.total_probes,
        )


class ActivityEventResponse(BaseModel):
    at: datetime
    tone: Literal["ok", "bad", "idle"]
    headline: str
    detail: str

    @classmethod
    def from_event(cls, event: ActivityEvent) -> ActivityEventResponse:
        return cls(
            at=event.at, tone=event.tone, headline=event.headline, detail=event.detail
        )


class BlastRadiusResponse(BaseModel):
    dataset_count: int
    dashboard_count: int
    pin_count: int
    failed_pin_refresh_count: int


class ConnectionDetailResponse(BaseModel):
    connection: ConnectionResponse
    datasets: list[ConnectionDatasetResponse]
    probes: ProbeHistoryResponse
    activity: list[ActivityEventResponse]
    blast_radius: BlastRadiusResponse
    credentials_updated_at: datetime | None
    relation_count: int | None


class ConnectionRemovalImpactResponse(BaseModel):
    """Read-only, storage-derived preview of what removing this Connection
    would destroy or orphan. The DELETE guard below computes the identical
    ``ConnectionRemovalImpact`` before deciding whether removal is even
    allowed, so this response can never understate the real blast radius —
    the removal dialog and the backend enforcement share one source of
    truth instead of a hand-maintained copy that can drift.
    """

    connection_id: uuid.UUID
    dataset_count: int
    conversation_count: int
    pin_count: int
    dashboard_count: int
    active_job_count: int
    has_dependents: bool

    @classmethod
    def from_impact(
        cls,
        connection_id: uuid.UUID,
        impact: ConnectionRemovalImpact,
    ) -> ConnectionRemovalImpactResponse:
        return cls(
            connection_id=connection_id,
            dataset_count=impact.dataset_count,
            conversation_count=impact.conversation_count,
            pin_count=impact.pin_count,
            dashboard_count=impact.dashboard_count,
            active_job_count=impact.active_job_count,
            has_dependents=impact.has_dependents,
        )


class RelationColumnResponse(BaseModel):
    name: str
    data_type: str
    is_nullable: bool

    @classmethod
    def from_column(cls, column: Column) -> RelationColumnResponse:
        return cls(
            name=column.name,
            data_type=column.data_type,
            is_nullable=column.is_nullable,
        )


class RelationColumnsResponse(BaseModel):
    columns: list[RelationColumnResponse]


class RefreshPinsResponse(BaseModel):
    """How many refresh jobs were queued — never a bare "done"."""

    queued: int


def build_connection_validator() -> ConnectionValidator:
    return ConnectionValidator()


def build_connection_health_prober() -> ConnectionHealthProber:
    return ConnectionHealthProber()


def _target_from_secret(secret: StoredConnectionSecret) -> ConnectionTarget:
    return ConnectionTarget(
        host=secret.host,
        port=secret.port,
        database_name=secret.database_name,
        username=secret.username,
        password=secret.password,
        engine=secret.engine,
        tls=secret.tls,
        tls_mode=secret.tls_mode,
        tls_ca_pem=secret.tls_ca_pem,
    )


def _require_database_connection(connection: StoredConnection) -> None:
    if connection.engine == "file":
        raise PermissionDenied("File connections are managed through their Dataset.")


async def _get_database_connection(
    workspace_id: uuid.UUID, connection_id: uuid.UUID
) -> StoredConnection:
    connection = await get_public(workspace_id, connection_id)
    if connection is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Connection not found for workspace",
        )
    _require_database_connection(connection)
    return connection


@router.get(
    "",
    response_model=list[ConnectionResponse],
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.VIEW_CONNECTIONS),
    ],
)
async def get_connections(workspace_id: uuid.UUID) -> list[ConnectionResponse]:
    connections = await list_for_workspace(workspace_id)
    setup = await missing_model_setup(workspace_id) if connections else None
    usage_by_id = await list_usage_stats([connection.id for connection in connections])
    return [
        ConnectionResponse.from_stored(
            connection,
            usage_by_id.get(connection.id, EMPTY_CONNECTION_USAGE_STATS),
            model_setup=setup,
        )
        for connection in connections
    ]


@router.post(
    "",
    response_model=ConnectionResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.MANAGE_CONNECTIONS),
    ],
)
async def create_connection(
    workspace_id: uuid.UUID,
    payload: ConnectionCreateRequest,
    request: Request,
) -> ConnectionResponse:
    validator = build_connection_validator()
    target = payload.target()
    validation = await validator.validate(target)

    if validation.status is ValidationStatus.READ_WRITE_ROLE:
        raise ReadOnlyRoleRequired("Connection role must be read-only.")
    if validation.status is not ValidationStatus.OK:
        raise ConnectionValidationFailed(
            validation.error_detail
            or f"Connection validation failed: {validation.status.value}"
        )

    created = await create(
        workspace_id,
        ConnectionDraft(
            name=payload.name,
            host=payload.host,
            port=payload.port,
            database_name=payload.database_name,
            username=payload.username,
            password=payload.password,
            engine=target.engine,
            tls=target.tls,
            tls_mode=target.tls_mode,
            tls_ca_pem=target.tls_ca_pem,
        ),
    )
    await audit_log.record(
        workspace_id=workspace_id,
        actor_user_id=getattr(request.state, "user_id", None),
        event_type="connection.created",
        target_type="connection",
        target_id=str(created.id),
        payload={"name": created.name},
    )

    return ConnectionResponse.from_stored(created, EMPTY_CONNECTION_USAGE_STATS)


@router.post(
    "/test",
    response_model=ConnectionTestResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.MANAGE_CONNECTIONS),
    ],
)
async def test_connection_draft(
    workspace_id: uuid.UUID,
    payload: ConnectionCreateRequest,
) -> ConnectionTestResponse:
    """Probe unsaved credentials — the pre-save test step in the add dialog.

    Declared before ``/{connection_id}/...`` so a literal ``test`` segment is
    never swallowed by the ``connection_id`` path parameter, matching
    ``/privilege-snippet`` below. Stores nothing.
    """
    del workspace_id
    prober = build_connection_health_prober()
    verdict = await prober.probe(payload.target())
    return ConnectionTestResponse.from_verdict(verdict)


@router.get(
    "/privilege-snippet",
    response_model=PrivilegeSnippetResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.MANAGE_CONNECTIONS),
    ],
)
async def get_privilege_snippet(
    workspace_id: uuid.UUID,
    database_name: str,
    role_name: str,
    engine: DatabaseEngine = "postgresql",
    existing_reader: bool = False,
) -> PrivilegeSnippetResponse:
    del workspace_id
    return PrivilegeSnippetResponse(
        sql=database_adapter(engine).privilege_snippet(
            database_name, role_name, existing_reader=existing_reader
        )
    )


@router.get(
    "/{connection_id}",
    response_model=ConnectionDetailResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.VIEW_CONNECTIONS),
    ],
)
async def get_connection_detail(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    request: Request,
) -> ConnectionDetailResponse:
    """Everything the connection detail page needs, in one round trip.

    Never opens a socket to the customer database — every field here comes
    from EtchBI's own metadata store, so this renders correctly (verdict,
    blast radius, fix) even while the connection is unreachable. 404 (not
    403) means the connection genuinely isn't in this workspace; the
    ``VIEW_CONNECTIONS`` dependency above is what yields 403 for a user who
    can't see connections at all — the two are deliberately not collapsed.
    """
    connection = await get_public(workspace_id, connection_id)
    if connection is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Connection not found for workspace",
        )

    now = datetime.now(UTC)

    usage = await list_usage_stats([connection_id])
    dataset_rows = await list_dataset_rows_for_connection(workspace_id, connection_id)
    user_id = request.state.user_id
    is_admin = await resolve(workspace_id, user_id, Capability.MANAGE_DATASETS)
    has_workspace_chat = await resolve(
        workspace_id,
        user_id,
        Capability.CHAT_DATASET,
    )
    if is_admin:
        visible_dataset_rows = dataset_rows
    else:
        visible_dataset_ids = await accessible_dataset_ids(workspace_id, user_id)
        visible_dataset_rows = [
            row for row in dataset_rows if row.id in visible_dataset_ids
        ]
    if not has_workspace_chat:
        chat_dataset_ids: set[uuid.UUID] = set()
    elif is_admin:
        chat_dataset_ids = {row.id for row in visible_dataset_rows}
    else:
        chat_dataset_ids = await chat_accessible_dataset_ids(workspace_id, user_id)
    probe_samples = await connection_probes.recent(
        connection_id, since=now - connection_probes.RETENTION_WINDOW
    )
    audit_events = await list_audit_events_for_connection(workspace_id, connection_id)

    history = summarize(probe_samples, now=now, window_hours=_PROBE_WINDOW_HOURS)
    activity = build_activity(audit_events=audit_events, probe_samples=probe_samples)

    credentials_updated_at = max(
        (
            event.at
            for event in audit_events
            if event.event_type == "connection.credentials_rotated"
        ),
        default=None,
    )

    connection_response = ConnectionResponse.from_stored(
        connection,
        usage.get(connection_id, EMPTY_CONNECTION_USAGE_STATS),
    )
    if not is_admin:
        connection_response = connection_response.model_copy(
            update={
                "dataset_count": len(visible_dataset_rows),
                "dashboard_count": sum(
                    row.dashboard_count for row in visible_dataset_rows
                ),
            }
        )

    return ConnectionDetailResponse(
        connection=connection_response,
        datasets=[
            ConnectionDatasetResponse.from_row(
                row,
                can_chat=row.id in chat_dataset_ids,
            )
            for row in visible_dataset_rows
        ],
        probes=ProbeHistoryResponse.from_history(
            history, window_hours=_PROBE_WINDOW_HOURS
        ),
        activity=[ActivityEventResponse.from_event(event) for event in activity],
        blast_radius=BlastRadiusResponse(
            dataset_count=len(visible_dataset_rows),
            dashboard_count=sum(row.dashboard_count for row in visible_dataset_rows),
            pin_count=sum(row.pin_count for row in visible_dataset_rows),
            failed_pin_refresh_count=sum(
                row.failed_pin_count for row in visible_dataset_rows
            ),
        ),
        credentials_updated_at=credentials_updated_at,
        # Deliberately always null: computing a real relation count means
        # probing the customer database, and this endpoint has to render a
        # DOWN connection instantly. The frontend falls back to whatever the
        # Tables tab's own schema fetch already returned.
        relation_count=None,
    )


@router.get(
    "/{connection_id}/removal-impact",
    response_model=ConnectionRemovalImpactResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.VIEW_CONNECTIONS),
    ],
)
async def get_connection_removal_impact(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
) -> ConnectionRemovalImpactResponse:
    """Exact removal-impact preview for the removal confirmation dialog.

    Read-only — never deletes anything. Backs the dialog copy so it states
    the real cascade scope instead of a hand-written claim that only
    Datasets are affected.
    """
    await _get_database_connection(workspace_id, connection_id)
    impact = await compute_removal_impact(workspace_id, connection_id)
    return ConnectionRemovalImpactResponse.from_impact(connection_id, impact)


@router.get(
    "/{connection_id}/schema",
    response_model=list[RelationResponse],
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.VIEW_CONNECTIONS),
    ],
)
async def get_connection_schema(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
) -> list[RelationResponse]:
    await _get_database_connection(workspace_id, connection_id)
    relations = await list_relations(workspace_id, connection_id)
    return [RelationResponse.from_relation(r) for r in relations]


@router.get(
    "/{connection_id}/schema/{schema_name}/{relation_name}",
    response_model=RelationColumnsResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.VIEW_CONNECTIONS),
    ],
)
async def get_relation_columns(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    schema_name: str,
    relation_name: str,
) -> RelationColumnsResponse:
    """Columns + types for one relation — one ``information_schema`` query,
    no profiling, no sampling. Powers the Tables tab's inline peek so nobody
    queues a profiling job just to see what a table holds.
    """
    await _get_database_connection(workspace_id, connection_id)
    columns = await list_columns(
        workspace_id, connection_id, schema_name, relation_name
    )
    return RelationColumnsResponse(
        columns=[RelationColumnResponse.from_column(c) for c in columns]
    )


@router.post(
    "/{connection_id}/refresh-pins",
    response_model=RefreshPinsResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.PIN_CREATE),
    ],
)
async def refresh_connection_pins(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    request: Request,
    dataset_id: uuid.UUID | None = None,
) -> RefreshPinsResponse:
    """Queue a refresh for every live pin reachable through this connection.

    Backs both "Refresh all" on the connection and the per-row refresh on one
    dataset (via ``dataset_id``) — one path, so the two can't disagree about
    what a refresh includes. Enqueues only; the worker does the work, and a
    caller is told how many jobs it started rather than being shown a success
    that hasn't happened yet.
    """
    if await get_public(workspace_id, connection_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Connection not found for workspace",
        )

    user_id = request.state.user_id
    visible_dataset_ids: set[uuid.UUID] | None = None
    if dataset_id is not None:
        if not await resolve_dataset_access(
            workspace_id,
            user_id,
            dataset_id,
            DatasetAccess.VIEW,
        ):
            raise PermissionDenied(f"Missing dataset access: {DatasetAccess.VIEW}")
    elif not await resolve(workspace_id, user_id, Capability.MANAGE_DATASETS):
        visible_dataset_ids = await accessible_dataset_ids(workspace_id, user_id)

    pin_ids = await list_refreshable_pin_ids(
        workspace_id,
        connection_id,
        dataset_id=dataset_id,
        dataset_ids=visible_dataset_ids,
    )
    now = datetime.now(UTC)
    for pin_id in pin_ids:
        await update_pin(workspace_id, pin_id, last_refresh_started_at=now)
        await enqueue(
            "refresh_pin",
            {"workspace_id": str(workspace_id), "pin_id": str(pin_id)},
        )
    return RefreshPinsResponse(queued=len(pin_ids))


@router.post(
    "/{connection_id}/test",
    response_model=ConnectionTestResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.MANAGE_CONNECTIONS),
    ],
)
async def test_connection(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
) -> ConnectionTestResponse:
    """Re-probe a stored connection. The verdict is cached onto the row."""
    await _get_database_connection(workspace_id, connection_id)
    secret = await get_connection(workspace_id, connection_id)
    if secret is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Connection not found for workspace",
        )

    prober = build_connection_health_prober()
    verdict = await prober.probe(_target_from_secret(secret))
    if not await save_health(
        workspace_id,
        connection_id,
        verdict,
        expected_revision=secret.credential_revision,
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Connection not found for workspace",
        )
    return ConnectionTestResponse.from_verdict(verdict)


@router.patch(
    "/{connection_id}",
    response_model=ConnectionResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.MANAGE_CONNECTIONS),
    ],
)
async def patch_connection(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    payload: ConnectionUpdateRequest,
    request: Request,
) -> ConnectionResponse:
    """Save a tested reader. Never forward the vault password to a new endpoint."""
    current = await _get_database_connection(workspace_id, connection_id)
    changes = payload.model_dump(exclude_none=True, exclude={"name"})
    verdict = None
    update = ConnectionCredentialUpdate(name=payload.name)
    if changes or "tls_ca_pem" in payload.model_fields_set:
        if payload.password is None:
            raise ConnectionValidationFailed(
                "Enter the password to change database credentials."
            )
        with _tls_input_errors():
            mode, ca = ConnectionCredentialUpdate(
                tls=payload.tls,
                tls_mode=payload.tls_mode,
                tls_ca_pem=payload.tls_ca_pem
                if "tls_ca_pem" in payload.model_fields_set
                else Unchanged.CA,
            ).resolve_policy(
                current.engine,
                current.tls_mode or ("verify_identity" if current.tls else "disabled"),
                current.tls_ca_pem,
            )
        target = ConnectionTarget(
            host=payload.host if payload.host is not None else current.host,
            port=payload.port if payload.port is not None else current.port,
            database_name=payload.database_name
            if payload.database_name is not None
            else current.database_name,
            username=payload.username
            if payload.username is not None
            else current.username,
            password=payload.password,
            engine=current.engine,
            tls_mode=mode,
            tls_ca_pem=ca,
        )
        verdict = await build_connection_health_prober().probe(target)
        if verdict.health is ConnectionHealthStatus.READ_WRITE:
            raise ReadOnlyRoleRequired("Connection role must be read-only.")
        if not verdict.ok or not verdict.is_read_only:
            raise ConnectionValidationFailed(
                "The new credentials failed the read-only test."
            )
        # Save the complete tested target, even for two concurrent rotations.
        update = ConnectionCredentialUpdate(
            name=payload.name,
            host=target.host,
            port=target.port,
            database_name=target.database_name,
            username=target.username,
            password=target.password,
            tls=target.tls,
            tls_mode=target.tls_mode,
            tls_ca_pem=target.tls_ca_pem,
        )
    updated = await update_credentials(
        workspace_id,
        connection_id,
        update,
        expected_revision=current.credential_revision,
        verdict=verdict,
    )
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Connection not found for workspace",
        )

    await audit_log.record(
        workspace_id=workspace_id,
        actor_user_id=getattr(request.state, "user_id", None),
        event_type="connection.credentials_rotated",
        target_type="connection",
        target_id=str(connection_id),
        payload={"name": updated.name},
    )

    usage = await list_usage_stats([connection_id])
    return ConnectionResponse.from_stored(
        updated,
        usage.get(connection_id, EMPTY_CONNECTION_USAGE_STATS),
    )


@router.delete(
    "/{connection_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.MANAGE_CONNECTIONS),
    ],
)
async def delete_connection(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    request: Request,
) -> Response:
    """Hard-delete a Connection — but only when nothing depends on it.

    ``datasets.connection_id`` is ``ON DELETE CASCADE``, and every
    Conversation/Pin/Dashboard hangs off Datasets the same way, so an
    unguarded delete here would take the whole descendant graph with it —
    the defect this guard closes. Enforce it at the only API path that can
    delete a Connection — frontend hiding alone would not be sufficient.

    Every attempt is audited with the dependent counts (never credentials,
    host, or DSN material) whether it is blocked or it proceeds.
    """
    connection = await get_public(workspace_id, connection_id)
    if connection is not None:
        _require_database_connection(connection)
    impact = await compute_removal_impact(workspace_id, connection_id)
    if impact.has_dependents:
        await audit_log.record(
            workspace_id=workspace_id,
            actor_user_id=getattr(request.state, "user_id", None),
            event_type="connection.removal_blocked",
            target_type="connection",
            target_id=str(connection_id),
            payload={
                "reason": "connection_has_dependents",
                **impact.as_payload(),
            },
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "reason": "connection_has_dependents",
                "message": (
                    "This connection has dependent Datasets, Conversations,"
                    " Pins, Dashboards, or active jobs and cannot be removed."
                ),
                "dependents": impact.as_payload(),
            },
        )

    deleted = await delete(workspace_id, connection_id)
    if deleted:
        await audit_log.record(
            workspace_id=workspace_id,
            actor_user_id=getattr(request.state, "user_id", None),
            event_type="connection.deleted",
            target_type="connection",
            target_id=str(connection_id),
            payload={"dependents": impact.as_payload()},
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
