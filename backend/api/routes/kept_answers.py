from __future__ import annotations

import base64
import json
import uuid
from dataclasses import asdict
from datetime import datetime
from typing import Annotated, Literal

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from pydantic import AwareDatetime, BaseModel, Field

from backend.api.middleware.auth import require_workspace_scope
from backend.api.routes.pins import (
    PinResponse,
    _pin_response,
)
from backend.models.schema import (
    Dataset,
    KeptAnswerVersion,
    Pin,
    datasets_table,
    kept_answer_versions_table,
    pins_table,
)
from backend.permissions import (
    DatasetAccess,
    require_capability,
    resolve_dataset_access,
)
from backend.permissions.resolver import Capability, resolve
from backend.pin_refresh.engine import refresh_pin
from backend.query.pool import shared_customer_pool
from backend.shared.db import metadata_session
from backend.storage.datasets import build_semantic_layer_etag
from backend.storage.kept_answer_groups import (
    StoredKeptAnswerGroup,
    archive_kept_answer_group,
    delete_kept_answer_group,
    get_kept_answer_group,
    get_kept_answer_groups_in_session,
    restore_kept_answer_group,
    saved_items,
    unarchive_kept_answer_group,
)
from backend.storage.kept_answer_versions import (
    StoredKeptAnswerVersion,
    _to_stored_version,
)
from backend.storage.pins import StoredPin, to_stored_pin, visible_report_counts

router = APIRouter(prefix="/api/workspaces/{workspace_id}/kept-answers")


class KeptAnswerItemResponse(BaseModel):
    visual_id: str
    pin_id: uuid.UUID
    saved_pin_version_id: uuid.UUID
    pin: PinResponse
    recipe_version: dict[str, object]


class KeptAnswerResponse(BaseModel):
    kind: Literal["answer"] = "answer"
    id: uuid.UUID
    title: str
    dataset_id: uuid.UUID
    original_question: str
    original_markdown: str
    source_provenance: dict[str, object]
    created_at: datetime
    archived_at: datetime | None
    soft_deleted_at: datetime | None
    items: list[KeptAnswerItemResponse]


class VisualSavedItemResponse(BaseModel):
    kind: Literal["visual"] = "visual"
    pin: PinResponse


SavedLibraryItem = Annotated[
    KeptAnswerResponse | VisualSavedItemResponse,
    Field(discriminator="kind"),
]


class KeptAnswerLibraryResponse(BaseModel):
    items: list[SavedLibraryItem]
    next_cursor: str | None = None
    total_count: int
    limit: int


class SavedItemPageKey(BaseModel):
    created_at: AwareDatetime
    id: uuid.UUID
    kind: Literal["answer", "visual"]


class RefreshOutcome(BaseModel):
    visual_id: str
    pin_id: uuid.UUID
    status: str
    error: str | None = None
    pin: PinResponse | None = None


class RefreshAllResponse(BaseModel):
    kept_answer_id: uuid.UUID
    status: str
    items: list[RefreshOutcome]


async def _require_group_view(
    workspace_id: uuid.UUID, group_id: uuid.UUID, user_id: uuid.UUID
) -> StoredKeptAnswerGroup:
    group = await get_kept_answer_group(workspace_id, group_id)
    if group is None:
        raise HTTPException(status_code=404, detail="Kept Answer not found")
    if not await resolve_dataset_access(
        workspace_id, user_id, group.dataset_id, DatasetAccess.VIEW
    ):
        raise HTTPException(status_code=404, detail="Kept Answer not found")
    return group


async def _group_response(
    workspace_id: uuid.UUID, user_id: uuid.UUID, group: StoredKeptAnswerGroup
) -> KeptAnswerResponse:
    return (await _group_responses(workspace_id, user_id, [group]))[0]


