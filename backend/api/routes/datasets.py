from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal, cast

import structlog
from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.exc import IntegrityError

from backend.agents.model_config import ModelSetup, missing_model_setup
from backend.api.middleware.auth import require_workspace_scope
from backend.api.model_setup import require_configurator_model
from backend.api.ordinary_analysis import ordinary_analysis_decision
from backend.drift.classifier import profiling_column_names, public_drift_from_summary
from backend.drift.detector import detect_drift
from backend.kept_answers.verification import mark_needs_reverification_for_dataset
from backend.permissions import (
    DatasetAccess,
    require_capability,
    require_dataset_access,
    resolve_dataset_access,
)
from backend.permissions.resolver import Capability, resolve
from backend.query.dialect import Dialect
from backend.query.pool import CustomerPool, shared_customer_pool
from backend.query.relation_preview import assemble_preview
from backend.query.relation_preview import catalog_sql as relation_catalog_sql
from backend.query.relation_preview import columns_sql as relation_columns_sql
from backend.query.relation_preview import (
    sample_rows_sql as relation_sample_rows_sql,
)
from backend.query.schema_browser import list_columns
from backend.semantic.latest_data_date import ensure_latest_data_date
from backend.shared.errors import (
    CustomerDBQueryError,
    EtchBIError,
    RelationNotFoundError,
    SnapshotConflict,
)
from backend.storage import audit_log
from backend.storage.connections import database_exists as connection_exists
from backend.storage.connections import get_public as get_connection
from backend.storage.connections import list_for_workspace as list_connections
from backend.storage.dataset_members import (
    AdminOnlyDatasetGrantError,
    StoredDatasetMemberAccess,
    chat_accessible_dataset_ids,
    list_member_access_for_dataset,
)
from backend.storage.dataset_members import (
    get_grant as get_dataset_grant,
)
from backend.storage.dataset_members import (
    revoke_grant as revoke_dataset_grant,
)
from backend.storage.dataset_members import (
    set_grant as set_dataset_grant,
)
from backend.storage.datasets import (
    EMPTY_USAGE_STATS,
    DatasetDraft,
    SemanticLayerConflictError,
    StoredDataset,
    build_semantic_layer_etag,
    clear_column_drift_status,
    create,
    get,
    get_by_connection_table,
    list_usage_stats,
    list_viewable_for_user,
    map_existing_datasets_for_connection,
    update_drift,
    update_semantic_layer,
)
from backend.storage.sample_dataset import provision_sample_dataset
from backend.storage.sample_ids import daily_kpis_dataset_id

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/workspaces/{workspace_id}")


class DatasetCreateRequest(BaseModel):
    for_configuration: bool = False
    connection_id: uuid.UUID
    schema_name: str
    table_name: str
    kind: Literal["table", "view"]


class AnalysisReadinessResponse(BaseModel):
    decision: Literal["allow", "allow_admin_test", "block"]
    kind: Literal["allow", "empty", "blocked"]
    message: str = ""
    next_actions: list[str] = Field(default_factory=list)
    test_mode: bool = False


class FileSourceResponse(BaseModel):
    parser_version: int | None = None
    format: str
    name: str
    imported_at: datetime
    as_of: str | None = None
    row_count: int
    selection_label: str | None = None
    digest: str


def _display_name(dataset: StoredDataset, starter_id: uuid.UUID) -> str | None:
    if dataset.file_source:
        return str(dataset.file_source["name"])
    if dataset.id == starter_id:
        return "Daily KPIs"
    return None


class DatasetResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    connection_id: uuid.UUID
    schema_name: str
    table_name: str
    kind: str
    profiling: dict[str, object]
    semantic_layer: dict[str, object]
    quality_score: int | None
    starter_questions: list[str] | None
    schema_version: str
    configurator_state: str
    engine: str = "postgresql"
    display_name: str | None = Field(default=None, exclude_if=lambda v: v is None)
    model_setup: ModelSetup | None = Field(default=None, exclude_if=lambda v: v is None)
    file_source: FileSourceResponse | None = None
    can_view_trace: bool = False
    can_edit_semantic_layer: bool = False
    can_chat: bool = False
    can_manage_access: bool = False
    can_pin: bool = False
    is_sample: bool = False
    dataset_refresh_paused: bool = False
    analysis_readiness: AnalysisReadinessResponse = Field(
        default_factory=lambda: AnalysisReadinessResponse(
            decision="allow",
            kind="allow",
        )
    )


