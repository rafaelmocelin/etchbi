from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Literal

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field

from backend.api.middleware.auth import require_workspace_scope
from backend.jobs.queue import enqueue
from backend.kept_answers.verification import (
    VerificationRefused,
    VerificationReview,
    effective_verification_status,
    promote,
    review_for_promotion,
    revoke,
)
from backend.models.schema import (
    kept_answer_group_items_table,
    kept_answer_groups_table,
)
from backend.permissions import (
    DatasetAccess,
    filter_dashboard_view_access,
    require_capability,
    require_dataset_access,
    resolve_dashboard_edit_access,
    resolve_dataset_access,
)
from backend.permissions.resolver import Capability, resolve
from backend.shared.db import metadata_session
from backend.shared.errors import PermissionDenied, PinNotFoundError
from backend.shared.text import count_noun
from backend.storage.dashboards import (
    StoredDashboard,
    list_dashboards_for_workspace,
)
from backend.storage.datasets import build_semantic_layer_etag
from backend.storage.datasets import get as get_dataset
from backend.storage.kept_answer_versions import (
    StoredKeptAnswerVersion,
    list_versions,
)
from backend.storage.pins import (
    RestoreResult,
    StoredPin,
    archive_pin_if_unreferenced,
    get_pin,
    list_pins_for_dataset,
    permanently_erase_pin,
    restore_pin,
    soft_delete_pin,
    unarchive_pin,
    update_pin,
    visible_report_links,
)

router = APIRouter(prefix="/api/workspaces/{workspace_id}")


class UpdatePinRequest(BaseModel):
    title: str | None = None
    # Whether the scheduled refresh worker should keep re-running this Pin.
    # Pinning itself asks nothing about refresh: the reader saves the answer,
    # then decides here, on the Pin, whether it should keep moving.
    refresh_paused: bool | None = None
    # Presentation-only permutation of a table/pivot's column keys. Rejected
    # unless it is an exact permutation of the existing keys.
    column_order: list[str] | None = None


class PinResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    dataset_id: uuid.UUID
    conversation_id: uuid.UUID | None
    turn_id: uuid.UUID | None
    origin: str
    title: str
    original_question: str
    sql: str
    widget_spec: dict[str, object]
    prose: str | None
    widget_catalog_version: str
    skill_version: str
    time_reference_mode: str
    last_refreshed_at: datetime | None
    last_refresh_started_at: datetime | None
    last_result_rows: list[dict[str, object]] | None
    last_refresh_error: str | None
    refresh_paused: bool
    soft_deleted_at: datetime | None
    created_at: datetime
    created_by: uuid.UUID | None
    dashboard_count: int
    semantic_layer_version: str | None
    context_policy_version: str | None
    # Set only when the answer carried a comparison pill that could not be
    # recomputed from the saved queries, so the Pin holds the number alone.
    comparison_unavailable_reason: str | None = None
    # Kept Answer versioning + verification (P8). `verification_status` below
    # is always the *effective* one -- see `_pin_response` -- never the raw
    # stored column, so a caller can never be shown a stale "verified".
    archived_at: datetime | None = None
    verification_status: str = "none"
    verified_at: datetime | None = None
    accepted_paraphrases: list[str] = Field(default_factory=list)
    current_version_id: uuid.UUID | None = None
    last_result_version_id: uuid.UUID | None = None
    # Derived: the cached result was produced under a recipe that is no
    # longer current (or there is no cached result at all). Never a stored
    # column -- see `revise_pin_recipe`'s cache-clearing invariant.
    result_is_stale: bool = False


def _pin_response(
    pin: StoredPin, *, current_semantic_layer_version: str
) -> PinResponse:
    """Serialise a Pin.

    A pill that could not be recomputed must not simply vanish from the answer
    the reader pinned — they chose it partly for the delta. The reason rides on
    the Pin, so the library can say so plainly instead of silently dropping half
    the answer.

    `current_semantic_layer_version` is the caller's job to resolve (batched
    once per Dataset for a list, once per Pin otherwise — see
    `_current_semantic_layer_version` and `_pin_response_for`) because
    `effective_verification_status` needs it fresh on every read: a stored
    ``'verified'`` whose Dataset has since drifted must never be shown as
    verified just because no reconciliation job happened to run.
    """
    response = PinResponse.model_validate(pin)
    response.verification_status = effective_verification_status(
        pin, current_semantic_layer_version=current_semantic_layer_version
    )
    response.result_is_stale = pin.last_result_version_id != pin.current_version_id
    return response