async def _group_responses(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    groups: list[StoredKeptAnswerGroup],
    *,
    preloaded_pins: dict[uuid.UUID, StoredPin] | None = None,
    preloaded_versions: dict[uuid.UUID, StoredKeptAnswerVersion] | None = None,
    preloaded_semantic_versions: dict[uuid.UUID, str] | None = None,
) -> list[KeptAnswerResponse]:
    for group in groups:
        expected_visual_ids = group.source_provenance.get("visual_ids")
        actual_visual_ids = [item.visual_id for item in group.items]
        if (
            not isinstance(expected_visual_ids, list)
            or expected_visual_ids != actual_visual_ids
        ):
            raise HTTPException(
                status_code=500,
                detail="Kept Answer has missing or inconsistent saved visual items.",
            )
    all_items = [item for group in groups for item in group.items]
    if not all_items:
        return [_group_response_without_children(group) for group in groups]
    pin_ids = {item.pin_id for item in all_items}
    version_ids = {item.saved_pin_version_id for item in all_items}
    dataset_ids = {group.dataset_id for group in groups}
    if (
        preloaded_pins is None
        or preloaded_versions is None
        or preloaded_semantic_versions is None
    ):
        async with metadata_session() as session:
            pin_models = (
                (
                    await session.execute(
                        sa.select(Pin).where(
                            pins_table.c.workspace_id == workspace_id,
                            pins_table.c.id.in_(pin_ids),
                        )
                    )
                )
                .scalars()
                .all()
            )
            version_models = (
                (
                    await session.execute(
                        sa.select(KeptAnswerVersion).where(
                            kept_answer_versions_table.c.workspace_id == workspace_id,
                            kept_answer_versions_table.c.id.in_(version_ids),
                        )
                    )
                )
                .scalars()
                .all()
            )
            dataset_models = (
                (
                    await session.execute(
                        sa.select(Dataset).where(
                            datasets_table.c.workspace_id == workspace_id,
                            datasets_table.c.id.in_(dataset_ids),
                        )
                    )
                )
                .scalars()
                .all()
            )
            dashboard_counts = await visible_report_counts(
                session, workspace_id, user_id, pin_ids
            )
        pins = {
            model.id: to_stored_pin(
                model, dashboard_count=dashboard_counts.get(model.id, 0)
            )
            for model in pin_models
        }
        versions = {model.id: _to_stored_version(model) for model in version_models}
        semantic_versions = {
            dataset.id: build_semantic_layer_etag(
                schema_version=dataset.schema_version,
                semantic_layer=dataset.semantic_layer,
            )
            for dataset in dataset_models
        }
    else:
        pins = preloaded_pins
        versions = preloaded_versions
        semantic_versions = preloaded_semantic_versions
    for item in all_items:
        if item.pin_id not in pins:
            raise HTTPException(
                status_code=500, detail="Kept Answer is missing a saved visual Pin."
            )
        if item.saved_pin_version_id not in versions:
            raise HTTPException(
                status_code=500, detail="Kept Answer is missing a saved recipe version."
            )
    responses = []
    for group in groups:
        children = []
        for item in group.items:
            pin = pins[item.pin_id]
            semantic_version = semantic_versions.get(pin.dataset_id)
            if semantic_version is None:
                raise HTTPException(
                    status_code=500, detail="Dataset not found for saved visual Pin."
                )
            children.append(
                KeptAnswerItemResponse(
                    visual_id=item.visual_id,
                    pin_id=item.pin_id,
                    saved_pin_version_id=item.saved_pin_version_id,
                    pin=_pin_response(
                        pin, current_semantic_layer_version=semantic_version
                    ),
                    recipe_version=asdict(versions[item.saved_pin_version_id]),
                )
            )
        responses.append(
            KeptAnswerResponse(
                id=group.id,
                title=group.title,
                dataset_id=group.dataset_id,
                original_question=group.original_question,
                original_markdown=group.original_markdown,
                source_provenance=group.source_provenance,
                created_at=group.created_at,
                archived_at=group.archived_at,
                soft_deleted_at=group.soft_deleted_at,
                items=children,
            )
        )
    return responses


def _group_response_without_children(
    group: StoredKeptAnswerGroup,
) -> KeptAnswerResponse:
    return KeptAnswerResponse(
        id=group.id,
        title=group.title,
        dataset_id=group.dataset_id,
        original_question=group.original_question,
        original_markdown=group.original_markdown,
        source_provenance=group.source_provenance,
        created_at=group.created_at,
        archived_at=group.archived_at,
        soft_deleted_at=group.soft_deleted_at,
        items=[],
    )