class TableReferenceResponse(BaseModel):
    schema_name: str
    table_name: str
    kind: Literal["table", "view"]
    row_estimate: int | None = None
    existing_dataset_id: uuid.UUID | None = None
    existing_configurator_state: str | None = None


class PreviewRelationRequest(BaseModel):
    schema_name: str
    table_name: str


class RelationColumnResponse(BaseModel):
    name: str
    data_type: str


class RelationPreviewResponse(BaseModel):
    schema_name: str
    table_name: str
    kind: Literal["table", "view"]
    row_estimate: int | None
    columns: list[RelationColumnResponse]
    sample_rows: list[dict[str, object]]
    existing_dataset_id: uuid.UUID | None
    existing_configurator_state: str | None = None


class DriftReportResponse(BaseModel):
    additive: list[str]
    modifying: list[str]
    destructive: list[str]
    checked_at: str | None


class DatasetListItem(BaseModel):
    display_name: str | None = Field(default=None, exclude_if=lambda v: v is None)
    model_setup: ModelSetup | None = Field(default=None, exclude_if=lambda v: v is None)
    # This starter supports real Reports. is_sample controls evaluation-only grants.
    is_starter: bool = Field(default=False, exclude_if=lambda v: not v)
    engine: str = Field(
        default="postgresql", exclude_if=lambda value: value == "postgresql"
    )
    id: uuid.UUID
    connection_id: uuid.UUID
    table_name: str
    schema_name: str
    connection_name: str
    configurator_state: str
    row_count: int | None
    has_drift: bool
    is_sample: bool = False
    column_count: int | None = None
    column_names: list[str] = Field(default_factory=list)
    dashboard_count: int = 0
    pin_count: int = 0
    can_chat: bool = False
    last_opened_at: datetime | None = None


class DriftDismissRequest(BaseModel):
    column: str
    change_type: str


class DatasetColumnSchema(BaseModel):
    name: str
    data_type: str
    is_nullable: bool
    column_default: str | None


class DatasetAccessMemberResponse(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str
    role: str
    can_view: bool
    can_chat: bool


class UpdateDatasetAccessRequest(BaseModel):
    can_view: bool
    can_chat: bool


def build_customer_pool() -> CustomerPool:
    return shared_customer_pool()


@router.get(
    "/datasets",
    response_model=list[DatasetListItem],
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.VIEW_DATASET),
    ],
)
async def list_workspace_datasets(
    workspace_id: uuid.UUID,
    request: Request,
) -> list[DatasetListItem]:
    user_id = request.state.user_id
    is_admin = await resolve(workspace_id, user_id, Capability.MANAGE_DATASETS)
    has_workspace_chat = await resolve(workspace_id, user_id, Capability.CHAT_DATASET)
    datasets = await list_viewable_for_user(
        workspace_id,
        user_id,
        is_admin=is_admin,
    )
    connections = await list_connections(workspace_id)
    conn_names = {c.id: c.name for c in connections}
    usage = await list_usage_stats(workspace_id, user_id, [ds.id for ds in datasets])
    if not has_workspace_chat:
        chat_dataset_ids: set[uuid.UUID] = set()
    elif is_admin:
        chat_dataset_ids = {ds.id for ds in datasets}
    else:
        chat_dataset_ids = await chat_accessible_dataset_ids(workspace_id, user_id)

    starter_id = daily_kpis_dataset_id(workspace_id)
    setup = (
        await missing_model_setup(workspace_id)
        if any(ds.engine == "file" or ds.id == starter_id for ds in datasets)
        else None
    )
    items: list[DatasetListItem] = []
    for ds in datasets:
        drift = public_drift_from_summary(
            ds.drift_summary,
            current_column_names=profiling_column_names(ds.profiling),
        )
        has_drift = bool(drift.additive or drift.modifying or drift.destructive)
        row_count_raw = ds.profiling.get("row_count")
        row_count = (
            int(row_count_raw) if isinstance(row_count_raw, (int, float)) else None
        )
        column_names = _list_column_names(ds)
        stats = usage.get(ds.id, EMPTY_USAGE_STATS)
        items.append(
            DatasetListItem(
                id=ds.id,
                engine=ds.engine,
                connection_id=ds.connection_id,
                table_name=ds.table_name,
                schema_name=ds.schema_name,
                connection_name=conn_names.get(ds.connection_id, ""),
                configurator_state=ds.configurator_state,
                row_count=row_count,
                has_drift=has_drift,
                is_sample=ds.is_sample,
                is_starter=ds.id == starter_id,
                display_name=_display_name(ds, starter_id),
                model_setup=setup
                if ds.engine == "file" or ds.id == starter_id
                else None,
                column_count=len(column_names) if column_names else None,
                column_names=column_names,
                dashboard_count=stats.dashboard_count,
                pin_count=stats.pin_count if has_workspace_chat else 0,
                can_chat=ds.id in chat_dataset_ids,
                last_opened_at=stats.last_opened_at if has_workspace_chat else None,
            )
        )
    return items