async def _current_semantic_layer_version(
    workspace_id: uuid.UUID, dataset_id: uuid.UUID
) -> str:
    dataset = await get_dataset(workspace_id, dataset_id)
    if dataset is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dataset not found for pin",
        )
    return build_semantic_layer_etag(
        schema_version=dataset.schema_version,
        semantic_layer=dataset.semantic_layer,
    )


async def _pin_response_for(workspace_id: uuid.UUID, pin: StoredPin) -> PinResponse:
    current_semantic_layer_version = await _current_semantic_layer_version(
        workspace_id, pin.dataset_id
    )
    return _pin_response(
        pin, current_semantic_layer_version=current_semantic_layer_version
    )


class RefreshTriggerResponse(BaseModel):
    job_id: uuid.UUID


class KeptAnswerVersionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    pin_id: uuid.UUID
    version: int
    sql: str
    statements: list[dict[str, object]] | None
    widget_spec: dict[str, object]
    semantic_layer_version: str | None
    widget_catalog_version: str
    skill_version: str
    time_reference_mode: str
    change_reason: str
    changed_fields: list[str]
    created_at: datetime
    created_by: uuid.UUID | None


class PinDependencyResponse(BaseModel):
    report_id: uuid.UUID | None = None
    title: str
    kind: Literal["answer"] | None = None
    kept_answer_id: uuid.UUID | None = None


class VerificationReviewResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    pin_id: uuid.UUID
    version_id: uuid.UUID
    version: int
    question: str
    sql: str
    semantic_layer_version: str | None
    current_semantic_layer_version: str
    semantic_version_matches: bool
    accepted_paraphrases: tuple[str, ...]
    blocking_reasons: tuple[str, ...]


class VerifyPinRequest(BaseModel):
    accepted_paraphrases: list[str] = Field(default_factory=list)


async def _require_pin_view_access(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    pin_id: uuid.UUID,
    *,
    include_deleted: bool = False,
) -> StoredPin:
    pin = await get_pin(workspace_id, pin_id, include_deleted=include_deleted)
    if pin is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Pin not found for workspace",
        )
    if not await resolve_dataset_access(
        workspace_id,
        user_id,
        pin.dataset_id,
        DatasetAccess.VIEW,
    ):
        raise PermissionDenied(f"Missing dataset access: {DatasetAccess.VIEW}")
    if pin.report_view:
        # Direct Pin endpoints expose the editable draft, even when there is
        # a published snapshot. Readers use the authorized Report endpoints.
        hosts = await _pin_dependencies(workspace_id, pin_id)
        reports = await filter_dashboard_view_access(
            workspace_id, user_id, [d for d in hosts if d.dataset_id == pin.dataset_id]
        )
        if not reports or not await resolve_dashboard_edit_access(
            workspace_id, user_id, reports[0]
        ):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Pin not found for workspace",
            )
    return pin


def _require_standalone_pin(pin: StoredPin) -> None:
    if pin.origin == "kept_answer_group":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "This visual belongs to a Kept Answer. Manage it from the saved Answer."
            ),
        )


async def _pin_dependencies(
    workspace_id: uuid.UUID,
    pin_id: uuid.UUID,
) -> list[StoredDashboard]:
    """Active reports whose layout still references this Kept Answer."""
    return await list_dashboards_for_workspace(workspace_id, pin_id=pin_id)


async def _pin_group_dependencies(
    workspace_id: uuid.UUID, pin_id: uuid.UUID
) -> list[PinDependencyResponse]:
    async with metadata_session() as session:
        rows = await session.execute(
            sa.select(
                kept_answer_groups_table.c.id,
                kept_answer_groups_table.c.title,
            )
            .select_from(
                kept_answer_group_items_table.join(
                    kept_answer_groups_table,
                    sa.and_(
                        kept_answer_group_items_table.c.workspace_id
                        == kept_answer_groups_table.c.workspace_id,
                        kept_answer_group_items_table.c.group_id
                        == kept_answer_groups_table.c.id,
                    ),
                )
            )
            .where(
                kept_answer_group_items_table.c.workspace_id == workspace_id,
                kept_answer_group_items_table.c.pin_id == pin_id,
            )
        )
        return [
            PinDependencyResponse(
                title=title,
                kind="answer",
                kept_answer_id=group_id,
            )
            for group_id, title in rows.all()
        ]