def _encode_cursor(created_at: datetime, item_id: uuid.UUID, kind: str) -> str:
    raw = json.dumps(
        {"created_at": created_at.isoformat(), "id": str(item_id), "kind": kind}
    )
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def _decode_cursor(cursor: str | None) -> SavedItemPageKey | None:
    if cursor is None:
        return None
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        return SavedItemPageKey.model_validate(
            json.loads(base64.urlsafe_b64decode(padded))
        )
    except (ValueError, TypeError, json.JSONDecodeError):
        raise HTTPException(
            status_code=400, detail="Invalid saved-item cursor"
        ) from None


@router.get(
    "",
    response_model=KeptAnswerLibraryResponse,
    dependencies=[require_workspace_scope(), require_capability(Capability.PIN_CREATE)],
)
async def list_kept_answers(
    workspace_id: uuid.UUID,
    request: Request,
    dataset_id: Annotated[uuid.UUID | None, Query()] = None,
    include_archived: Annotated[bool, Query()] = False,
    include_deleted: Annotated[bool, Query()] = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str | None, Query()] = None,
) -> KeptAnswerLibraryResponse:
    if include_deleted and not await resolve(
        workspace_id, request.state.user_id, Capability.VIEW_TRACE
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only admins may include deleted saved items",
        )
    page_key = _decode_cursor(cursor)
    if dataset_id is not None:
        async with metadata_session() as session:
            dataset_exists = await session.scalar(
                sa.select(sa.literal(True)).where(
                    datasets_table.c.workspace_id == workspace_id,
                    datasets_table.c.id == dataset_id,
                )
            )
        if dataset_exists is None:
            raise HTTPException(status_code=404, detail="Dataset not found")
        candidate_datasets = [dataset_id]
    else:
        async with metadata_session() as session:
            candidate_datasets = list(
                (
                    await session.execute(
                        sa.select(datasets_table.c.id).where(
                            datasets_table.c.workspace_id == workspace_id
                        )
                    )
                )
                .scalars()
                .all()
            )
    accessible_datasets = []
    for current_dataset_id in candidate_datasets:
        if await resolve_dataset_access(
            workspace_id, request.state.user_id, current_dataset_id, DatasetAccess.VIEW
        ):
            accessible_datasets.append(current_dataset_id)
    if dataset_id is not None and not accessible_datasets:
        raise HTTPException(status_code=404, detail="Dataset not found")
    if not accessible_datasets:
        return KeptAnswerLibraryResponse(items=[], total_count=0, limit=limit)

    union = saved_items(
        workspace_id,
        accessible_datasets,
        include_archived=include_archived,
        include_deleted=include_deleted,
    )
    cursor_filter: sa.ColumnElement[bool] = sa.true()
    if page_key is not None:
        cursor_filter = sa.or_(
            union.c.created_at < page_key.created_at,
            sa.and_(
                union.c.created_at == page_key.created_at, union.c.id < page_key.id
            ),
            sa.and_(
                union.c.created_at == page_key.created_at,
                union.c.id == page_key.id,
                union.c.kind < page_key.kind,
            ),
        )
    async with metadata_session() as session:
        total_count = (
            await session.scalar(sa.select(sa.func.count()).select_from(union)) or 0
        )
        rows = (
            (
                await session.execute(
                    sa.select(union)
                    .where(cursor_filter)
                    .order_by(
                        union.c.created_at.desc(),
                        union.c.id.desc(),
                        union.c.kind.desc(),
                    )
                    .limit(limit + 1)
                )
            )
            .mappings()
            .all()
        )
    has_more = len(rows) > limit
    page_rows = rows[:limit]
    answer_ids = [row["id"] for row in page_rows if row["kind"] == "answer"]
    visual_ids = [row["id"] for row in page_rows if row["kind"] == "visual"]
    async with metadata_session() as session:
        groups = await get_kept_answer_groups_in_session(
            session, workspace_id, answer_ids, include_deleted=include_deleted
        )
        group_items = [item for group in groups for item in group.items]
        page_pin_ids_all = set(visual_ids) | {item.pin_id for item in group_items}
        page_version_ids = {item.saved_pin_version_id for item in group_items}
        pin_models = (
            (
                await session.execute(
                    sa.select(Pin).where(
                        pins_table.c.workspace_id == workspace_id,
                        pins_table.c.id.in_(page_pin_ids_all)
                        if page_pin_ids_all
                        else sa.false(),
                    )
                )
            )
            .scalars()
            .all()
        )
        version_models = (
            (
                await session.execute(
                    sa.select(KeptAnswerVersion).where(
                        kept_answer_versions_table.c.workspace_id == workspace_id,
                        kept_answer_versions_table.c.id.in_(page_version_ids)
                        if page_version_ids
                        else sa.false(),
                    )
                )
            )
            .scalars()
            .all()
        )
        semantic_models = (
            (
                await session.execute(
                    sa.select(Dataset).where(
                        datasets_table.c.workspace_id == workspace_id,
                        datasets_table.c.id.in_(
                            {row["dataset_id"] for row in page_rows}
                        ),
                    )
                )
            )
            .scalars()
            .all()
        )
        dashboard_counts = await visible_report_counts(
            session, workspace_id, request.state.user_id, page_pin_ids_all
        )
    pins = {
        model.id: to_stored_pin(
            model, dashboard_count=dashboard_counts.get(model.id, 0)
        )
        for model in pin_models
    }
    semantic = {
        d.id: build_semantic_layer_etag(
            schema_version=d.schema_version, semantic_layer=d.semantic_layer
        )
        for d in semantic_models
    }
    versions = {model.id: _to_stored_version(model) for model in version_models}
    serialized_groups = {
        item.id: item
        for item in await _group_responses(
            workspace_id,
            request.state.user_id,
            groups,
            preloaded_pins=pins,
            preloaded_versions=versions,
            preloaded_semantic_versions=semantic,
        )
    }
    items: list[SavedLibraryItem] = []
    for row in page_rows:
        item_id = row["id"]
        if row["kind"] == "answer":
            if item_id not in serialized_groups:
                raise HTTPException(
                    status_code=500,
                    detail="Kept Answer page item disappeared during serialization.",
                )
            items.append(serialized_groups[item_id])
        else:
            pin = pins.get(item_id)
            if pin is None:
                raise HTTPException(
                    status_code=500,
                    detail="Standalone saved Pin disappeared during serialization.",
                )
            items.append(
                VisualSavedItemResponse(
                    pin=_pin_response(
                        pin, current_semantic_layer_version=semantic[pin.dataset_id]
                    )
                )
            )
    next_cursor = None
    if has_more and page_rows:
        last = page_rows[-1]
        next_cursor = _encode_cursor(last["created_at"], last["id"], last["kind"])
    return KeptAnswerLibraryResponse(
        items=items, next_cursor=next_cursor, total_count=int(total_count), limit=limit
    )