@router.get(
    "/datasets/{dataset_id}",
    response_model=DatasetResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.VIEW_DATASET),
        require_dataset_access(DatasetAccess.VIEW),
    ],
)
async def get_dataset(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    request: Request,
    response: Response,
) -> DatasetResponse:
    dataset = await get(workspace_id, dataset_id)
    if dataset is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dataset not found for workspace",
        )
    return await _build_dataset_response(
        workspace_id,
        request.state.user_id,
        dataset,
        response,
    )


@router.get(
    "/datasets/{dataset_id}/access",
    response_model=list[DatasetAccessMemberResponse],
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.MANAGE_DATASETS),
    ],
)
async def get_dataset_access(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
) -> list[DatasetAccessMemberResponse]:
    dataset = await get(workspace_id, dataset_id)
    if dataset is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dataset not found for workspace",
        )

    members = await list_member_access_for_dataset(workspace_id, dataset_id)
    return [_to_dataset_access_member_response(member) for member in members]


@router.put(
    "/datasets/{dataset_id}/access/{member_id}",
    response_model=DatasetAccessMemberResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.MANAGE_DATASETS),
    ],
)
async def put_dataset_access(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    member_id: uuid.UUID,
    payload: UpdateDatasetAccessRequest,
    request: Request,
) -> DatasetAccessMemberResponse:
    dataset = await get(workspace_id, dataset_id)
    if dataset is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dataset not found for workspace",
        )

    member = await _get_dataset_access_member(workspace_id, dataset_id, member_id)
    try:
        grant = await set_dataset_grant(
            workspace_id,
            dataset_id,
            member_id,
            can_view=payload.can_view,
            can_chat=payload.can_chat,
            granted_by=request.state.user_id,
        )
    except AdminOnlyDatasetGrantError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    await audit_log.record(
        workspace_id,
        request.state.user_id,
        "dataset.access_granted",
        "dataset_member",
        str(member_id),
        {
            "dataset_id": str(dataset_id),
            "email": member.email,
            "role": member.role.value,
            "can_view": grant.can_view,
            "can_chat": grant.can_chat,
        },
    )
    return DatasetAccessMemberResponse(
        id=member.user_id,
        email=member.email,
        display_name=member.display_name,
        role=member.role.value,
        can_view=grant.can_view,
        can_chat=grant.can_chat,
    )