@router.get(
    "/datasets/{dataset_id}/pins",
    response_model=list[PinResponse],
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.PIN_CREATE),
        require_dataset_access(DatasetAccess.VIEW),
    ],
)
async def list_pins_endpoint(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    request: Request,
    include_deleted: bool = Query(default=False),
    include_archived: bool = Query(default=False),
) -> list[PinResponse]:
    if include_deleted:
        can_view_deleted = await resolve(
            workspace_id,
            request.state.user_id,
            Capability.VIEW_TRACE,
        )
        if not can_view_deleted:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only admins may include deleted pins",
            )

    pins = await list_pins_for_dataset(
        workspace_id,
        dataset_id,
        user_id=request.state.user_id,
        include_deleted=include_deleted,
        include_archived=include_archived,
    )
    current_semantic_layer_version = await _current_semantic_layer_version(
        workspace_id, dataset_id
    )
    return [
        _pin_response(
            pin,
            current_semantic_layer_version=current_semantic_layer_version,
        )
        for pin in pins
    ]


@router.get(
    "/pins/{pin_id}",
    response_model=PinResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.PIN_CREATE),
    ],
)
async def get_pin_endpoint(
    workspace_id: uuid.UUID,
    pin_id: uuid.UUID,
    request: Request,
) -> PinResponse:
    pin = await _require_pin_view_access(
        workspace_id,
        request.state.user_id,
        pin_id,
    )
    return await _pin_response_for(workspace_id, pin)


@router.get(
    "/pins/{pin_id}/versions",
    response_model=list[KeptAnswerVersionResponse],
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.DASHBOARD_VIEW),
    ],
)
async def list_pin_versions_endpoint(
    workspace_id: uuid.UUID,
    pin_id: uuid.UUID,
    request: Request,
) -> list[KeptAnswerVersionResponse]:
    await _require_pin_view_access(
        workspace_id,
        request.state.user_id,
        pin_id,
        include_deleted=True,
    )
    versions: tuple[StoredKeptAnswerVersion, ...] = await list_versions(
        workspace_id, pin_id
    )
    return [KeptAnswerVersionResponse.model_validate(item) for item in versions]


@router.get(
    "/pins/{pin_id}/dependencies",
    response_model=list[PinDependencyResponse],
    response_model_exclude_none=True,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.DASHBOARD_VIEW),
    ],
)
async def list_pin_dependencies_endpoint(
    workspace_id: uuid.UUID,
    pin_id: uuid.UUID,
    request: Request,
) -> list[PinDependencyResponse]:
    await _require_pin_view_access(
        workspace_id,
        request.state.user_id,
        pin_id,
        include_deleted=True,
    )
    links = await visible_report_links(workspace_id, request.state.user_id, pin_id)
    return [
        *[
            PinDependencyResponse(report_id=report_id, title=title)
            for report_id, title in links
        ],
        *await _pin_group_dependencies(workspace_id, pin_id),
    ]


@router.post(
    "/pins/{pin_id}/archive",
    response_model=PinResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.PIN_CREATE),
    ],
)
async def archive_pin_endpoint(
    workspace_id: uuid.UUID,
    pin_id: uuid.UUID,
    request: Request,
) -> PinResponse:
    pin = await _require_pin_view_access(
        workspace_id,
        request.state.user_id,
        pin_id,
    )
    _require_standalone_pin(pin)
    archive_result, archived, dependency_count = await archive_pin_if_unreferenced(
        workspace_id, pin.id
    )
    if archive_result == "in_use":
        visible = await visible_report_links(
            workspace_id, request.state.user_id, pin_id
        )
        if len(visible) != dependency_count:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This Kept Answer is in use. Ask a workspace admin for help.",
            )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Remove this Kept Answer from every report before archiving it "
                f"({count_noun(dependency_count, 'report')})."
            ),
        )
    if archive_result == "not_found" or archived is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Pin not found for workspace",
        )
    return await _pin_response_for(workspace_id, archived)


@router.post(
    "/pins/{pin_id}/unarchive",
    response_model=PinResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.PIN_CREATE),
    ],
)
async def unarchive_pin_endpoint(
    workspace_id: uuid.UUID,
    pin_id: uuid.UUID,
    request: Request,
) -> PinResponse:
    pin = await _require_pin_view_access(
        workspace_id,
        request.state.user_id,
        pin_id,
    )
    _require_standalone_pin(pin)
    restored = await unarchive_pin(workspace_id, pin_id)
    if restored is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Pin not found for workspace",
        )
    return await _pin_response_for(workspace_id, restored)