@router.get(
    "/{kept_answer_id}",
    response_model=KeptAnswerResponse,
    dependencies=[require_workspace_scope(), require_capability(Capability.PIN_CREATE)],
)
async def get_kept_answer(
    workspace_id: uuid.UUID, kept_answer_id: uuid.UUID, request: Request
) -> KeptAnswerResponse:
    group = await _require_group_view(
        workspace_id, kept_answer_id, request.state.user_id
    )
    return await _group_response(workspace_id, request.state.user_id, group)


@router.post(
    "/{kept_answer_id}/archive",
    response_model=KeptAnswerResponse,
    dependencies=[require_workspace_scope(), require_capability(Capability.PIN_CREATE)],
)
async def archive_kept_answer(
    workspace_id: uuid.UUID, kept_answer_id: uuid.UUID, request: Request
) -> KeptAnswerResponse:
    await _require_group_view(workspace_id, kept_answer_id, request.state.user_id)
    group = await archive_kept_answer_group(workspace_id, kept_answer_id)
    if group is None:
        raise HTTPException(status_code=404, detail="Kept Answer not found")
    return await _group_response(workspace_id, request.state.user_id, group)


@router.post(
    "/{kept_answer_id}/unarchive",
    response_model=KeptAnswerResponse,
    dependencies=[require_workspace_scope(), require_capability(Capability.PIN_CREATE)],
)
async def unarchive_kept_answer(
    workspace_id: uuid.UUID, kept_answer_id: uuid.UUID, request: Request
) -> KeptAnswerResponse:
    await _require_group_view(workspace_id, kept_answer_id, request.state.user_id)
    group = await unarchive_kept_answer_group(workspace_id, kept_answer_id)
    if group is None:
        raise HTTPException(status_code=404, detail="Kept Answer not found")
    return await _group_response(workspace_id, request.state.user_id, group)