@router.delete(
    "/datasets/{dataset_id}/access/{member_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.MANAGE_DATASETS),
    ],
)
async def delete_dataset_access(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    member_id: uuid.UUID,
    request: Request,
) -> None:
    dataset = await get(workspace_id, dataset_id)
    if dataset is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dataset not found for workspace",
        )

    member = await _get_dataset_access_member(workspace_id, dataset_id, member_id)
    existing_grant = await get_dataset_grant(workspace_id, dataset_id, member_id)
    if existing_grant is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Grant not found",
        )

    await revoke_dataset_grant(workspace_id, dataset_id, member_id)
    await audit_log.record(
        workspace_id,
        request.state.user_id,
        "dataset.access_revoked",
        "dataset_member",
        str(member_id),
        {
            "dataset_id": str(dataset_id),
            "email": member.email,
            "role": member.role.value,
            "can_view": existing_grant.can_view,
            "can_chat": existing_grant.can_chat,
        },
    )


@router.post(
    "/datasets",
    response_model=DatasetResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.MANAGE_DATASETS),
    ],
)
async def create_dataset(
    workspace_id: uuid.UUID,
    payload: DatasetCreateRequest,
    request: Request,
    response: Response,
) -> DatasetResponse:
    if not await connection_exists(workspace_id, payload.connection_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Connection not found for workspace",
        )
    if payload.for_configuration:
        await require_configurator_model(workspace_id)
    try:
        created: StoredDataset = await create(
            workspace_id,
            DatasetDraft(
                connection_id=payload.connection_id,
                schema_name=payload.schema_name,
                table_name=payload.table_name,
                kind=payload.kind,
            ),
        )
    except IntegrityError as exc:
        existing = await get_by_connection_table(
            workspace_id,
            payload.connection_id,
            payload.schema_name,
            payload.table_name,
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": "Dataset already exists for this connection and table",
                "existing_dataset_id": str(existing.id) if existing else None,
            },
        ) from exc
    return await _build_dataset_response(
        workspace_id,
        request.state.user_id,
        created,
        response,
    )


class SampleDatasetResponse(BaseModel):
    dataset_id: uuid.UUID


@router.post(
    "/sample-dataset",
    response_model=SampleDatasetResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.MANAGE_DATASETS),
    ],
)
async def provision_sample_dataset_endpoint(
    workspace_id: uuid.UUID,
    request: Request,
) -> SampleDatasetResponse:
    dataset_id = await provision_sample_dataset(workspace_id)
    await audit_log.record(
        workspace_id=workspace_id,
        actor_user_id=getattr(request.state, "user_id", None),
        event_type="workspace.sample_dataset_provisioned",
        target_type="dataset",
        target_id=str(dataset_id),
        payload={},
    )
    return SampleDatasetResponse(dataset_id=dataset_id)


@router.patch(
    "/datasets/{dataset_id}/semantic-layer",
    response_model=DatasetResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.EDIT_SEMANTIC_LAYER),
    ],
)
async def patch_semantic_layer(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    payload: dict[str, object],
    request: Request,
    response: Response,
) -> DatasetResponse:
    if_match = request.headers.get("if-match")
    if if_match is None:
        raise HTTPException(
            status_code=status.HTTP_428_PRECONDITION_REQUIRED,
            detail="Missing If-Match header",
        )

    try:
        dataset = await update_semantic_layer(
            workspace_id,
            dataset_id,
            payload,
            if_match=if_match,
        )
    except SemanticLayerConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Semantic layer changed; reload and reapply your edits.",
        ) from exc
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc

    if dataset is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dataset not found for workspace",
        )

    dataset = await ensure_latest_data_date(dataset, pool=build_customer_pool())

    # ANS-005 reconciliation: best-effort so the stored column on `pins` stays
    # a cheap filter for listings. Correctness of what a reader is shown never
    # depends on this succeeding -- `effective_verification_status` derives
    # drift fresh from the Dataset's current semantic version on every read.
    try:
        await mark_needs_reverification_for_dataset(
            workspace_id,
            dataset_id,
            current_semantic_layer_version=build_semantic_layer_etag(
                schema_version=dataset.schema_version,
                semantic_layer=dataset.semantic_layer,
            ),
        )
    except Exception:  # noqa: BLE001 — deliberate: reconciliation is best-effort
        logger.warning(
            "kept_answer_reverification_reconcile_failed",
            workspace_id=str(workspace_id),
            dataset_id=str(dataset_id),
            exc_info=True,
        )

    return await _build_dataset_response(
        workspace_id,
        request.state.user_id,
        dataset,
        response,
    )