@router.delete(
    "/pins/{pin_id}/permanent",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.MANAGE_WORKSPACE),
    ],
)
async def permanently_erase_pin_endpoint(
    workspace_id: uuid.UUID,
    pin_id: uuid.UUID,
    request: Request,
) -> Response:
    pin = await _require_pin_view_access(
        workspace_id,
        request.state.user_id,
        pin_id,
        include_deleted=True,
    )
    _require_standalone_pin(pin)
    result = await permanently_erase_pin(
        workspace_id, pin_id, erased_by=request.state.user_id
    )
    if result == "not_found":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Pin not found for workspace",
        )
    if result == "not_deleted":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Move this Kept Answer to Trash before permanently erasing it.",
        )
    if result == "kept_answer_member":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "This visual belongs to a Kept Answer and cannot be erased "
                "independently."
            ),
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/pins/{pin_id}/verification",
    response_model=VerificationReviewResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.EDIT_SEMANTIC_LAYER),
    ],
)
async def get_pin_verification_endpoint(
    workspace_id: uuid.UUID,
    pin_id: uuid.UUID,
    request: Request,
) -> VerificationReviewResponse:
    await _require_pin_view_access(
        workspace_id,
        request.state.user_id,
        pin_id,
        include_deleted=True,
    )
    try:
        review: VerificationReview = await review_for_promotion(workspace_id, pin_id)
    except PinNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    return VerificationReviewResponse.model_validate(review)


@router.post(
    "/pins/{pin_id}/verify",
    response_model=PinResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.EDIT_SEMANTIC_LAYER),
    ],
)
async def verify_pin_endpoint(
    workspace_id: uuid.UUID,
    pin_id: uuid.UUID,
    body: VerifyPinRequest,
    request: Request,
) -> PinResponse:
    await _require_pin_view_access(
        workspace_id,
        request.state.user_id,
        pin_id,
    )
    try:
        pin = await promote(
            workspace_id,
            pin_id,
            user_id=request.state.user_id,
            accepted_paraphrases=body.accepted_paraphrases,
        )
    except VerificationRefused as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=exc.message,
        ) from exc
    except PinNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    return await _pin_response_for(workspace_id, pin)


@router.delete(
    "/pins/{pin_id}/verify",
    response_model=PinResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.EDIT_SEMANTIC_LAYER),
    ],
)
async def revoke_pin_verification_endpoint(
    workspace_id: uuid.UUID,
    pin_id: uuid.UUID,
    request: Request,
) -> PinResponse:
    await _require_pin_view_access(
        workspace_id,
        request.state.user_id,
        pin_id,
        include_deleted=True,
    )
    try:
        pin = await revoke(
            workspace_id,
            pin_id,
            user_id=request.state.user_id,
        )
    except PinNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    return await _pin_response_for(workspace_id, pin)


@router.patch(
    "/pins/{pin_id}",
    response_model=PinResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.PIN_CREATE),
    ],
)
async def update_pin_endpoint(
    workspace_id: uuid.UUID,
    pin_id: uuid.UUID,
    body: UpdatePinRequest,
    request: Request,
) -> PinResponse:
    previous = await _require_pin_view_access(
        workspace_id,
        request.state.user_id,
        pin_id,
    )
    _require_standalone_pin(previous)
    widget_spec: dict[str, object] | None = None
    previous_column_order: list[str] | None = None
    if body.column_order is not None:
        from backend.widgets.column_order import column_keys, reorder_widget_columns

        previous_column_order = column_keys(previous.widget_spec)
        if list(body.column_order) != previous_column_order:
            widget_spec = reorder_widget_columns(
                previous.widget_spec, body.column_order
            )
    pin = await update_pin(
        workspace_id,
        pin_id,
        title=body.title,
        refresh_paused=body.refresh_paused,
        widget_spec=widget_spec,
    )
    if pin is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Pin not found for workspace",
        )
    if body.title is not None and body.title != previous.title:
        await _record_tile_retitle_operations(
            workspace_id,
            pin_id,
            previous_title=previous.title,
            new_title=body.title,
        )
    if (
        widget_spec is not None
        and previous_column_order is not None
        and body.column_order is not None
    ):
        await _record_tile_column_reorder_operations(
            workspace_id,
            pin_id,
            tile_title=pin.title,
            previous_column_order=previous_column_order,
            new_column_order=list(body.column_order),
        )
    return await _pin_response_for(workspace_id, pin)