@router.post(
    "/{kept_answer_id}/restore",
    response_model=KeptAnswerResponse,
    dependencies=[require_workspace_scope(), require_capability(Capability.PIN_CREATE)],
)
async def restore_kept_answer(
    workspace_id: uuid.UUID, kept_answer_id: uuid.UUID, request: Request
) -> KeptAnswerResponse:
    group = await get_kept_answer_group(
        workspace_id, kept_answer_id, include_deleted=True
    )
    if group is None or not await resolve_dataset_access(
        workspace_id, request.state.user_id, group.dataset_id, DatasetAccess.VIEW
    ):
        raise HTTPException(status_code=404, detail="Kept Answer not found")
    result = await restore_kept_answer_group(workspace_id, kept_answer_id)
    if result == "expired":
        raise HTTPException(
            status_code=410, detail="Kept Answer can no longer be restored"
        )
    restored = await get_kept_answer_group(workspace_id, kept_answer_id)
    if restored is None:
        raise HTTPException(status_code=404, detail="Kept Answer not found")
    return await _group_response(workspace_id, request.state.user_id, restored)


@router.delete(
    "/{kept_answer_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[require_workspace_scope(), require_capability(Capability.PIN_CREATE)],
)
async def delete_kept_answer(
    workspace_id: uuid.UUID, kept_answer_id: uuid.UUID, request: Request
) -> Response:
    await _require_group_view(workspace_id, kept_answer_id, request.state.user_id)
    if not await delete_kept_answer_group(workspace_id, kept_answer_id):
        raise HTTPException(status_code=404, detail="Kept Answer not found")
    return Response(status_code=204)


@router.post(
    "/{kept_answer_id}/refresh",
    response_model=RefreshAllResponse,
    dependencies=[require_workspace_scope(), require_capability(Capability.PIN_CREATE)],
)
async def refresh_kept_answer(
    workspace_id: uuid.UUID, kept_answer_id: uuid.UUID, request: Request
) -> RefreshAllResponse:
    group = await _require_group_view(
        workspace_id, kept_answer_id, request.state.user_id
    )
    pool = shared_customer_pool()
    results = []
    for item in group.items:
        result = await refresh_pin(workspace_id, item.pin_id, pool=pool)
        results.append((item, result))
    pin_ids = {item.pin_id for item, _ in results}
    async with metadata_session() as session:
        pin_models = (
            (
                await session.execute(
                    sa.select(Pin).where(
                        pins_table.c.workspace_id == workspace_id,
                        pins_table.c.id.in_(pin_ids) if pin_ids else sa.false(),
                        pins_table.c.soft_deleted_at.is_(None),
                    )
                )
            )
            .scalars()
            .all()
        )
        datasets = (
            (
                await session.execute(
                    sa.select(Dataset).where(
                        datasets_table.c.workspace_id == workspace_id,
                        datasets_table.c.id.in_({pin.dataset_id for pin in pin_models}),
                    )
                )
            )
            .scalars()
            .all()
        )
        dashboard_counts = await visible_report_counts(
            session, workspace_id, request.state.user_id, pin_ids
        )
    stored_pins = {
        pin.id: to_stored_pin(pin, dashboard_count=dashboard_counts.get(pin.id, 0))
        for pin in pin_models
    }
    semantic_versions = {
        dataset.id: build_semantic_layer_etag(
            schema_version=dataset.schema_version,
            semantic_layer=dataset.semantic_layer,
        )
        for dataset in datasets
    }
    outcomes = []
    for item, result in results:
        pin = stored_pins.get(item.pin_id)
        current = None
        if pin is not None:
            semantic_version = semantic_versions.get(pin.dataset_id)
            if semantic_version is None:
                raise HTTPException(
                    status_code=500, detail="Dataset not found for saved visual Pin."
                )
            current = _pin_response(
                pin, current_semantic_layer_version=semantic_version
            )
        outcomes.append(
            RefreshOutcome(
                visual_id=item.visual_id,
                pin_id=item.pin_id,
                status=result.status,
                error=result.error,
                pin=current,
            )
        )
    overall = (
        "refreshed"
        if all(item.status == "refreshed" for item in outcomes)
        else "partial_failure"
    )
    return RefreshAllResponse(kept_answer_id=group.id, status=overall, items=outcomes)