@router.get(
    "/datasets/{dataset_id}/drift",
    response_model=DriftReportResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.VIEW_DATASET),
        require_dataset_access(DatasetAccess.VIEW),
    ],
)
async def get_drift(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
) -> DriftReportResponse:
    dataset = await get(workspace_id, dataset_id)
    if dataset is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dataset not found for workspace",
        )
    summary = public_drift_from_summary(
        dataset.drift_summary,
        current_column_names=profiling_column_names(dataset.profiling),
    )
    checked_at = (
        dataset.drift_detected_at.isoformat() if dataset.drift_detected_at else None
    )
    return DriftReportResponse(
        additive=summary.additive,
        modifying=summary.modifying,
        destructive=summary.destructive,
        checked_at=checked_at,
    )


@router.get(
    "/datasets/{dataset_id}/schema",
    response_model=list[DatasetColumnSchema],
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.VIEW_DATASET),
        require_dataset_access(DatasetAccess.VIEW),
    ],
)
async def get_dataset_schema(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
) -> list[DatasetColumnSchema]:
    dataset = await get(workspace_id, dataset_id)
    if dataset is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dataset not found for workspace",
        )
    if dataset.engine == "file":
        # Import creates nullable columns without defaults. Replacement keeps
        # the installed types, even when the new rows would infer other types.
        stored = (dataset.file_source or {}).get("columns")
        if not isinstance(stored, list) or not stored:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="The stored file schema is unavailable.",
            )
        return [
            DatasetColumnSchema(
                name=col["name"],
                data_type=col["data_type"],
                is_nullable=True,
                column_default=None,
            )
            for col in stored
        ]
    try:
        columns = await list_columns(
            workspace_id,
            dataset.connection_id,
            dataset.schema_name,
            dataset.table_name,
        )
    except CustomerDBQueryError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc
    return [
        DatasetColumnSchema(
            name=col.name,
            data_type=col.data_type,
            is_nullable=col.is_nullable,
            column_default=col.column_default,
        )
        for col in columns
    ]


_SCAN_CHANGED = "The schema check changed. Check the source again before reviewing it."


@router.post(
    "/datasets/{dataset_id}/drift/check",
    response_model=DriftReportResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.EDIT_SEMANTIC_LAYER),
        require_dataset_access(DatasetAccess.VIEW),
    ],
)
async def check_drift(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
) -> DriftReportResponse:
    dataset = await get(workspace_id, dataset_id)
    if dataset is None or dataset.soft_deleted_at is not None:
        raise HTTPException(404, "Dataset not found for workspace")
    if dataset.engine == "file":
        raise HTTPException(409, "Review file changes when replacing the snapshot.")
    try:
        await detect_drift(workspace_id, dataset_id, pool=shared_customer_pool())
    except SnapshotConflict as exc:
        raise HTTPException(409, _SCAN_CHANGED) from exc
    except EtchBIError as exc:
        raise HTTPException(
            502, "Could not check the source. Check the connection and try again."
        ) from exc
    return await get_drift(workspace_id, dataset_id)


@router.post(
    "/datasets/{dataset_id}/drift/dismiss",
    response_model=DatasetResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.EDIT_SEMANTIC_LAYER),
    ],
)
async def dismiss_drift(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    payload: DriftDismissRequest,
    request: Request,
    response: Response,
    checked_at: AwareDatetime | None = None,
) -> DatasetResponse:
    dataset = await clear_column_drift_status(
        workspace_id, dataset_id, payload.column, checked_at=checked_at
    )
    if dataset is None:
        if checked_at is not None:
            raise HTTPException(409, _SCAN_CHANGED)
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dataset not found for workspace",
        )
    return await _build_dataset_response(
        workspace_id,
        request.state.user_id,
        dataset,
        response,
    )