async def _record_tile_retitle_operations(
    workspace_id: uuid.UUID,
    pin_id: uuid.UUID,
    *,
    previous_title: str,
    new_title: str,
) -> None:
    """Record a pin rename only on Reports that still inherit its title."""
    from backend.api.authoring_workspace import record_operation_best_effort
    from backend.api.operation_summary import timeline_item
    from backend.reports.titles import title_overrides
    from backend.storage.dashboard_operations import RetitleTileOp

    pin_id_str = str(pin_id)
    for dashboard in await _pin_dependencies(workspace_id, pin_id):
        if pin_id_str in title_overrides(dashboard.layout):
            continue
        operation = RetitleTileOp(
            tile_id=pin_id_str,
            previous_title=previous_title,
            new_title=new_title,
        )
        # Best-effort per dashboard: the pin rename already committed, so a
        # recording failure on one dashboard must not 500 the request or
        # skip the remaining dashboards' timeline rows.
        await record_operation_best_effort(
            workspace_id,
            dashboard.id,
            operation,
            summary=timeline_item(operation),
            source="manual",
        )


async def _record_tile_column_reorder_operations(
    workspace_id: uuid.UUID,
    pin_id: uuid.UUID,
    *,
    tile_title: str,
    previous_column_order: list[str],
    new_column_order: list[str],
) -> None:
    """Record a manual column reorder on every dashboard showing the pin."""
    from backend.api.authoring_workspace import record_operation_best_effort
    from backend.api.operation_summary import timeline_item
    from backend.storage.dashboard_operations import ReorderTileColumnsOp

    pin_id_str = str(pin_id)
    for dashboard in await _pin_dependencies(workspace_id, pin_id):
        operation = ReorderTileColumnsOp(
            tile_id=pin_id_str,
            tile_title=tile_title,
            previous_column_order=previous_column_order,
            new_column_order=new_column_order,
        )
        await record_operation_best_effort(
            workspace_id,
            dashboard.id,
            operation,
            summary=timeline_item(operation),
            source="manual",
        )


@router.delete(
    "/pins/{pin_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.PIN_CREATE),
    ],
)
async def soft_delete_pin_endpoint(
    workspace_id: uuid.UUID,
    pin_id: uuid.UUID,
    request: Request,
) -> Response:
    pin = await _require_pin_view_access(
        workspace_id,
        request.state.user_id,
        pin_id,
    )
    _require_standalone_pin(pin)
    deleted = await soft_delete_pin(workspace_id, pin_id)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Pin not found for workspace",
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/pins/{pin_id}/restore",
    response_model=PinResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.PIN_CREATE),
    ],
)
async def restore_pin_endpoint(
    workspace_id: uuid.UUID,
    pin_id: uuid.UUID,
    request: Request,
) -> PinResponse:
    pin = await _require_pin_view_access(
        workspace_id,
        request.state.user_id,
        pin_id,
        include_deleted=True,
    )
    _require_standalone_pin(pin)
    result: RestoreResult = await restore_pin(workspace_id, pin_id)
    if result == "expired":
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="Pin can no longer be restored",
        )
    restored_pin = await get_pin(workspace_id, pin_id)
    if restored_pin is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Pin not found for workspace",
        )
    return await _pin_response_for(workspace_id, restored_pin)


@router.post(
    "/pins/{pin_id}/refresh",
    response_model=RefreshTriggerResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.PIN_CREATE),
    ],
)
async def refresh_pin_endpoint(
    workspace_id: uuid.UUID,
    pin_id: uuid.UUID,
    request: Request,
) -> RefreshTriggerResponse:
    pin = await _require_pin_view_access(
        workspace_id,
        request.state.user_id,
        pin_id,
    )
    if pin.archived_at is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Unarchive this Kept Answer before refreshing it.",
        )
    await update_pin(
        workspace_id,
        pin_id,
        last_refresh_started_at=datetime.now(UTC),
    )
    job = await enqueue(
        "refresh_pin",
        {"workspace_id": str(workspace_id), "pin_id": str(pin_id)},
    )
    return RefreshTriggerResponse(job_id=job.id)