@router.post(
    "/datasets/{dataset_id}/drift/accept",
    response_model=DatasetResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.EDIT_SEMANTIC_LAYER),
    ],
)
async def accept_drift(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    request: Request,
    response: Response,
    checked_at: AwareDatetime | None = None,
) -> DatasetResponse:
    dataset = await update_drift(
        workspace_id,
        dataset_id,
        drift_detected_at=None,
        drift_summary=None,
        checked_at=checked_at,
    )
    if dataset is None:
        if checked_at is not None:
            raise HTTPException(409, _SCAN_CHANGED)
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dataset not found for workspace",
        )
    return await _build_dataset_response(
        workspace_id,
        request.state.user_id,
        dataset,
        response,
    )


def _catalog_row_estimate(value: object) -> int | None:
    """``reltuples`` is a float in ``pg_class``; never-analyzed tables are NULL."""
    if isinstance(value, (int, float)):
        return int(value)
    return None


async def _direct_dialect(workspace_id: uuid.UUID, connection_id: uuid.UUID) -> Dialect:
    connection = await get_connection(workspace_id, connection_id)
    if connection is None or connection.engine == "file":
        raise HTTPException(404, "Connection not found for workspace")
    return Dialect.of(connection)


@router.post(
    "/connections/{connection_id}/list-tables",
    response_model=list[TableReferenceResponse],
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.MANAGE_DATASETS),
    ],
)
async def list_tables(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
) -> list[TableReferenceResponse]:
    dialect = await _direct_dialect(workspace_id, connection_id)
    customer_pool = build_customer_pool()
    result = await customer_pool.execute(
        workspace_id,
        connection_id,
        dialect.adapter.relations_sql,
        purpose="list_tables",
    )
    existing_by_key = await map_existing_datasets_for_connection(
        workspace_id, connection_id
    )
    refs: list[TableReferenceResponse] = []
    for row in result.rows:
        schema_name = str(row["schema_name"])
        table_name = str(row["table_name"])
        existing = existing_by_key.get((schema_name, table_name))
        refs.append(
            TableReferenceResponse(
                schema_name=schema_name,
                table_name=table_name,
                kind=cast(Literal["table", "view"], row["kind"]),
                row_estimate=_catalog_row_estimate(row.get("row_estimate")),
                existing_dataset_id=existing.id if existing else None,
                existing_configurator_state=(
                    existing.configurator_state if existing else None
                ),
            )
        )
    return refs


@router.post(
    "/connections/{connection_id}/preview-relation",
    response_model=RelationPreviewResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.MANAGE_DATASETS),
    ],
)
async def preview_relation(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    payload: PreviewRelationRequest,
) -> RelationPreviewResponse:
    """Catalog metadata + a five-row sample for one table/view — the "New
    dataset" table picker's preview step, run before a Dataset is created.
    """
    dialect = await _direct_dialect(workspace_id, connection_id)

    customer_pool = build_customer_pool()
    catalog_result = await customer_pool.execute(
        workspace_id,
        connection_id,
        relation_catalog_sql(payload.schema_name, payload.table_name, dialect=dialect),
        purpose="list_tables",
    )
    columns_result = await customer_pool.execute(
        workspace_id,
        connection_id,
        relation_columns_sql(payload.schema_name, payload.table_name, dialect=dialect),
        purpose="list_tables",
    )
    # Only sample a relation once its columns confirm it actually exists —
    # sampling a nonexistent relation raises a raw Postgres error instead of
    # the typed not-found path below.
    sample_rows: list[dict[str, object]] = []
    if catalog_result.rows and columns_result.rows:
        sample_result = await customer_pool.execute(
            workspace_id,
            connection_id,
            relation_sample_rows_sql(
                payload.schema_name, payload.table_name, dialect=dialect
            ),
            purpose="list_tables",
        )
        sample_rows = sample_result.rows

    try:
        preview = assemble_preview(
            payload.schema_name,
            payload.table_name,
            catalog_rows=catalog_result.rows,
            column_rows=columns_result.rows,
            sample_rows=sample_rows,
        )
    except RelationNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc

    existing_by_key = await map_existing_datasets_for_connection(
        workspace_id, connection_id
    )
    existing = existing_by_key.get((payload.schema_name, payload.table_name))
    return RelationPreviewResponse(
        schema_name=preview.schema_name,
        table_name=preview.table_name,
        kind=cast(Literal["table", "view"], preview.kind),
        row_estimate=preview.row_estimate,
        columns=[
            RelationColumnResponse(name=col.name, data_type=col.data_type)
            for col in preview.columns
        ],
        sample_rows=preview.sample_rows,
        existing_dataset_id=existing.id if existing else None,
        existing_configurator_state=existing.configurator_state if existing else None,
    )


def _list_column_names(dataset: StoredDataset) -> list[str]:
    """Column names for the list row: semantic layer first, profiling second.

    Both blobs are untyped JSON, so anything unusable is skipped rather than
    raising. An empty semantic ``columns`` list is not a column source — every
    Dataset normalizes to ``columns: []`` before configuration runs, so the
    profiling fallback would otherwise be unreachable. No source at all yields
    ``[]``, which the caller reports as an unknown (``None``) column count.
    """
    for source in (
        dataset.semantic_layer.get("columns"),
        dataset.profiling.get("columns"),
    ):
        if not isinstance(source, list):
            continue
        names: list[str] = []
        for entry in cast(list[object], source):
            if not isinstance(entry, dict):
                continue
            name = cast(dict[str, object], entry).get("name")
            if isinstance(name, str) and name:
                names.append(name)
        if names:
            return names
    return []


async def _build_dataset_response(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    dataset: StoredDataset,
    response: Response,
) -> DatasetResponse:
    can_view_trace = await resolve(workspace_id, user_id, Capability.VIEW_TRACE)
    can_edit_semantic_layer = await resolve(
        workspace_id,
        user_id,
        Capability.EDIT_SEMANTIC_LAYER,
    )
    can_chat = await resolve_dataset_access(
        workspace_id,
        user_id,
        dataset.id,
        DatasetAccess.CHAT,
    )
    can_manage_access = await resolve(
        workspace_id,
        user_id,
        Capability.MANAGE_DATASETS,
    )
    can_pin = await resolve(workspace_id, user_id, Capability.PIN_CREATE)
    analysis_decision = await ordinary_analysis_decision(
        workspace_id, user_id, dataset.semantic_layer, dialect=Dialect.of(dataset)
    )
    response.headers["etag"] = build_semantic_layer_etag(
        schema_version=dataset.schema_version,
        semantic_layer=dataset.semantic_layer,
    )
    return DatasetResponse.model_validate(dataset).model_copy(
        update={
            "display_name": _display_name(dataset, daily_kpis_dataset_id(workspace_id)),
            "model_setup": await missing_model_setup(workspace_id),
            "file_source": (
                FileSourceResponse.model_validate(dataset.file_source)
                if can_manage_access and dataset.file_source
                else None
            ),
            "can_view_trace": can_view_trace,
            "can_edit_semantic_layer": can_edit_semantic_layer,
            "can_chat": can_chat,
            "can_manage_access": can_manage_access,
            # Sample datasets are evaluation-only: no pins (story 22)
            "can_pin": can_pin and not dataset.is_sample,
            "analysis_readiness": AnalysisReadinessResponse.model_validate(
                analysis_decision.public_payload()
            ),
        }
    )


async def _get_dataset_access_member(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    member_id: uuid.UUID,
) -> StoredDatasetMemberAccess:
    members = await list_member_access_for_dataset(workspace_id, dataset_id)
    for member in members:
        if member.user_id == member_id:
            return member

    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="Member not found",
    )


def _to_dataset_access_member_response(
    member: StoredDatasetMemberAccess,
) -> DatasetAccessMemberResponse:
    return DatasetAccessMemberResponse(
        id=member.user_id,
        email=member.email,
        display_name=member.display_name,
        role=member.role.value,
        can_view=member.can_view,
        can_chat=member.can_chat,
    )
