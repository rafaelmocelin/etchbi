from __future__ import annotations

import asyncio
import logging
import re
import uuid
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from functools import partial
from typing import Annotated, Literal, NamedTuple, NoReturn, TypeVar, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.params import Depends as DependsParam
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.agents.model_client import build_insight_client
from backend.api.authoring_workspace import (
    controls_diff_operation,
    layout_diff_operations,
    layout_pin_ids,
    load_pin_tile_info,
    record_operation_best_effort,
)
from backend.api.dashboard_hydration import (
    HydratedTile,
    hydrate_dashboard,
    reading_for_result,
    superseded_file_reading,
)
from backend.api.dashboard_list_summary import (
    DashboardListSummary,
    TilePreview,
    summarize_dashboards,
)
from backend.api.middleware.auth import require_workspace_scope
from backend.api.operation_summary import (
    timeline_item,
)
from backend.context.answer_context import answer_dataset_knowledge
from backend.jobs.queue import enqueue
from backend.models.schema import (
    Dashboard,
    DashboardVisibility,
    dashboards_table,
)
from backend.permissions import (
    DatasetAccess,
    filter_dashboard_view_access,
    log_authorization_denied,
    require_capability,
    require_dataset_access,
    resolve_dashboard_edit_access,
    resolve_dashboard_share_manage,
    resolve_dashboard_view_access,
    resolve_dataset_access,
)
from backend.permissions.dashboard_access import dashboard_access_by_id
from backend.permissions.dashboard_authoring_access import (
    can_view_dashboard_authoring,
)
from backend.permissions.dataset_access import evaluate_dataset_access
from backend.permissions.resolver import (
    Capability,
    has_capability,
    resolve,
    resolve_role,
)
from backend.pin_refresh.pin_recipe import select_widget_sql_run
from backend.pin_refresh.shape_validator import (
    PinShapeValidationError,
    without_comparison,
)
from backend.pin_refresh.widget_data_mapper import (
    COMPARISON_STATEMENT,
    remap_widget_bundle,
)
from backend.query.breakdown_slots import (
    BreakdownSpec,
    fill_breakdown,
    parse_breakdown_spec,
    selected_column,
)
from backend.query.dialect import Dialect
from backend.query.filter_values import FILTER_VALUES_CAP, build_filter_values_sql
from backend.query.period_slots import (
    FixedPeriod,
    PeriodSlotError,
    PeriodWindow,
    PresetPeriod,
    parse_period_spec,
    resolve_window,
)
from backend.query.pool import CustomerPool, shared_customer_pool
from backend.query.predicate_injector import Predicate
from backend.report_exports import (
    artifact_rows,
    encode_csv,
    encode_text_pdf,
    report_pdf_lines,
)
from backend.reports.edit import chart_suggestion_from_spec
from backend.reports.persist import (
    LayoutHint,
    default_pin_skill_version,
    persist_pin_in_session,
    persist_pin_to_dashboard,
)
from backend.reports.reading import (
    reading_request,
    save_reading,
    selection_in_words,
    window_in_words,
    write_reading,
)
from backend.reports.reading_result import public_reading_label, with_reading_result
from backend.reports.result_cache import PinRefreshResultTooLargeError
from backend.reports.titles import resolve_tile_title
from backend.reports.view_run import (
    ViewFilterError,
    anchor_date,
    effective_window,
    run_view,
    view_compares_periods,
    view_has_slots,
    view_statements,
    window_from_label,
)
from backend.semantic.latest_data_date import (
    refresh_latest_data_date,
    resolve_dataset_date_column,
)
from backend.shared.config import get_settings
from backend.shared.date_presets import DatePreset
from backend.shared.db import metadata_session
from backend.shared.errors import (
    BreakdownSlotError,
    EtchBIError,
    OperationNotFoundError,
    OperationNotUndoableError,
    OperationStateConflictError,
    PermissionDenied,
    PinResultEmptyError,
    PredicateInjectionError,
    SafetyHarnessError,
    SessionInvalidCode,
    SessionInvalidError,
    WidgetSpecError,
)
from backend.shared.text import plural
from backend.storage.conversations import (
    StoredConversationTurn,
    get_conversation,
    get_turn,
    list_turns,
    question_for_assistant_turn,
)
from backend.storage.dashboard_audit import record_event
from backend.storage.dashboard_controls import (
    DashboardControls,
    DashboardControlSelections,
)
from backend.storage.dashboard_operations import (
    AddTileOp,
    DashboardOperation,
    OperationRecord,
    OperationTimelineItem,
    RetitleDashboardOp,
    get_operation,
    list_operations,
    undo_operation,
)
from backend.storage.dashboard_sharing import (
    CreatedDashboardShareLink,
    StoredDashboardShareLink,
    StoredDashboardViewerAccess,
    create_share_link,
    list_share_links,
    list_viewer_grants,
    resolve_share_token_globally,
    revoke_share_link,
    revoke_viewer_grant,
    set_viewer_grant,
)
from backend.storage.dashboards import (
    RestoreResult,
    StoredDashboard,
    ensure_authoring_conversation,
    get_dashboard,
    list_dashboards_for_dataset,
    list_dashboards_for_workspace,
    restore_dashboard,
    set_controls,
    set_dashboard_archived,
    set_report_refresh_policy,
    set_visibility,
    soft_delete_dashboard,
    update_dashboard,
)
from backend.storage.datasets import StoredDataset, build_semantic_layer_etag
from backend.storage.datasets import get as get_dataset
from backend.storage.datasets import list_for_workspace as list_workspace_datasets
from backend.storage.kept_answer_versions import get_version
from backend.storage.pins import (
    PinDraft,
    StoredPin,
    get_pin,
)
from backend.storage.report_versions import (
    PUBLIC_REFRESH_ERROR_MESSAGE,
    PublishReadiness,
    ReportPublishRefused,
    RestoreOutcome,
    StoredReportVersion,
    compute_draft_changes,
    evaluate_publish_readiness,
    get_report_version,
    list_report_versions,
    publish_report,
    refresh_in_progress,
    refresh_published_report,
    restore_report_version,
)
from backend.widgets.from_result import widget_from_result
from backend.widgets.registry import CATALOG_VERSION, WidgetRegistry
from backend.widgets.swap import swap_options, synthesize_swap_spec

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/workspaces/{workspace_id}")

_T = TypeVar("_T")
#: Metadata sessions the report list opens at once (one per access check).
_LIST_SESSION_CONCURRENCY = 8


class TileFilter(NamedTuple):
    column: str
    values: tuple[str | None, ...]


class TileDateRange(NamedTuple):
    start: date
    end: date


class UpdateDashboardRequest(BaseModel):
    title: str | None = None
    layout: list[dict[str, object]] | None = None
    expected_version: int | None = None


class PublishReportRequest(BaseModel):
    expected_version: int = Field(ge=0)
    acknowledged_gap_keys: list[str] = Field(default_factory=list)
    acknowledge_source_outage: bool = False


class UpdateReportRefreshPolicyRequest(BaseModel):
    freshness_policy_seconds: int = Field(ge=300, le=31_536_000)
    refresh_schedule: Literal["off", "daily"]


class RestoreReportVersionRequest(BaseModel):
    expected_version: int = Field(ge=0)


class HydratedLayoutItem(BaseModel):
    item_type: str = "pin"
    i: str
    x: int
    y: int
    w: int
    h: int
    widget_override: dict[str, object] | None = None
    pin_unavailable: bool = False
    pin_title: str | None = None
    pin_title_override: str | None = None
    user_placed: bool = False
    pin_original_question: str | None = None
    pin_result_columns: list[str] = []
    widget_spec: dict[str, object] | None = None
    refresh_status: str | None = None
    last_refreshed_at: datetime | None = None
    last_refresh_error: str | None = None
    drift_status: list[str] = []
    # Provenance + trace pointer for the live-tile chrome (origin badge +
    # "view trace" deep-link). Optional so legacy pins without an origin or
    # originating turn still hydrate.
    origin: str | None = None
    source_turn_id: uuid.UUID | None = None
    source_conversation_id: uuid.UUID | None = None
    # Report views (ADR 0024): whether the Period control moves this view, its
    # default period, and what its Reading was written for.
    period_applies: bool | None = None
    period_compares: bool | None = None
    period_default: dict[str, object] | None = None
    # Report views: the breakdown declaration (options and default), or None.
    breakdown: dict[str, object] | None = None
    reading_label: dict[str, object] | None = None
    reading: str | None = None
    # Report views (RB-11): the view's own conditions on its rows, and whether
    # they differ from the report's other views.
    population: list[str] | None = None
    population_differs: bool | None = None


class DashboardOperationItem(BaseModel):
    """Compact timeline entry mirroring ``OperationTimelineItem``."""

    id: uuid.UUID
    seq: int
    op_type: str
    status: str
    summary: str
    created_at: datetime
    undoable: bool
    undone_at: datetime | None = None


class DashboardOperationsPage(BaseModel):
    items: list[DashboardOperationItem]
    next_cursor: str | None = None


class DashboardAuthoringMeta(BaseModel):
    """Authoring metadata editors need on dashboard open (PRD story 67)."""

    has_authoring_conversation: bool = False
    last_activity_at: datetime | None = None
    last_turn_failed: bool = False


class HydratedDashboardResponse(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    dataset_id: uuid.UUID
    title: str
    visibility: DashboardVisibility
    layout: list[HydratedLayoutItem]
    version: int
    soft_deleted_at: datetime | None
    archived_at: datetime | None = None
    authoring_conversation_id: uuid.UUID | None = None
    created_at: datetime
    created_by: uuid.UUID | None
    can_edit: bool = False
    can_manage_sharing: bool = False
    # Editors receive the mutable draft. Readers receive the immutable version
    # named here; draft changes after publication never enter that response.
    is_draft: bool = True
    published_version: int | None = None
    published_at: datetime | None = None
    published_last_refreshed_at: datetime | None = None
    published_refresh_error: str | None = None
    published_refresh_started_at: datetime | None = None
    published_is_stale: bool = False
    freshness_policy_seconds: int = 86_400
    refresh_schedule: Literal["off", "daily"] = "off"
    # Dataset data anchor for the "Latest data available" label; NULL until
    # the daily refresh (or a preset request) first computes it.
    latest_data_date: datetime | None = None
    # Declared control bar ({"version": 1, "period": {...}, "filters": [...]});
    # None until a report declares its Period or an editor declares filters.
    controls: dict[str, object] | None = None
    # Share-token saved view selections. Present only when opening a share link
    # that was created with active control selections attached.
    saved_view: dict[str, object] | None = None
    # Failed tile specs (ProposedTile dicts) covering a requested_section.
    # Empty list = no pending work; present after a partial build.
    pending_sections: list[dict[str, object]] = Field(default_factory=list)
    # Authoring-workspace metadata for the docked AI panel: whether an
    # authoring conversation exists, its last activity, and whether the most
    # recent AI work failed (story 67's subtle re-open prompt). Editors only.
    authoring: DashboardAuthoringMeta | None = None
    # Whether the draft differs from the current publication (title, layout,
    # controls, active Brief, or any tile's live recipe vs. what was frozen)
    # — see `backend.storage.report_versions.compute_draft_changes`. Editors
    # only; always None for a viewer (who only ever sees the publication, so
    # the question doesn't apply to what they're looking at).
    has_unpublished_changes: bool | None = None
    # Whether the editor has explicitly accepted the current title (REP-012 /
    # UX 8.1) — `dashboard.accepted_title == dashboard.title`. Editors only;
    # always None for a viewer, who never sees the draft/publish distinction.
    title_accepted: bool | None = None


class ReportVersionResponse(BaseModel):
    id: uuid.UUID
    version: int
    source_dashboard_version: int
    title: str
    layout: list[dict[str, object]]
    controls: dict[str, object] | None
    tile_snapshots: dict[str, dict[str, object]]
    acknowledged_gaps: list[dict[str, object]]
    last_refreshed_at: datetime | None
    last_refresh_error: str | None
    refresh_started_at: datetime | None
    published_at: datetime
    published_by: uuid.UUID | None
    is_current: bool


class RefreshPublishedReportResponse(BaseModel):
    status: Literal["refreshed", "failed"]
    error: str | None
    report: ReportVersionResponse


class PublishBlockerItem(BaseModel):
    code: Literal[
        "title_required",
        "invalid_artifact",
        "result_not_current",
        "cached_result_too_old",
    ]
    tile_id: str | None = None
    tile_title: str | None = None
    message: str


class PublishGapItem(BaseModel):
    key: str
    title: str | None = None
    message: str


class SourceOutageResponse(BaseModel):
    required: bool
    tile_ids: list[str]
    oldest_cached_at: datetime | None = None
    max_age_seconds: int


class RecipeChangeItem(BaseModel):
    tile_id: str
    tile_title: str | None = None
    reason: Literal["recipe_revised", "added", "removed"]


class PublishReadinessResponse(BaseModel):
    dashboard_version: int
    can_publish: bool
    blockers: list[PublishBlockerItem]
    gaps: list[PublishGapItem]
    source_outage: SourceOutageResponse
    published_version: int | None = None
    has_unpublished_changes: bool
    draft_changes: list[str]
    recipe_changes: list[RecipeChangeItem]
    # The draft's current (stripped) title, and whether it has been
    # explicitly accepted by an editor (REP-012 / UX 8.1) — lets the Publish
    # dialog render an inline title-acceptance prompt without a second call.
    title: str
    title_accepted: bool
    title_status: Literal["accepted", "needs_confirmation", "needs_name"]


class RestoreReportVersionResponse(HydratedDashboardResponse):
    """Restore response carrying the recorded operation id for Undo (REP-016)."""

    operation_id: uuid.UUID | None = None


class UndoDashboardOperationResponse(BaseModel):
    operation: DashboardOperationItem
    dashboard: HydratedDashboardResponse


class DashboardResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    dataset_id: uuid.UUID
    title: str
    layout: list[dict[str, object]]
    version: int
    soft_deleted_at: datetime | None
    archived_at: datetime | None = None
    created_at: datetime
    created_by: uuid.UUID | None
    authoring_conversation_id: uuid.UUID | None = None


class ReportConversationResponse(BaseModel):
    conversation_id: uuid.UUID


class DashboardTilePreview(BaseModel):
    """One slot in a gallery card's mini layout preview.

    ``kind``/``title`` are null when the layout item points at a missing or
    soft-deleted pin — the slot still renders (from x/y/w/h) as an empty
    placeholder rather than being dropped.
    """

    kind: str | None = None
    title: str | None = None
    x: int
    y: int
    w: int
    h: int


class DashboardListItemResponse(DashboardResponse):
    """``DashboardResponse`` enriched for the Dashboards gallery redesign.

    Adds the metadata the gallery needs to group named "reports" vs
    untitled drafts and render a mini layout preview per card, computed in
    batch by ``backend.api.dashboard_list_summary.summarize_dashboards``.
    """

    visibility: DashboardVisibility
    tile_count: int
    last_edited_at: datetime
    needs_attention: bool = False
    tile_previews: list[DashboardTilePreview] = Field(default_factory=list)


class SharedDashboardListItem(BaseModel):
    id: uuid.UUID
    dataset_id: uuid.UUID
    title: str
    table_name: str
    visibility: DashboardVisibility
    version: int


class UpdateDashboardVisibilityRequest(BaseModel):
    visibility: DashboardVisibility


class DashboardShareViewerResponse(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str
    role: str
    has_viewer_grant: bool
    has_dataset_access: bool


class DashboardShareLinkResponse(BaseModel):
    id: uuid.UUID
    created_at: datetime
    expires_at: datetime | None
    share_url: str | None = None
    saved_view: dict[str, object] | None = None


class DashboardSharesResponse(BaseModel):
    viewers: list[DashboardShareViewerResponse]
    links: list[DashboardShareLinkResponse]


class CreateDashboardShareLinkRequest(BaseModel):
    saved_view: DashboardControlSelections | None = None


class SwapOptionResponse(BaseModel):
    widget: str
    compatible: bool
    reason: str | None = None


class SwapOptionsResponse(BaseModel):
    options: list[SwapOptionResponse]


class SwapTileWidgetRequest(BaseModel):
    target_widget: str


class FilterValuesResponse(BaseModel):
    column: str
    # JSON null means SQL NULL. The empty string is an ordinary selection.
    values: list[str | None]
    truncated: bool


def build_customer_pool() -> CustomerPool:
    return shared_customer_pool()


async def _authoring_meta(
    workspace_id: uuid.UUID,
    dashboard: StoredDashboard,
) -> DashboardAuthoringMeta:
    """Panel-open metadata: durable conversation, last activity, last failure.

    ``last_turn_failed`` is True when the most recent assistant turn ended
    incomplete or the most recent recorded operation failed — the signal
    behind story 67's "continue unresolved authoring" prompt.
    """
    has_conversation = dashboard.authoring_conversation_id is not None
    last_activity: datetime | None = None
    last_turn_failed = False
    if dashboard.authoring_conversation_id is not None:
        turns = await list_turns(workspace_id, dashboard.authoring_conversation_id)
        if turns:
            last_activity = turns[-1].created_at
            assistant_turns = [t for t in turns if t.role == "assistant"]
            if assistant_turns and assistant_turns[-1].state == "incomplete":
                last_turn_failed = True
    operations, _cursor = await list_operations(workspace_id, dashboard.id, limit=1)
    if operations:
        latest = operations[0]
        if last_activity is None or latest.created_at > last_activity:
            last_activity = latest.created_at
        if latest.status == "failed":
            last_turn_failed = True
    return DashboardAuthoringMeta(
        has_authoring_conversation=has_conversation,
        last_activity_at=last_activity,
        last_turn_failed=last_turn_failed,
    )


def _visible_controls(
    controls: dict[str, object] | None,
    dashboard_id: uuid.UUID,
    dataset: StoredDataset | None,
) -> dict[str, object] | None:
    """Older file drafts and publications declared their date column twice."""
    if (
        not controls
        or not controls.get("period")
        or not dataset
        or not dataset.file_source
    ):
        return controls
    marker = dataset.file_source.get("whole_file_report")
    if not isinstance(marker, dict) or marker.get("id") != str(dashboard_id):
        return controls
    filters = controls.get("filters")
    columns = dataset.file_source.get("columns")
    if not isinstance(filters, list) or not isinstance(columns, list):
        return controls
    dates = [
        c.get("name")
        for c in columns
        if isinstance(c, dict) and c.get("data_type") in {"date", "timestamp"}
    ]
    if len(dates) != 1:
        return controls
    # Only the generated declaration omitted depends_on. Keep author edits.
    redundant = {"column": dates[0], "kind": "multi_select"}
    return {**controls, "filters": [f for f in filters if f != redundant]}


async def _to_hydrated(
    workspace_id: uuid.UUID,
    dashboard: StoredDashboard,
    *,
    can_edit: bool = False,
    can_view_authoring: bool = False,
    can_manage_sharing: bool = False,
    saved_view: dict[str, object] | None = None,
) -> HydratedDashboardResponse:
    tiles = await hydrate_dashboard(
        workspace_id, dashboard.dataset_id, dashboard.layout
    )
    dataset = await get_dataset(workspace_id, dashboard.dataset_id)
    publication = (
        await get_report_version(workspace_id, dashboard.id)
        if dashboard.published_version_id is not None
        else None
    )
    has_unpublished_changes: bool | None = None
    if can_edit:
        draft_changes = await compute_draft_changes(workspace_id, dashboard.id)
        has_unpublished_changes = draft_changes.has_unpublished_changes
    return HydratedDashboardResponse(
        id=dashboard.id,
        workspace_id=dashboard.workspace_id,
        dataset_id=dashboard.dataset_id,
        title=dashboard.title,
        visibility=dashboard.visibility,
        layout=[_tile_to_item(t) for t in tiles],
        version=dashboard.version,
        soft_deleted_at=dashboard.soft_deleted_at,
        archived_at=dashboard.archived_at,
        authoring_conversation_id=dashboard.authoring_conversation_id,
        created_at=dashboard.created_at,
        created_by=dashboard.created_by,
        can_edit=can_edit,
        can_manage_sharing=can_manage_sharing,
        is_draft=True,
        published_version=publication.version if publication is not None else None,
        published_at=publication.published_at if publication is not None else None,
        published_last_refreshed_at=(
            publication.last_refreshed_at if publication is not None else None
        ),
        published_refresh_error=(
            publication.last_refresh_error if publication is not None else None
        ),
        published_refresh_started_at=(
            publication.refresh_started_at if publication is not None else None
        ),
        published_is_stale=(
            _report_is_stale(dashboard, publication)
            if publication is not None
            else False
        ),
        freshness_policy_seconds=dashboard.freshness_policy_seconds,
        refresh_schedule=dashboard.refresh_schedule,
        latest_data_date=dataset.latest_data_date if dataset is not None else None,
        controls=_visible_controls(dashboard.controls, dashboard.id, dataset),
        saved_view=saved_view,
        # Only expose authoring metadata to editors — share-link viewers
        # can't act on pending sections and don't need the payload.
        pending_sections=(list(dashboard.pending_sections) if can_edit else []),
        authoring=(
            await _authoring_meta(workspace_id, dashboard)
            if can_view_authoring
            else None
        ),
        has_unpublished_changes=has_unpublished_changes,
        title_accepted=(
            (dashboard.accepted_title == dashboard.title) if can_edit else None  # type: ignore[attr-defined]
        ),
    )


def _snapshot_uuid(value: object) -> uuid.UUID | None:
    if value is None:
        return None
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


def _snapshot_int(value: object, default: int) -> int:
    if isinstance(value, (int, float)):
        return int(value)
    return default


def _published_layout_item(
    item: dict[str, object],
    report: StoredReportVersion,
    file_source: dict[str, object] | None = None,
) -> HydratedLayoutItem:
    tile_id = str(item.get("i", ""))
    snapshot = report.tile_snapshots.get(tile_id, {})
    result = report.results.get(tile_id)
    result_available = result is not None and result.kept_answer_version_id is not None
    widget_override = item.get("widget_override")
    if item.get("item_type") == "decoration":
        spec = snapshot.get("widget_spec")
        if not isinstance(spec, dict):
            raw_spec = item.get("widget_spec")
            spec = raw_spec if isinstance(raw_spec, dict) else None
        return HydratedLayoutItem(
            item_type="decoration",
            i=tile_id,
            x=_snapshot_int(item.get("x", 0), 0),
            y=_snapshot_int(item.get("y", 0), 0),
            w=_snapshot_int(item.get("w", 12), 12),
            h=_snapshot_int(item.get("h", 2), 2),
            widget_spec=spec,
        )

    rows = result.result_rows if result_available and result is not None else None
    result_columns = list(rows[0]) if rows else []
    frozen_widget = (
        result.widget_spec if result_available and result is not None else None
    )
    effective_widget = (
        dict(widget_override)
        if result_available and isinstance(widget_override, dict)
        else frozen_widget
    )
    snapshot_period_default = snapshot.get("period_default")
    snapshot_breakdown = snapshot.get("breakdown")
    reading, label = reading_for_result(
        snapshot.get("prose"),
        snapshot.get("reading_label"),
        snapshot_period_default,
        file_source,
        result.refreshed_at if result else None,
        rows,
    )
    snapshot_period_applies = snapshot.get("period_applies")
    snapshot_period_compares = snapshot.get("period_compares")
    snapshot_population = snapshot.get("population")
    snapshot_population_differs = snapshot.get("population_differs")
    return HydratedLayoutItem(
        item_type="pin",
        i=tile_id,
        x=_snapshot_int(item.get("x", 0), 0),
        y=_snapshot_int(item.get("y", 0), 0),
        w=_snapshot_int(item.get("w", 6), 6),
        h=_snapshot_int(item.get("h", 4), 4),
        widget_override=(
            dict(widget_override) if isinstance(widget_override, dict) else None
        ),
        pin_unavailable=not result_available or effective_widget is None,
        pin_title=(
            str(snapshot["pin_title"])
            if isinstance(snapshot.get("pin_title"), str)
            else None
        ),
        pin_original_question=(
            str(snapshot["pin_original_question"])
            if isinstance(snapshot.get("pin_original_question"), str)
            else None
        ),
        pin_result_columns=result_columns,
        widget_spec=effective_widget,
        refresh_status=(
            "failed" if result is not None and result.refresh_error else "ok"
        ),
        last_refreshed_at=(result.refreshed_at if result is not None else None),
        # REP-019 privacy: this is the read-only published/viewer projection
        # (the only caller of `_published_layout_item`) — never the raw
        # driver text, which can carry the customer DB host/port and
        # internal pin/tile ids (see `PUBLIC_REFRESH_ERROR_MESSAGE`).
        # Editors read the detail from `_to_hydrated`'s draft path instead.
        last_refresh_error=(
            PUBLIC_REFRESH_ERROR_MESSAGE
            if result is not None and result.refresh_error
            else None
        ),
        origin=(
            str(snapshot["origin"]) if isinstance(snapshot.get("origin"), str) else None
        ),
        source_turn_id=_snapshot_uuid(snapshot.get("source_turn_id")),
        source_conversation_id=_snapshot_uuid(snapshot.get("source_conversation_id")),
        period_applies=(
            snapshot_period_applies
            if isinstance(snapshot_period_applies, bool)
            else None
        ),
        period_compares=(
            snapshot_period_compares
            if isinstance(snapshot_period_compares, bool)
            else None
        ),
        period_default=(
            dict(snapshot_period_default)
            if isinstance(snapshot_period_default, dict)
            else None
        ),
        breakdown=(
            dict(snapshot_breakdown) if isinstance(snapshot_breakdown, dict) else None
        ),
        reading_label=label,
        reading=reading,
        population=(
            [str(condition) for condition in snapshot_population]
            if isinstance(snapshot_population, list)
            else None
        ),
        population_differs=(
            snapshot_population_differs
            if isinstance(snapshot_population_differs, bool)
            else None
        ),
    )


async def _to_published_hydrated(
    workspace_id: uuid.UUID,
    dashboard: StoredDashboard,
    report: StoredReportVersion,
    *,
    can_manage_sharing: bool,
    saved_view: dict[str, object] | None,
) -> HydratedDashboardResponse:
    dataset = await get_dataset(workspace_id, dashboard.dataset_id)
    return HydratedDashboardResponse(
        id=dashboard.id,
        workspace_id=dashboard.workspace_id,
        dataset_id=dashboard.dataset_id,
        title=report.title,
        visibility=dashboard.visibility,
        layout=[
            _published_layout_item(
                item, report, dataset.file_source if dataset else None
            )
            for item in report.layout
        ],
        version=report.source_dashboard_version,
        soft_deleted_at=dashboard.soft_deleted_at,
        archived_at=dashboard.archived_at,
        authoring_conversation_id=None,
        created_at=dashboard.created_at,
        created_by=dashboard.created_by,
        can_edit=False,
        can_manage_sharing=can_manage_sharing,
        is_draft=False,
        published_version=report.version,
        published_at=report.published_at,
        published_last_refreshed_at=report.last_refreshed_at,
        # REP-019 privacy: `_to_published_hydrated` is only ever reached for
        # a non-editor (see `_hydrate_for_user`) — the detailed driver text
        # stays on the editor's `_to_hydrated` draft path.
        published_refresh_error=(
            PUBLIC_REFRESH_ERROR_MESSAGE if report.last_refresh_error else None
        ),
        published_refresh_started_at=report.refresh_started_at,
        published_is_stale=_report_is_stale(dashboard, report),
        freshness_policy_seconds=dashboard.freshness_policy_seconds,
        refresh_schedule=dashboard.refresh_schedule,
        latest_data_date=dataset.latest_data_date if dataset is not None else None,
        controls=_visible_controls(report.controls, dashboard.id, dataset),
        saved_view=saved_view,
        pending_sections=[],
        authoring=None,
    )


def _to_report_version_response(
    report: StoredReportVersion,
    *,
    current_id: uuid.UUID | None,
) -> ReportVersionResponse:
    return ReportVersionResponse(
        id=report.id,
        version=report.version,
        source_dashboard_version=report.source_dashboard_version,
        title=report.title,
        layout=report.layout,
        controls=report.controls,
        tile_snapshots=report.tile_snapshots,
        acknowledged_gaps=report.acknowledged_gaps,
        last_refreshed_at=report.last_refreshed_at,
        last_refresh_error=report.last_refresh_error,
        refresh_started_at=report.refresh_started_at,
        published_at=report.published_at,
        published_by=report.published_by,
        is_current=report.id == current_id,
    )


def _tile_to_item(tile: HydratedTile) -> HydratedLayoutItem:
    return HydratedLayoutItem(
        item_type=tile.item_type,
        i=tile.i,
        x=tile.x,
        y=tile.y,
        w=tile.w,
        h=tile.h,
        widget_override=tile.widget_override,
        pin_unavailable=tile.pin_unavailable,
        pin_title=tile.pin_title,
        pin_title_override=tile.pin_title_override,
        user_placed=tile.user_placed,
        pin_original_question=tile.pin_original_question,
        pin_result_columns=tile.pin_result_columns,
        widget_spec=tile.widget_spec,
        refresh_status=tile.refresh_status,
        last_refreshed_at=tile.last_refreshed_at,
        last_refresh_error=tile.last_refresh_error,
        drift_status=tile.drift_status,
        origin=tile.origin,
        source_turn_id=tile.source_turn_id,
        source_conversation_id=tile.source_conversation_id,
        period_applies=tile.period_applies,
        period_compares=tile.period_compares,
        period_default=tile.period_default,
        breakdown=tile.breakdown,
        reading_label=tile.reading_label,
        reading=tile.reading,
        population=tile.population,
        population_differs=tile.population_differs,
    )


def _to_dashboard_share_viewer_response(
    member: StoredDashboardViewerAccess,
) -> DashboardShareViewerResponse:
    return DashboardShareViewerResponse(
        id=member.user_id,
        email=member.email,
        display_name=member.display_name,
        role=member.role.value,
        has_viewer_grant=member.has_viewer_grant,
        has_dataset_access=evaluate_dataset_access(
            member.role.value,
            admin_only=member.dataset_admin_only,
            can_view=member.dataset_can_view,
            can_chat=member.dataset_can_chat,
            access=DatasetAccess.VIEW,
        ),
    )


def _to_dashboard_share_link_response(
    link: StoredDashboardShareLink | CreatedDashboardShareLink,
    *,
    share_url: str | None = None,
) -> DashboardShareLinkResponse:
    return DashboardShareLinkResponse(
        id=link.id,
        created_at=link.created_at,
        expires_at=link.expires_at,
        share_url=share_url,
        saved_view=link.saved_view,
    )


def _report_is_stale(
    dashboard: StoredDashboard,
    report: StoredReportVersion,
    *,
    now: datetime | None = None,
) -> bool:
    refreshed_at = report.last_refreshed_at or report.published_at
    return (now or datetime.now(UTC)) - refreshed_at >= timedelta(
        seconds=dashboard.freshness_policy_seconds
    )


async def _enqueue_open_refresh(
    dashboard: StoredDashboard,
    report: StoredReportVersion,
    *,
    requested_by: uuid.UUID | None,
) -> None:
    # A refresh_started_at marker left by an interrupted refresh (worker
    # kill, process crash — nothing ran to clear it) must not permanently
    # suppress the open-time background refresh; only a genuinely live
    # marker does.
    if refresh_in_progress(report.refresh_started_at) or not _report_is_stale(
        dashboard, report
    ):
        return
    now = datetime.now(UTC)
    bucket = int(now.timestamp()) // dashboard.freshness_policy_seconds
    job_id = uuid.uuid5(
        uuid.NAMESPACE_URL,
        f"https://etchbi.local/jobs/report-open-refresh/{report.id}/{bucket}",
    )
    try:
        await enqueue(
            "refresh_published_report",
            {
                "workspace_id": str(dashboard.workspace_id),
                "dashboard_id": str(dashboard.id),
                "requested_by": str(requested_by) if requested_by is not None else None,
            },
            job_id=job_id,
        )
    except IntegrityError:
        pass


async def _hydrate_for_user(
    workspace_id: uuid.UUID,
    dashboard: StoredDashboard,
    *,
    user_id: uuid.UUID | None,
    saved_view: dict[str, object] | None = None,
    share_token: str | None = None,
    force_published: bool = False,
) -> HydratedDashboardResponse:
    can_edit = False
    can_manage_sharing = False
    can_view_authoring = False
    # A share link opens the report for reading: the member's own edit and
    # sharing rights never ride on a share-token request.
    if user_id is not None and share_token is None:
        can_edit = await resolve_dashboard_edit_access(workspace_id, user_id, dashboard)
        can_manage_sharing = can_edit
        if can_edit:
            can_view_authoring = await can_view_dashboard_authoring(
                workspace_id=workspace_id,
                user_id=user_id,
                dashboard=dashboard,
            )
    # Readers and editors previewing the publication always see a snapshot.
    # No share link can expose the working copy, even before version 1.
    if force_published or not can_edit:
        published = await get_report_version(workspace_id, dashboard.id)
        if published is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Dashboard not found",
            )
        await _enqueue_open_refresh(dashboard, published, requested_by=user_id)
        return await _to_published_hydrated(
            workspace_id,
            dashboard,
            published,
            can_manage_sharing=can_manage_sharing,
            saved_view=saved_view,
        )
    hydrated = await _to_hydrated(
        workspace_id,
        dashboard,
        can_edit=can_edit,
        can_view_authoring=can_view_authoring,
        can_manage_sharing=can_manage_sharing,
        saved_view=saved_view,
    )
    if dashboard.published_version_id is not None:
        publication = await get_report_version(workspace_id, dashboard.id)
        if publication is not None:
            await _enqueue_open_refresh(dashboard, publication, requested_by=user_id)
    return hydrated


def _sanitize_hydrated_response_for_public_share(
    response: HydratedDashboardResponse,
) -> HydratedDashboardResponse:
    """Strip internal identifiers a share-link read must not disclose.

    ``_to_hydrated``/``_tile_to_item`` are shared with the direct path, where
    ``created_by`` (who authored the Dashboard) and each tile's
    ``source_turn_id``/``source_conversation_id`` (which Chat turn/
    conversation produced it) are legitimate for a member who can see the
    Dataset. A share link opens for any member of the Workspace, including one
    with no access to the Dataset, so a share-token read must not carry them.

    This is the ONLY narrowing seam: it is applied once, here, to the
    response already built by ``_hydrate_for_user``/``_to_hydrated``, and
    only when a share token resolved the request. Responses built from the
    exact same helpers without a token are returned untouched.
    """
    return response.model_copy(
        update={
            "created_by": None,
            "layout": [
                item.model_copy(
                    update={
                        "source_turn_id": None,
                        "source_conversation_id": None,
                    }
                )
                for item in response.layout
            ],
        }
    )


class _NonEnumeratingShareDenial(HTTPException):
    """The one stable response for every unusable share token.

    Unknown token, revoked link, expired link, soft-deleted Dashboard, and a
    resolved dashboard_id that does not match the caller's path all raise
    this SAME 404. See ``resolve_share_token_globally`` and the module-level
    note near ``_resolve_public_share_scope`` for why 404 (not 410) was
    chosen and why the reasons are never distinguished in the response.
    """

    def __init__(self) -> None:
        super().__init__(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dashboard not found",
        )


async def _resolve_public_share_scope(
    dashboard_id: uuid.UUID,
    *,
    share_token: str | None,
) -> tuple[uuid.UUID | None, dict[str, object] | None]:
    """Resolve ``share_token`` GLOBALLY and validate it against ``dashboard_id``.

    Returns ``(None, None)`` when no token was supplied, so callers fall back
    to their own (authenticated) workspace_id path param unchanged. When a
    token IS supplied, resolution never consults the caller-supplied
    workspace_id at all — only the token's hash decides which Workspace owns
    it (``resolve_share_token_globally``). The path's dashboard_id is then
    checked against the resolved one; this is the only path-supplied value
    that still participates, and a mismatch is denied identically to an
    invalid token (non-enumerating: a caller can never tell whether the
    token was wrong or merely pointed at a different Dashboard).

    404 vs 410: a revoked-but-once-valid link disclosing 410 ("gone") would
    itself tell an outsider the token was real at some point — that is
    enumeration. Every denial reason (unknown / revoked / expired / deleted
    Dashboard / dashboard_id mismatch) therefore collapses to the same 404
    "not found", matching how an unrelated, never-issued token behaves.
    """
    if not share_token:
        return None, None

    context = await resolve_share_token_globally(share_token)
    if context is None or context.dashboard_id != dashboard_id:
        raise _NonEnumeratingShareDenial()

    return context.workspace_id, context.saved_view


async def _require_dashboard_read_user_id(
    request: Request,
    workspace_id: uuid.UUID,
    *,
    share_token: str | None,
) -> uuid.UUID:
    """The same require_capability(DASHBOARD_VIEW) check, hand-rolled because
    this read path also accepts a share token and so cannot be expressed as a
    plain ``dependencies=[...]`` gate.

    A share token never replaces a session (ADR 0011, amended 2026-10-01): the
    caller must be signed in, and ``workspace_id`` here is the token's own
    Workspace (resolved by ``_resolve_public_share_scope``), not the session's
    active one. A signed-in caller who is not a member of it gets the same
    non-enumerating 404 as a bad token.

    UX-016: mirrors `require_capability`'s split between "no active
    membership at all" (session dead — `SessionInvalidError`, typed 401) and
    "an active member whose role lacks this capability" (ordinary
    `PermissionDenied`, 403) rather than collapsing both into one denial —
    this read path (dashboard GET, tile data, filter values) is exactly the
    "revoked member keeps browsing" surface the finding names.
    """
    request_user_id = getattr(request.state, "user_id", None)
    request_workspace_id = getattr(request.state, "workspace_id", None)
    if request_user_id is None or request_workspace_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing auth context",
        )
    if share_token:
        if await resolve_role(workspace_id, request_user_id) is None:
            raise _NonEnumeratingShareDenial()
        return cast(uuid.UUID, request_user_id)
    if request_workspace_id != workspace_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Workspace path does not match authenticated workspace",
        )

    role = await resolve_role(workspace_id, request_user_id)
    if role is None:
        log_authorization_denied(
            action=f"require_capability:{Capability.DASHBOARD_VIEW.value}",
            required_workspace_capability=Capability.DASHBOARD_VIEW,
            route_category="route",
        )
        raise SessionInvalidError(
            SessionInvalidCode.MEMBERSHIP_REVOKED,
            "Membership in this Workspace was revoked.",
        )
    if not has_capability(role, Capability.DASHBOARD_VIEW):
        log_authorization_denied(
            action=f"require_capability:{Capability.DASHBOARD_VIEW.value}",
            required_workspace_capability=Capability.DASHBOARD_VIEW,
            route_category="route",
        )
        raise PermissionDenied(f"Missing capability: {Capability.DASHBOARD_VIEW}")
    return cast(uuid.UUID, request_user_id)


async def _get_dashboard_with_view_access(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID | None,
    dashboard_id: uuid.UUID,
    *,
    include_deleted: bool = False,
    share_token: str | None = None,
    share_link: StoredDashboardShareLink | None = None,
) -> StoredDashboard:
    dashboard = await get_dashboard(
        workspace_id,
        dashboard_id,
        include_deleted=include_deleted,
    )
    if dashboard is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dashboard not found for workspace",
        )
    if not await resolve_dashboard_view_access(
        workspace_id,
        user_id,
        dashboard,
        share_token=share_token,
        share_link=share_link,
    ):
        if share_token is not None:
            raise _NonEnumeratingShareDenial()
        raise PermissionDenied("Missing dashboard access")
    return dashboard


async def _require_dashboard_share_manage(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    dashboard_id: uuid.UUID,
) -> StoredDashboard:
    dashboard = await _get_dashboard_with_view_access(
        workspace_id,
        user_id,
        dashboard_id,
    )
    if not await resolve_dashboard_share_manage(workspace_id, user_id, dashboard):
        raise PermissionDenied("Missing dashboard share-management access")
    return dashboard


async def _load_tile_pin(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID | None,
    dashboard_id: uuid.UUID,
    tile_id: str,
    *,
    share_token: str | None = None,
) -> tuple[StoredDashboard, dict[str, object], StoredPin]:
    dashboard = await _get_dashboard_with_view_access(
        workspace_id,
        user_id,
        dashboard_id,
        share_token=share_token,
    )

    tile = next(
        (item for item in dashboard.layout if str(item.get("i")) == tile_id),
        None,
    )
    if tile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tile not found on dashboard",
        )

    try:
        pin_id = uuid.UUID(tile_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tile pin not found for dashboard",
        ) from exc

    pin = await get_pin(workspace_id, pin_id)
    if pin is None or pin.dataset_id != dashboard.dataset_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tile pin not found for dashboard",
        )

    return dashboard, tile, pin


def _tile_source_spec(
    tile: dict[str, object],
    pin: StoredPin,
) -> dict[str, object]:
    widget_override = tile.get("widget_override")
    if isinstance(widget_override, dict):
        return widget_override
    return pin.widget_spec


async def _load_published_tile_pin(
    workspace_id: uuid.UUID,
    dashboard: StoredDashboard,
    tile_id: str,
    *,
    report_override: StoredReportVersion | None = None,
) -> tuple[StoredDashboard, dict[str, object], StoredPin]:
    """Resolve a reader's tile from the publication, never the draft Pin head."""
    report = report_override or await get_report_version(workspace_id, dashboard.id)
    if report is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dashboard not found",
        )
    tile = next(
        (item for item in report.layout if str(item.get("i")) == tile_id),
        None,
    )
    result = report.results.get(tile_id)
    snapshot = report.tile_snapshots.get(tile_id, {})
    if tile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tile not found on dashboard",
        )
    if result is None or result.kept_answer_version_id is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Published tile is unavailable until the report is republished",
        )
    try:
        pin_id = uuid.UUID(tile_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tile pin not found for dashboard",
        ) from exc
    pin = await get_pin(workspace_id, pin_id, include_deleted=True)
    version = await get_version(workspace_id, result.kept_answer_version_id)
    if pin is None or version is None or version.pin_id != pin_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Published tile is unavailable until the report is republished",
        )

    frozen_pin = replace(
        pin,
        title=(
            str(snapshot["pin_title"])
            if isinstance(snapshot.get("pin_title"), str)
            else pin.title
        ),
        original_question=(
            str(snapshot["pin_original_question"])
            if isinstance(snapshot.get("pin_original_question"), str)
            else pin.original_question
        ),
        sql=version.sql,
        widget_spec=(result.widget_spec or version.widget_spec),
        widget_catalog_version=version.widget_catalog_version,
        skill_version=version.skill_version,
        time_reference_mode=version.time_reference_mode,
        last_refreshed_at=result.refreshed_at,
        last_refresh_started_at=None,
        last_result_rows=result.result_rows,
        last_refresh_error=result.refresh_error,
        consecutive_failures=1 if result.refresh_error else 0,
        refresh_paused=False,
        semantic_layer_version=version.semantic_layer_version,
        statements=version.statements,
        period_default=_frozen_json(snapshot, "period_default", pin.period_default),
        breakdown=_frozen_json(snapshot, "breakdown", pin.breakdown),
        reading_label=_frozen_json(snapshot, "reading_label", pin.reading_label),
        current_version_id=version.id,
        last_result_version_id=version.id,
    )
    frozen_dashboard = replace(
        dashboard,
        title=report.title,
        layout=report.layout,
        controls=report.controls,
    )
    return frozen_dashboard, tile, frozen_pin


def _frozen_json(
    snapshot: Mapping[str, object],
    key: str,
    fallback: dict[str, object] | None,
) -> dict[str, object] | None:
    """A JSON object frozen in a tile snapshot, else the live pin's value."""
    value = snapshot.get(key)
    return dict(value) if isinstance(value, dict) else fallback


def _parse_tile_breakdowns(raw: list[str]) -> dict[str, str]:
    """Parse repeated ``breakdowns=<tile_id>:<column>`` params, one per tile."""
    chosen: dict[str, str] = {}
    for item in raw:
        tile_id, sep, column = item.partition(":")
        if not sep or not tile_id.strip() or not column.strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="breakdowns must be tile_id:column pairs.",
            )
        chosen[tile_id.strip()] = column.strip()
    return chosen


def _parse_tile_filters(raw_filters: list[str]) -> list[TileFilter]:
    """Parse repeated ``filters=column:value`` params into per-column filters.

    Repeated occurrences of the same column merge into one multi-value filter
    (IN semantics); a single occurrence keeps scalar equality semantics.
    """
    values_by_column: dict[str, list[str | None]] = {}
    for raw_filter in raw_filters:
        # Only identifiers are trimmed. Whitespace and empty strings are
        # data. The leading colon reserves a distinct spelling for SQL NULL.
        value: str | None
        if raw_filter.startswith(":missing:"):
            column, sep, value = raw_filter.removeprefix(":missing:"), ":", None
        else:
            column, sep, value = raw_filter.partition(":")
        column = column.strip()
        if not sep or not column or "\x00" in raw_filter:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid filter. Expected filters=column:value.",
            )
        column_values = values_by_column.setdefault(column, [])
        if value not in column_values:
            column_values.append(value)
    return [
        TileFilter(column=column, values=tuple(values))
        for column, values in values_by_column.items()
    ]


def _get_semantic_column_names(
    semantic_layer: dict[str, object] | None,
) -> frozenset[str]:
    if not isinstance(semantic_layer, dict):
        return frozenset()
    columns = semantic_layer.get("columns")
    if not isinstance(columns, list):
        return frozenset()
    names: list[str] = []
    for col in columns:
        if isinstance(col, dict):
            name = col.get("name")
            if isinstance(name, str):
                names.append(name)
    return frozenset(names)


def _dedupe_columns(columns: list[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for column in columns:
        if column in seen:
            continue
        seen.add(column)
        ordered.append(column)
    return ordered


def _normalized_reading_filters(
    raw: object,
) -> tuple[tuple[str, frozenset[str | None]], ...]:
    """Canonical population selection stored on a Reading label.

    Older labels may omit filters; malformed entries are ignored so legacy
    Readings remain readable. Filter and value order, and duplicate values,
    have no semantic effect on the selection.
    """
    if not isinstance(raw, list):
        return ()
    by_column: dict[str, set[str | None]] = {}
    for item in raw:
        if not isinstance(item, dict):
            continue
        column = item.get("column")
        values = item.get("values")
        if not isinstance(column, str) or not column or not isinstance(values, list):
            continue
        normalized_values = {
            value for value in values if isinstance(value, str) or value is None
        }
        if normalized_values:
            by_column.setdefault(column, set()).update(normalized_values)
    return tuple(
        (column, frozenset(values)) for column, values in sorted(by_column.items())
    )


def _build_dimension_predicates(filters: list[TileFilter]) -> list[Predicate]:
    return [
        Predicate(column=item.column, op="=", value=item.values[0])
        if len(item.values) == 1 and item.values[0] is not None
        else Predicate(column=item.column, op="in", values=item.values)
        for item in filters
    ]


def _parse_date_range(raw_date_range: str | None) -> TileDateRange | None:
    if raw_date_range is None or raw_date_range == "":
        return None

    start_raw, sep, end_raw = raw_date_range.partition(":")
    if sep == "":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid date_range. Expected date_range=YYYY-MM-DD:YYYY-MM-DD.",
        )

    try:
        start = date.fromisoformat(start_raw)
        end = date.fromisoformat(end_raw)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid date_range. Expected date_range=YYYY-MM-DD:YYYY-MM-DD.",
        ) from exc

    if start > end:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid date_range. Start must be on or before end.",
        )

    return TileDateRange(start=start, end=end)


def _parse_date_preset(raw_date_preset: str | None) -> DatePreset | None:
    if raw_date_preset is None or raw_date_preset == "":
        return None
    try:
        return DatePreset(raw_date_preset)
    except ValueError as exc:
        valid_tokens = ", ".join(preset.value for preset in DatePreset)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid date_preset. Expected one of: {valid_tokens}.",
        ) from exc


def _to_list_item(
    dashboard: StoredDashboard, summary: DashboardListSummary
) -> DashboardListItemResponse:
    return DashboardListItemResponse(
        id=dashboard.id,
        workspace_id=dashboard.workspace_id,
        dataset_id=dashboard.dataset_id,
        title=dashboard.title,
        layout=dashboard.layout,
        version=dashboard.version,
        soft_deleted_at=dashboard.soft_deleted_at,
        archived_at=dashboard.archived_at,
        created_at=dashboard.created_at,
        created_by=dashboard.created_by,
        authoring_conversation_id=dashboard.authoring_conversation_id,
        visibility=dashboard.visibility,
        tile_count=summary.tile_count,
        last_edited_at=summary.last_edited_at,
        needs_attention=bool(dashboard.pending_sections),
        tile_previews=[
            DashboardTilePreview(
                kind=preview.kind,
                title=preview.title,
                x=preview.x,
                y=preview.y,
                w=preview.w,
                h=preview.h,
            )
            for preview in summary.tile_previews
        ],
    )


def _published_list_summary(report: StoredReportVersion) -> DashboardListSummary:
    previews: list[TilePreview] = []
    tile_count = 0
    for item in report.layout:
        tile_id = str(item.get("i", ""))
        snapshot = report.tile_snapshots.get(tile_id, {})
        if item.get("item_type") == "decoration":
            raw_spec = snapshot.get("widget_spec")
            if not isinstance(raw_spec, dict):
                raw_spec = item.get("widget_spec")
            title = raw_spec.get("text") if isinstance(raw_spec, dict) else None
            previews.append(
                TilePreview(
                    kind="section_heading",
                    title=title if isinstance(title, str) else None,
                    x=_snapshot_int(item.get("x"), 0),
                    y=_snapshot_int(item.get("y"), 0),
                    w=_snapshot_int(item.get("w"), 4),
                    h=_snapshot_int(item.get("h"), 3),
                )
            )
            continue

        tile_count += 1
        result = report.results.get(tile_id)
        raw_spec = item.get("widget_override")
        if not isinstance(raw_spec, dict) and result is not None:
            raw_spec = result.widget_spec
        raw_kind = raw_spec.get("widget") if isinstance(raw_spec, dict) else None
        raw_title = snapshot.get("pin_title")
        previews.append(
            TilePreview(
                kind=raw_kind if isinstance(raw_kind, str) else None,
                title=raw_title if isinstance(raw_title, str) else None,
                x=_snapshot_int(item.get("x"), 0),
                y=_snapshot_int(item.get("y"), 0),
                w=_snapshot_int(item.get("w"), 4),
                h=_snapshot_int(item.get("h"), 3),
            )
        )

    previews.sort(key=lambda preview: (preview.y, preview.x))
    return DashboardListSummary(
        tile_count=tile_count,
        last_edited_at=report.published_at,
        tile_previews=previews[:8],
    )


def _to_published_list_item(
    dashboard: StoredDashboard,
    report: StoredReportVersion,
) -> DashboardListItemResponse:
    published_dashboard = replace(
        dashboard,
        title=report.title,
        layout=report.layout,
        version=report.source_dashboard_version,
        # A named reader may have Chat on the Dataset but no access to
        # this Report's editor. Search must open the publication.
        authoring_conversation_id=None,
        pending_sections=[],
    )
    return _to_list_item(published_dashboard, _published_list_summary(report))


@router.get(
    "/datasets/{dataset_id}/dashboards",
    response_model=list[DashboardListItemResponse],
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.DASHBOARD_VIEW),
        require_dataset_access(DatasetAccess.VIEW),
    ],
)
async def list_dashboards_endpoint(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    request: Request,
    include_deleted: bool = Query(default=False),
    include_archived: bool = Query(default=False),
) -> list[DashboardListItemResponse]:
    dataset = await get_dataset(workspace_id, dataset_id)
    if dataset is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dataset not found for workspace",
        )

    if include_deleted and not await resolve(
        workspace_id, request.state.user_id, Capability.VIEW_TRACE
    ):
        raise HTTPException(status_code=403, detail="Only admins may view report Trash")
    if include_archived and not await resolve(
        workspace_id, request.state.user_id, Capability.DASHBOARD_EDIT
    ):
        raise HTTPException(status_code=403, detail="Report edit access required")

    candidates = await list_dashboards_for_dataset(
        workspace_id,
        dataset_id,
        include_deleted=include_deleted,
        include_archived=include_archived,
    )
    rights = await dashboard_access_by_id(
        workspace_id, request.state.user_id, candidates
    )
    dashboards = [dashboard for dashboard in candidates if dashboard.id in rights]
    # One metadata session per call: bounded, so a Dataset with hundreds of
    # reports cannot exhaust the connection pool.
    limit = asyncio.Semaphore(_LIST_SESSION_CONCURRENCY)

    async def bounded(make: Callable[[], Awaitable[_T]]) -> _T:
        async with limit:
            return await make()

    edit_access = [
        rights[dashboard.id] is Capability.DASHBOARD_EDIT for dashboard in dashboards
    ]
    editable = [
        dashboard
        for dashboard, can_edit in zip(dashboards, edit_access, strict=True)
        if can_edit
    ]
    summaries = await summarize_dashboards(workspace_id, editable)
    publications = await asyncio.gather(
        *(
            bounded(partial(get_report_version, workspace_id, dashboard.id))
            if not can_edit
            else asyncio.sleep(0, result=None)
            for dashboard, can_edit in zip(dashboards, edit_access, strict=True)
        )
    )

    items: list[DashboardListItemResponse] = []
    for dashboard, can_edit, publication in zip(
        dashboards,
        edit_access,
        publications,
        strict=True,
    ):
        if (dashboard.soft_deleted_at or dashboard.archived_at) and not can_edit:
            continue
        if can_edit:
            items.append(_to_list_item(dashboard, summaries[dashboard.id]))
        elif publication is not None:
            items.append(_to_published_list_item(dashboard, publication))
    return items


@router.post(
    "/dashboards/{dashboard_id}/archive",
    response_model=DashboardResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.DASHBOARD_EDIT),
    ],
)
async def archive_dashboard_endpoint(
    workspace_id: uuid.UUID, dashboard_id: uuid.UUID, request: Request
) -> DashboardResponse:
    dashboard = await _get_dashboard_with_view_access(
        workspace_id, request.state.user_id, dashboard_id
    )
    if not await resolve_dashboard_edit_access(
        workspace_id, request.state.user_id, dashboard
    ):
        raise PermissionDenied("Missing report edit access")
    updated = await set_dashboard_archived(workspace_id, dashboard_id, archived=True)
    if updated is None:
        raise HTTPException(status_code=404, detail="Report not found")
    return DashboardResponse.model_validate(updated)


@router.post(
    "/dashboards/{dashboard_id}/conversation",
    response_model=ReportConversationResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.CHAT_DATASET),
    ],
)
async def open_report_conversation_endpoint(
    workspace_id: uuid.UUID, dashboard_id: uuid.UUID, request: Request
) -> ReportConversationResponse:
    dashboard = await _get_dashboard_with_view_access(
        workspace_id, request.state.user_id, dashboard_id
    )
    if not await resolve_dashboard_edit_access(
        workspace_id, request.state.user_id, dashboard
    ) or not await resolve_dataset_access(
        workspace_id,
        request.state.user_id,
        dashboard.dataset_id,
        DatasetAccess.CHAT,
    ):
        raise PermissionDenied("Missing report conversation access")
    conversation_id = await ensure_authoring_conversation(workspace_id, dashboard_id)
    if conversation_id is None:
        raise HTTPException(status_code=404, detail="Report not found")
    return ReportConversationResponse(conversation_id=conversation_id)


@router.post(
    "/dashboards/{dashboard_id}/unarchive",
    response_model=DashboardResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.DASHBOARD_EDIT),
    ],
)
async def unarchive_dashboard_endpoint(
    workspace_id: uuid.UUID, dashboard_id: uuid.UUID, request: Request
) -> DashboardResponse:
    dashboard = await _get_dashboard_with_view_access(
        workspace_id, request.state.user_id, dashboard_id
    )
    if not await resolve_dashboard_edit_access(
        workspace_id, request.state.user_id, dashboard
    ):
        raise PermissionDenied("Missing report edit access")
    updated = await set_dashboard_archived(workspace_id, dashboard_id, archived=False)
    if updated is None:
        raise HTTPException(status_code=404, detail="Report not found")
    return DashboardResponse.model_validate(updated)


@router.get(
    "/dashboards/shared",
    response_model=list[SharedDashboardListItem],
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.DASHBOARD_VIEW),
    ],
)
async def list_shared_dashboards_endpoint(
    workspace_id: uuid.UUID,
    request: Request,
) -> list[SharedDashboardListItem]:
    user_id = request.state.user_id
    dashboards = await filter_dashboard_view_access(
        workspace_id,
        user_id,
        await list_dashboards_for_workspace(workspace_id),
    )
    datasets = await list_workspace_datasets(workspace_id)
    datasets_by_id = {dataset.id: dataset for dataset in datasets}
    items: list[SharedDashboardListItem] = []

    for dashboard in dashboards:
        if await resolve_dataset_access(
            workspace_id,
            user_id,
            dashboard.dataset_id,
            DatasetAccess.VIEW,
        ):
            continue

        dataset = datasets_by_id.get(dashboard.dataset_id)
        if dataset is None:
            continue

        if (
            dashboard.visibility == DashboardVisibility.PRIVATE
            and not await resolve_dashboard_edit_access(
                workspace_id, user_id, dashboard
            )
        ):
            # A named grant without Dataset access never reveals a private draft title.
            continue
        items.append(
            SharedDashboardListItem(
                id=dashboard.id,
                dataset_id=dashboard.dataset_id,
                title=dashboard.title,
                table_name=dataset.table_name,
                visibility=dashboard.visibility,
                version=dashboard.version,
            )
        )

    return items


@router.get(
    "/dashboards/{dashboard_id}",
    response_model=HydratedDashboardResponse,
)
async def get_dashboard_endpoint(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    request: Request,
    source: Literal["draft", "published"] | None = None,
) -> HydratedDashboardResponse:
    """``source=published`` returns what readers see, even for an editor."""
    share_token = request.query_params.get("share_token")
    return await _get_dashboard_response(
        workspace_id,
        dashboard_id,
        request,
        share_token=share_token,
        force_published=source == "published",
    )


async def _get_dashboard_response(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    request: Request,
    *,
    share_token: str | None,
    force_published: bool = False,
) -> HydratedDashboardResponse:
    """Shared by the legacy workspace-scoped route and the new public router.

    A share token resolves GLOBALLY (``_resolve_public_share_scope``): it is
    the token's hash — never the caller-supplied ``workspace_id`` — that
    decides which Workspace this request is scoped to. Without a token,
    ``workspace_id`` is exactly the authenticated path param, unchanged from
    before.
    """
    resolved_workspace_id, saved_view = await _resolve_public_share_scope(
        dashboard_id,
        share_token=share_token,
    )
    if resolved_workspace_id is not None:
        workspace_id = resolved_workspace_id
    user_id = await _require_dashboard_read_user_id(
        request,
        workspace_id,
        share_token=share_token,
    )
    dashboard = await _get_dashboard_with_view_access(
        workspace_id,
        user_id,
        dashboard_id,
        share_token=share_token,
    )
    hydrated = await _hydrate_for_user(
        workspace_id,
        dashboard,
        user_id=user_id,
        saved_view=saved_view,
        share_token=share_token,
        force_published=force_published,
    )
    if share_token is not None:
        return _sanitize_hydrated_response_for_public_share(hydrated)
    return hydrated


@router.get(
    "/dashboards/{dashboard_id}/tiles/{tile_id}/swap-options",
    response_model=SwapOptionsResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.DASHBOARD_VIEW),
    ],
)
async def get_tile_swap_options_endpoint(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    tile_id: str,
    request: Request,
) -> SwapOptionsResponse:
    await _require_dashboard_editor(workspace_id, dashboard_id, request.state.user_id)
    _, tile, pin = await _load_tile_pin(
        workspace_id,
        request.state.user_id,
        dashboard_id,
        tile_id,
    )

    source_spec = _tile_source_spec(tile, pin)
    source_widget = source_spec.get("widget")
    if not isinstance(source_widget, str):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Tile has an invalid widget specification",
        )

    rows = pin.last_result_rows or []
    pin_result_columns = list(rows[0].keys()) if rows else []
    try:
        options = swap_options(source_widget, pin_result_columns)
    except WidgetSpecError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    return SwapOptionsResponse(
        options=[SwapOptionResponse.model_validate(option) for option in options]
    )


@router.post(
    "/dashboards/{dashboard_id}/tiles/{tile_id}/swap",
    response_model=dict[str, object],
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.DASHBOARD_EDIT),
    ],
)
async def swap_tile_widget_endpoint(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    tile_id: str,
    body: SwapTileWidgetRequest,
    request: Request,
) -> dict[str, object]:
    await _require_dashboard_editor(workspace_id, dashboard_id, request.state.user_id)
    _, tile, pin = await _load_tile_pin(
        workspace_id,
        request.state.user_id,
        dashboard_id,
        tile_id,
    )

    source_spec = _tile_source_spec(tile, pin)
    try:
        return synthesize_swap_spec(
            body.target_widget,
            source_spec,
            pin.last_result_rows or [],
        )
    except WidgetSpecError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc


@router.get(
    "/dashboards/{dashboard_id}/tiles/{tile_id}/data",
    response_model=dict[str, object],
)
async def get_tile_data_endpoint(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    tile_id: str,
    request: Request,
    filters: Annotated[list[str] | None, Query()] = None,
    date_range: str | None = None,
    date_preset: str | None = None,
    force_refresh: bool = False,
    source: Literal["draft", "published"] | None = None,
    breakdown: str | None = None,
) -> dict[str, object]:
    """``source=published`` reads the published tile, even for an editor.

    ``breakdown`` is the column the reader chose for the view's breakdown
    (omitted: the declared default).
    """
    share_token = request.query_params.get("share_token")
    return await _get_tile_data_response(
        workspace_id,
        dashboard_id,
        tile_id,
        request,
        share_token=share_token,
        filters=filters,
        date_range=date_range,
        date_preset=date_preset,
        force_refresh=force_refresh,
        force_published=source == "published",
        breakdown=breakdown,
    )


class UpdateReadingRequest(BaseModel):
    """The selection the Reading is rewritten for: the fields the tile-data
    endpoint takes as query parameters, as a JSON body."""

    filters: list[str] = Field(default_factory=list)
    date_range: str | None = None
    date_preset: str | None = None
    breakdown: str | None = None
    # The view menu can show a fresh result without changing the saved draft.
    force_refresh: bool = False


class UpdateReadingResponse(BaseModel):
    title: str
    reading: str
    reading_label: dict[str, object]
    operation_id: uuid.UUID


@router.post(
    "/dashboards/{dashboard_id}/tiles/{tile_id}/reading",
    response_model=UpdateReadingResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.DASHBOARD_EDIT),
    ],
)
async def update_tile_reading_endpoint(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    tile_id: str,
    body: UpdateReadingRequest,
    request: Request,
) -> UpdateReadingResponse:
    """Update reading: rewrite a view's Reading and its label (ADR 0024).

    Runs the view for the selection exactly as tile data does, then makes one
    model call with the SQL as run and the rows. A failed or empty run is a 409
    and no model call. Editors only; the draft changes, published snapshots do
    not. The change is one undoable operation.
    """
    user_id = request.state.user_id
    dashboard = await _require_dashboard_editor(workspace_id, dashboard_id, user_id)
    dashboard, tile, pin = await _load_tile_pin(
        workspace_id, user_id, dashboard_id, tile_id
    )
    if pin.period_default is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only a report view has a Reading to update.",
        )
    parsed_filters = _parse_tile_filters(body.filters)
    parsed_date_range = _parse_date_range(body.date_range)
    parsed_preset = _parse_date_preset(body.date_preset)
    if parsed_preset is not None and parsed_date_range is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="date_preset and date_range are mutually exclusive.",
        )
    data = await _report_view_tile_data(
        workspace_id,
        dashboard,
        tile_id,
        pin,
        _tile_source_spec(tile, pin),
        user_id=user_id,
        can_edit=True,
        share_token=None,
        filters=parsed_filters,
        date_range=parsed_date_range,
        preset=parsed_preset,
        force_refresh=body.force_refresh,
        include_export_rows=True,
        breakdown=body.breakdown,
    )
    reason = data.get("reason")
    if reason is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"This view could not run for this selection ({reason}).",
        )
    selected_breakdown = data.get("breakdown")
    raw_rows = data.get("_export_rows")
    rows = [dict(row) for row in raw_rows] if isinstance(raw_rows, list) else []
    if not rows:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Nothing to describe for this selection.",
        )
    dataset = await get_dataset(workspace_id, dashboard.dataset_id)
    if dataset is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dataset not found for workspace",
        )

    data_window = data.get("window")
    window = window_from_label(data_window if isinstance(data_window, dict) else None)
    data_applied = data.get("applied_columns")
    applied = {
        str(column)
        for column in (data_applied if isinstance(data_applied, Iterable) else [])
    }
    applied_filters = [item for item in parsed_filters if item.column in applied]
    semantic_version = build_semantic_layer_etag(
        schema_version=dataset.schema_version,
        semantic_layer=dataset.semantic_layer,
    )
    knowledge = answer_dataset_knowledge(workspace_id, dataset, semantic_version)
    written = await write_reading(
        client=await build_insight_client(workspace_id),
        workspace_id=workspace_id,
        dataset=knowledge,
        request=reading_request(
            title=pin.title,
            reading=pin.prose,
            selection=selection_in_words(
                window, [(item.column, item.values) for item in applied_filters]
            ),
            sql=str(
                data.get("executed_sql")
                or _filled_sql(
                    pin,
                    window,
                    selected_breakdown if isinstance(selected_breakdown, str) else None,
                    dialect=Dialect.of(dataset),
                )
            ),
            rows=rows,
            written_for=(
                window_in_words(written_window)
                if (written_window := window_from_label(pin.reading_label)) is not None
                else None
            ),
        ),
    )
    label: dict[str, object] = {
        "written_at": datetime.now(UTC).isoformat(),
        **(window.as_dict() if window is not None else {}),
        "filters": [
            {"column": item.column, "values": list(item.values)}
            for item in applied_filters
        ],
    }
    if selected_breakdown is not None:
        # The Reading was written for this breakdown column (a view with a
        # declaration only).
        label["breakdown"] = selected_breakdown
    saved = await save_reading(
        workspace_id,
        dashboard_id=dashboard.id,
        tile_id=uuid.UUID(tile_id),
        written=written,
        label=with_reading_result(label, rows),
    )
    return UpdateReadingResponse(
        title=saved.title,
        reading=saved.reading,
        reading_label=label,
        operation_id=saved.operation.id,
    )


async def _get_tile_data_response(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    tile_id: str,
    request: Request,
    *,
    share_token: str | None,
    filters: list[str] | None = None,
    date_range: str | None = None,
    date_preset: str | None = None,
    force_refresh: bool = False,
    force_published: bool = False,
    include_export_rows: bool = False,
    report_override: StoredReportVersion | None = None,
    breakdown: str | None = None,
) -> dict[str, object]:
    """Tile data for every tile: a report view, run through `run_view`.

    Shared by the legacy workspace-scoped route and the new public router.
    Same global share-token resolution as ``_get_dashboard_response``: a
    token, when present, decides ``workspace_id`` — never the caller-supplied
    path param. ``force_refresh`` bypasses the saved default result for this
    read only; the Pin and Report caches are not changed.
    """
    resolved_workspace_id, _saved_view = await _resolve_public_share_scope(
        dashboard_id,
        share_token=share_token,
    )
    if resolved_workspace_id is not None:
        workspace_id = resolved_workspace_id
    user_id = await _require_dashboard_read_user_id(
        request,
        workspace_id,
        share_token=share_token,
    )
    dashboard = await _get_dashboard_with_view_access(
        workspace_id,
        user_id,
        dashboard_id,
        share_token=share_token,
    )
    can_edit = (
        not force_published
        and share_token is None
        and await resolve_dashboard_edit_access(workspace_id, user_id, dashboard)
    )
    if not can_edit:
        dashboard, tile, pin = await _load_published_tile_pin(
            workspace_id,
            dashboard,
            tile_id,
            report_override=report_override,
        )
    else:
        dashboard, tile, pin = await _load_tile_pin(
            workspace_id,
            user_id,
            dashboard_id,
            tile_id,
            share_token=share_token,
        )
    parsed_filters = _parse_tile_filters(filters or [])
    parsed_date_range = _parse_date_range(date_range)
    parsed_preset = _parse_date_preset(date_preset)
    if parsed_preset is not None and parsed_date_range is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="date_preset and date_range are mutually exclusive.",
        )
    return await _report_view_tile_data(
        workspace_id,
        dashboard,
        tile_id,
        pin,
        _tile_source_spec(tile, pin),
        user_id=user_id,
        can_edit=can_edit,
        share_token=share_token,
        filters=parsed_filters,
        date_range=parsed_date_range,
        preset=parsed_preset,
        force_refresh=force_refresh,
        include_export_rows=include_export_rows,
        breakdown=breakdown,
    )


def _requested_period(
    dashboard: StoredDashboard,
    pin: StoredPin,
    *,
    date_range: TileDateRange | None,
    preset: DatePreset | None,
) -> FixedPeriod | PresetPeriod:
    """The period to fill a report view's slots with.

    A custom range or a preset the viewer chose, else the report's Period
    control, else the view's own default period.
    """
    if date_range is not None:
        try:
            end_exclusive = date_range.end + timedelta(days=1)
        except OverflowError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid date_range. End date is out of range.",
            ) from exc
        return FixedPeriod(start=date_range.start, end=end_exclusive)
    if preset is not None:
        return PresetPeriod(preset=preset)
    controls = dashboard.controls if isinstance(dashboard.controls, dict) else {}
    for candidate in (controls.get("period"), pin.period_default):
        if candidate is None:
            continue
        try:
            return parse_period_spec(candidate)
        except PeriodSlotError:
            continue
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="This view has no valid period.",
    )


async def _dataset_anchor(
    workspace_id: uuid.UUID, dataset: StoredDataset
) -> date | None:
    """The Dataset's latest data date as a date, probing it once if never computed."""
    anchor = dataset.latest_data_date
    if (
        anchor is None
        and dataset.latest_data_date_computed_at is None
        and resolve_dataset_date_column(dataset.semantic_layer) is not None
    ):
        try:
            anchor = await refresh_latest_data_date(
                workspace_id, dataset.id, pool=build_customer_pool()
            )
        except EtchBIError:
            return None
    return anchor_date(anchor)


async def _report_view_tile_data(
    workspace_id: uuid.UUID,
    dashboard: StoredDashboard,
    tile_id: str,
    pin: StoredPin,
    source_spec: dict[str, object],
    *,
    user_id: uuid.UUID | None,
    can_edit: bool,
    share_token: str | None,
    filters: list[TileFilter],
    date_range: TileDateRange | None,
    preset: DatePreset | None,
    force_refresh: bool,
    include_export_rows: bool,
    breakdown: str | None = None,
) -> dict[str, object]:
    """Tile data for a report view: slots filled for the selected period.

    The period comes from a custom range or preset the viewer chose, else the
    report's Period control, else the view's default. The previous period is in
    the view's SQL, so nothing is re-windowed or compared here. A view without
    slots (a Kept Answer opened here) answers as written and says the period
    does not apply.

    Population filters are injected into every SELECT that reads the Dataset
    table. A column the view's own SQL already constrains is left alone and
    reported in `constrained_columns` (and in `not_affected_columns`): the
    view sets it itself. The model's own conditions are never removed. No model
    call.
    """
    breakdown_spec, selected = _resolve_breakdown(pin, breakdown)
    declared_default = breakdown_spec.default if breakdown_spec is not None else None
    # A non-default column changes what the stored widget binds, so it is
    # redrawn from scratch rather than remapped (see below).
    off_default = declared_default is not None and selected != declared_default
    dataset = await get_dataset(workspace_id, dashboard.dataset_id)
    if dataset is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dataset not found for workspace",
        )
    has_slots = view_has_slots(pin)
    period = (
        _requested_period(dashboard, pin, date_range=date_range, preset=preset)
        if has_slots
        else None
    )
    anchor = (
        await _dataset_anchor(workspace_id, dataset)
        if period is not None and period.kind == "preset"
        else None
    )

    # The saved widget contains previous numbers as well as the mapping.
    # It may guide a fresh projection but must not leak into a failed response.
    fallback = (
        {}
        if pin.file_revision and pin.last_result_rows is None
        else {"widget_spec": source_spec}
    )
    result_rows = pin.last_result_rows or []
    result_columns = frozenset(result_rows[0].keys()) if result_rows else frozenset()
    allowed_columns = (
        _declared_dashboard_filter_columns(dashboard)
        if share_token is not None
        else _get_semantic_column_names(dataset.semantic_layer)
    )
    known_columns = allowed_columns | result_columns
    filter_columns = _dedupe_columns([item.column for item in filters])
    not_affected_columns = [
        column for column in filter_columns if column not in known_columns
    ]
    effective_filters = [item for item in filters if item.column in known_columns]

    window: PeriodWindow | None = None
    cached_window: PeriodWindow | None = None
    if period is not None:
        try:
            if anchor is None and period.kind == "preset":
                raise PeriodSlotError("A relative period needs the latest data date.")
            window = resolve_window(period, anchor or date.min)
            # A preset may have moved since the rows were saved. And after a
            # Report edit, publication copies the Pin's rows while a later
            # refresh uses the Report's dates. Only reuse unambiguous dates.
            control_period = (dashboard.controls or {}).get("period")
            if (pin.period_default or {}).get("kind") == "fixed" and (
                control_period is None or control_period == pin.period_default
            ):
                cached_window = effective_window(pin, anchor=None)
        except PeriodSlotError:
            return {
                **fallback,
                "applied_columns": [],
                "not_affected_columns": filter_columns,
                "reason": "anchor_unavailable",
                "date_range_status": "failed",
                "period_applies": True,
            }

    include_sql = can_edit or (
        share_token is None
        and user_id is not None
        and await resolve(workspace_id, user_id, Capability.VIEW_TRACE)
    )
    # Explicit Refresh reads fresh customer data but never writes a new Pin or
    # published result. Scheduled/manual Pin refresh owns persisted cache updates.
    use_cache = (
        not force_refresh
        and not effective_filters
        and pin.last_result_rows is not None
        and (not has_slots or window == cached_window)
        and not off_default
    )
    rows: list[dict[str, object]]
    executed_sql: str
    applied_columns: list[str] = []
    constrained_columns: list[str] = []
    widget_spec = source_spec
    comparison_unavailable_reason: str | None = None
    period_compares = view_compares_periods(pin)
    if use_cache:
        rows = [dict(row) for row in pin.last_result_rows or []]
        # What the cached rows were computed from: the view's default period.
        shown = window if has_slots else None
        executed_sql = _filled_sql(pin, shown, selected, dialect=Dialect.of(dataset))
    else:
        try:
            ran = await run_view(
                pin,
                workspace_id=workspace_id,
                connection_id=dataset.connection_id,
                dataset_id=dashboard.dataset_id,
                pool=build_customer_pool(),
                anchor=anchor,
                purpose="dashboard_tile_data",
                window=window,
                table_name=dataset.table_name,
                schema_name=dataset.schema_name,
                dialect=Dialect.of(dataset),
                filter_predicates=_build_dimension_predicates(effective_filters),
                breakdown=selected,
            )
        except (
            ViewFilterError,
            EtchBIError,
            PeriodSlotError,
            PinRefreshResultTooLargeError,
        ) as exc:
            logger.warning(
                "Report view data failed for tile %s on dashboard %s: %s",
                tile_id,
                dashboard.id,
                exc,
            )
            return {
                **fallback,
                "applied_columns": [],
                "not_affected_columns": filter_columns,
                "reason": (
                    "injection_failed"
                    if isinstance(exc, ViewFilterError)
                    else "query_failed"
                ),
                "date_range_status": "failed" if has_slots else "not_affected",
                "period_applies": has_slots,
            }
        rows = ran.rows
        executed_sql = ran.executed_sql
        applied_columns = list(ran.applied_columns)
        constrained_columns = list(ran.constrained_columns)
        not_affected_columns = _dedupe_columns(
            [*not_affected_columns, *constrained_columns, *ran.skipped_columns]
        )
        if rows and off_default:
            redrawn = _redraw_for_breakdown(
                source_spec,
                rows,
                title=pin.title,
                default_column=declared_default,
                selected=selected,
            )
            if redrawn is None:
                logger.warning(
                    "Report view could not be redrawn for breakdown on tile %s",
                    tile_id,
                )
                return {
                    **fallback,
                    "applied_columns": [],
                    "not_affected_columns": filter_columns,
                    "reason": "query_failed",
                    "date_range_status": "failed" if has_slots else "not_affected",
                    "period_applies": has_slots,
                }
            widget_spec = redrawn
        elif rows:
            render_error: EtchBIError | None = None
            try:
                widget_spec = remap_widget_bundle(source_spec, ran.rows_by_statement)
            except PinResultEmptyError as exc:
                reduced = without_comparison(source_spec)
                if reduced is None:
                    render_error = exc
                else:
                    # Keep a valid primary projection when only the comparison
                    # lacks usable baseline points. If remapping the reduced
                    # spec fails, preserve the ordinary render-failure path.
                    try:
                        widget_spec = remap_widget_bundle(
                            reduced, ran.rows_by_statement
                        )
                    except EtchBIError as fallback_exc:
                        render_error = fallback_exc
                    else:
                        comparison_unavailable_reason = "no_valid_baseline"
                        period_compares = False
            except EtchBIError as exc:
                render_error = exc

            if render_error is not None:
                logger.warning(
                    "Report view could not be redrawn for tile %s: %s",
                    tile_id,
                    render_error,
                )
                return {
                    **fallback,
                    "applied_columns": [],
                    "not_affected_columns": filter_columns,
                    "reason": "query_failed",
                    "date_range_status": "failed" if has_slots else "not_affected",
                    "period_applies": has_slots,
                }

    response: dict[str, object] = {
        "widget_spec": widget_spec,
        "applied_columns": _dedupe_columns(applied_columns),
        # The view's own SQL already constrains these, so the filter left it
        # alone: they are also in `not_affected_columns`, and the UI says why.
        "constrained_columns": _dedupe_columns(constrained_columns),
        "not_affected_columns": not_affected_columns,
        "period_applies": has_slots,
        "period_compares": period_compares,
        "window": window.as_dict() if window is not None else None,
        "reading_label": public_reading_label(
            pin.reading_label,
            rows,
            refreshed_at=pin.last_refreshed_at,
            live=not use_cache,
        ),
        "reading_obsolete": superseded_file_reading(
            pin.reading_label,
            dataset.file_source,
            pin.last_refreshed_at if use_cache else None,
        ),
        "breakdown": selected,
        "reading_matches": (
            (not has_slots or window_from_label(pin.reading_label) == window)
            and _normalized_reading_filters(
                pin.reading_label.get("filters")
                if pin.reading_label is not None
                else None
            )
            == _normalized_reading_filters(
                [
                    {"column": item.column, "values": list(item.values)}
                    for item in filters
                    if item.column in applied_columns
                ]
            )
            if pin.reading_label is not None
            else True
        )
        and (
            breakdown_spec is None
            or (pin.reading_label or {}).get("breakdown", breakdown_spec.default)
            == selected
        ),
        # The Period control either moved this view or it does not apply to it.
        "date_range_status": "applied" if has_slots else "not_affected",
    }
    if comparison_unavailable_reason is not None:
        response["comparison_unavailable_reason"] = comparison_unavailable_reason
    if include_sql:
        response["executed_sql"] = executed_sql
    if not rows:
        # The saved spec still contains the previous selection’s values.
        response.pop("widget_spec", None)
        response["empty_reason"] = (
            "No data for selected filters."
            if effective_filters and not has_slots
            else "No data for the selected period."
            if has_slots
            else "No data for selected filters."
        )
    if include_export_rows:
        response["_export_rows"] = rows
        response["_separate_comparison"] = any(
            name == COMPARISON_STATEMENT for name, _ in view_statements(pin)
        )
    return response


def _resolve_breakdown(
    pin: StoredPin, requested: str | None
) -> tuple[BreakdownSpec | None, str | None]:
    """The view's breakdown declaration, and the column to group by.

    Lenient on purpose: a choice for a view with no declaration is ignored (old
    links still carry the retired `breakdown` parameter), and a column that is
    not one of the declared options falls back to the default (a stale choice
    after the view changed). The response's `breakdown` says which column ran.
    """
    try:
        spec = parse_breakdown_spec(pin.breakdown)
    except BreakdownSlotError:
        return None, None
    if spec is None:
        return None, None
    try:
        return spec, selected_column(spec, requested or None)
    except BreakdownSlotError:
        return spec, spec.default


def _swap_column(value: object, default_column: str, selected: str) -> object:
    if value == default_column:
        return selected
    if isinstance(value, list):
        return [selected if item == default_column else item for item in value]
    return value


def _redraw_for_breakdown(
    source_spec: dict[str, object],
    rows: list[dict[str, object]],
    *,
    title: str,
    default_column: str | None,
    selected: str | None,
) -> dict[str, object] | None:
    """The widget for a non-default breakdown column, drawn over `rows`.

    The stored widget binds the default column's key, so it cannot be remapped.
    Instead the chart it was drawn as is read back and every reference to the
    default column is swapped for the chosen one. None when nothing can be drawn.
    """
    if default_column is None or selected is None:
        return None
    chart = chart_suggestion_from_spec(source_spec)
    if chart is not None:
        chart = {
            key: _swap_column(value, default_column, selected)
            for key, value in chart.items()
        }
    return widget_from_result(rows, chart, title)


def _filled_sql(
    pin: StoredPin,
    window: PeriodWindow | None,
    breakdown: str | None = None,
    *,
    dialect: Dialect = Dialect.POSTGRESQL,
) -> str:
    """The primary statement of a view as it runs for `window` and `breakdown`
    (for display)."""
    from backend.query.period_slots import fill_slots

    sql = pin.sql.strip().removesuffix(";").strip()
    sql = fill_breakdown(sql, pin.breakdown, breakdown, dialect=dialect)
    return fill_slots(sql, window) if window is not None else sql


def _declared_dashboard_filter_columns(dashboard: StoredDashboard) -> frozenset[str]:
    """Columns this Dashboard's OWN control bar declares (v1 ``controls``
    shape: ``{"filters": [{"column": ...}, ...]}`` — see
    ``backend.storage.dashboard_controls``).

    Deliberately narrower than the parent Dataset's semantic layer: a
    Dataset's semantic layer can name fields this particular Dashboard never
    shows (a different Dashboard on the same Dataset might). Unknown/absent
    shapes yield an empty set rather than raising.
    """
    controls = dashboard.controls
    if not isinstance(controls, dict):
        return frozenset()
    raw_filters = controls.get("filters")
    if not isinstance(raw_filters, list):
        return frozenset()
    names: list[str] = []
    for item in raw_filters:
        if isinstance(item, dict):
            column = item.get("column")
            if isinstance(column, str):
                names.append(column)
    return frozenset(names)


async def _dashboard_known_filter_columns(
    workspace_id: uuid.UUID,
    dashboard: StoredDashboard,
    semantic_layer: dict[str, object] | None,
    *,
    include_dataset_semantic_layer: bool = True,
    publication: StoredReportVersion | None = None,
) -> frozenset[str]:
    """Columns a dashboard-level filter may reference.

    Always includes this Dashboard's own declared control columns and the
    result columns of every pin actually on its layout — both are already
    disclosed by the Dashboard itself, to anyone who can view it. The
    dataset-wide semantic-layer column set is additionally included for
    authenticated callers only (``include_dataset_semantic_layer=True``,
    the pre-existing, intentionally broader behavior for Members); a public
    share-token caller (``include_dataset_semantic_layer=False``) is
    confined to columns this specific Dashboard declares or displays, so a
    crafted public request cannot probe live values for an unrelated
    Dataset field just because it happens to be named in the semantic layer
    (ux-005 spec item 5).
    """
    if publication is not None:
        dashboard = replace(dashboard, controls=publication.controls)
    known = set(_declared_dashboard_filter_columns(dashboard))
    if include_dataset_semantic_layer:
        known |= _get_semantic_column_names(semantic_layer)
    if publication is not None:
        for result in publication.results.values():
            if result.result_rows:
                known.update(result.result_rows[0])
        return frozenset(known)
    tiles = await hydrate_dashboard(
        workspace_id,
        dashboard.dataset_id,
        dashboard.layout,
    )
    for tile in tiles:
        known.update(tile.pin_result_columns)
    return frozenset(known)


@router.get(
    "/dashboards/{dashboard_id}/filter-values",
    response_model=FilterValuesResponse,
)
async def get_dashboard_filter_values_endpoint(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    request: Request,
    column: str,
    filters: Annotated[list[str] | None, Query()] = None,
) -> FilterValuesResponse:
    """Live distinct values for one filter column, optionally narrowed by
    upstream (cascading-parent) selections.

    Authz mirrors the tile-data endpoint exactly: anyone who can view the
    dashboard (including via share token) needs values to use the filter bar.
    ``filters`` reuses the tile-data wire format (repeated ``column:value``;
    same-column occurrences merge into IN semantics).
    """
    share_token = request.query_params.get("share_token")
    return await _get_dashboard_filter_values_response(
        workspace_id,
        dashboard_id,
        request,
        column,
        share_token=share_token,
        filters=filters,
    )


async def _get_dashboard_filter_values_response(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    request: Request,
    column: str,
    *,
    share_token: str | None,
    filters: list[str] | None = None,
) -> FilterValuesResponse:
    """Shared by the legacy workspace-scoped route and the new public router.

    Same global share-token resolution as ``_get_dashboard_response``.
    """
    resolved_workspace_id, _saved_view = await _resolve_public_share_scope(
        dashboard_id,
        share_token=share_token,
    )
    if resolved_workspace_id is not None:
        workspace_id = resolved_workspace_id
    user_id = await _require_dashboard_read_user_id(
        request,
        workspace_id,
        share_token=share_token,
    )
    dashboard = await _get_dashboard_with_view_access(
        workspace_id,
        user_id,
        dashboard_id,
        share_token=share_token,
    )

    publication = None
    if share_token is not None or not await resolve_dashboard_edit_access(
        workspace_id, user_id, dashboard
    ):
        publication = await get_report_version(workspace_id, dashboard.id)
        if publication is None:
            raise HTTPException(status_code=404, detail="Dashboard not found")

    normalized_column = column.strip()
    if normalized_column == "":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="column query parameter must not be blank.",
        )
    parsed_filters = _parse_tile_filters(filters or [])

    dataset = await get_dataset(workspace_id, dashboard.dataset_id)
    if dataset is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dataset not found for workspace",
        )

    known_filter_columns = await _dashboard_known_filter_columns(
        workspace_id,
        dashboard,
        dataset.semantic_layer,
        # Public callers are confined to columns THIS Dashboard declares or
        # displays; the dataset-wide semantic layer is an authenticated-only
        # allowance (ux-005 spec item 5 — see `_dashboard_known_filter_columns`).
        include_dataset_semantic_layer=share_token is None,
        publication=publication,
    )
    requested_columns = [
        normalized_column,
        *(item.column for item in parsed_filters),
    ]
    unknown_columns = _dedupe_columns(
        [item for item in requested_columns if item not in known_filter_columns]
    )
    if unknown_columns:
        if share_token is not None:
            # Non-enumerating: a public caller must not be able to tell
            # "column not allowed on this share" apart from any other
            # invalid-share denial, or use the distinct 400 message to
            # confirm/deny column names one at a time.
            raise _NonEnumeratingShareDenial()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Unknown filter {plural('column', len(unknown_columns))}: "
                f"{', '.join(unknown_columns)}."
            ),
        )

    try:
        sql = build_filter_values_sql(
            schema_name=dataset.schema_name,
            table_name=dataset.table_name,
            column=normalized_column,
            dialect=Dialect.of(dataset),
            predicates=_build_dimension_predicates(parsed_filters),
            include_missing=dataset.engine == "file",
        )
    except (PredicateInjectionError, SafetyHarnessError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not build a safe filter-values query.",
        ) from exc

    result = await build_customer_pool().execute(
        workspace_id,
        dataset.connection_id,
        sql,
        purpose="dashboard_filter_values",
        dataset_id=dashboard.dataset_id,
    )

    raw_values = [next(iter(row.values()), None) for row in result.rows]
    truncated = len(raw_values) > FILTER_VALUES_CAP
    values = [
        None if value is None else str(value)
        for value in raw_values[:FILTER_VALUES_CAP]
        if value is not None or dataset.engine == "file"
    ]
    return FilterValuesResponse(
        column=normalized_column,
        values=values,
        truncated=truncated,
    )


@router.put(
    "/dashboards/{dashboard_id}",
    response_model=HydratedDashboardResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.DASHBOARD_EDIT),
    ],
)
async def update_dashboard_endpoint(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    body: UpdateDashboardRequest,
    request: Request,
) -> HydratedDashboardResponse:
    previous = await _get_dashboard_with_view_access(
        workspace_id,
        request.state.user_id,
        dashboard_id,
    )
    if not await resolve_dashboard_edit_access(
        workspace_id,
        request.state.user_id,
        previous,
    ):
        raise PermissionDenied("Missing dashboard edit access")
    expected_version = body.expected_version
    added: set[uuid.UUID] = set()
    if body.layout is not None:
        # A caller can move existing views. Referencing a new id must never
        # turn another Report's private draft into a view on this Report.
        requested = replace(previous, layout=body.layout)
        added = set(layout_pin_ids(requested, include_decorations=True)).difference(
            layout_pin_ids(previous)
        )
        if added and not await resolve_dataset_access(
            workspace_id, request.state.user_id, previous.dataset_id, DatasetAccess.VIEW
        ):
            raise HTTPException(
                status_code=404, detail="Saved Answer not found for this Dataset."
            )
        if expected_version is not None and expected_version != previous.version:
            raise HTTPException(
                status_code=409, detail="Dashboard version conflict — reload and retry"
            )
        expected_version = previous.version
    # Normalized here (not just stored raw) because this is the ONLY path
    # that may record title acceptance (REP-012 / UX 8.1): resubmitting the
    # exact current title through this endpoint is how an editor accepts a
    # suggested title, so the comparison against `accepted_title` at publish
    # time must use the same stripped form readiness/publish check against.
    normalized_title = body.title.strip() if isinstance(body.title, str) else None
    result = await update_dashboard(
        workspace_id,
        dashboard_id,
        title=normalized_title,
        layout=body.layout,
        new_pin_ids=added,
        expected_version=expected_version,
        accept_title=normalized_title is not None,
    )
    if result == "version_conflict":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Dashboard version conflict — reload and retry",
        )
    if result is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dashboard not found for workspace",
        )
    # Manual edits become compact structured operation events (story 17) so
    # the authoring timeline, undo, and AI context stay accurate.
    operations: list[DashboardOperation] = []
    if normalized_title is not None and normalized_title != previous.title:
        operations.append(
            RetitleDashboardOp(
                previous_title=previous.title,
                new_title=normalized_title,
            )
        )
    if body.layout is not None:
        pin_info = await load_pin_tile_info(workspace_id, previous)
        operations.extend(
            layout_diff_operations(
                previous.layout,
                result.layout,
                {tile_id: info.title for tile_id, info in pin_info.items()},
            )
        )
    for operation in operations:
        # Best-effort: the save committed above; a recording failure must not
        # 500 a durable save or drop the remaining ops in this diff.
        await record_operation_best_effort(
            workspace_id,
            dashboard_id,
            operation,
            summary=timeline_item(operation),
            source="manual",
        )
    return await _hydrate_for_user(
        workspace_id,
        result,
        user_id=request.state.user_id,
    )


async def _require_dashboard_editor(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    include_deleted: bool = False,
) -> StoredDashboard:
    """Require draft rights and a current Dataset grant for editor operations."""
    dashboard = await _get_dashboard_with_view_access(
        workspace_id, user_id, dashboard_id, include_deleted=include_deleted
    )
    if not await resolve_dashboard_edit_access(workspace_id, user_id, dashboard):
        raise PermissionDenied("Missing dashboard edit access")
    if not await resolve_dataset_access(
        workspace_id, user_id, dashboard.dataset_id, DatasetAccess.VIEW
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dashboard not found for workspace",
        )
    return dashboard


def _raise_publish_refusal(exc: ReportPublishRefused) -> NoReturn:
    if exc.code == "not_found":
        code = status.HTTP_404_NOT_FOUND
    elif exc.code == "version_conflict":
        code = status.HTTP_409_CONFLICT
    else:
        code = status.HTTP_422_UNPROCESSABLE_ENTITY
    detail: dict[str, object] = {"code": exc.code, "message": exc.message}
    if exc.tile_id is not None:
        detail["tile_id"] = exc.tile_id
    raise HTTPException(status_code=code, detail=detail) from exc


@router.post(
    "/dashboards/{dashboard_id}/publish",
    response_model=ReportVersionResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.DASHBOARD_EDIT),
    ],
)
async def publish_report_endpoint(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    body: PublishReportRequest,
    request: Request,
) -> ReportVersionResponse:
    await _require_dashboard_editor(
        workspace_id,
        dashboard_id,
        request.state.user_id,
    )
    try:
        published = await publish_report(
            workspace_id,
            dashboard_id,
            expected_dashboard_version=body.expected_version,
            published_by=request.state.user_id,
            acknowledged_gap_keys=frozenset(body.acknowledged_gap_keys),
            acknowledge_source_outage=body.acknowledge_source_outage,
        )
    except ReportPublishRefused as exc:
        _raise_publish_refusal(exc)
    return _to_report_version_response(published, current_id=published.id)


def _to_publish_readiness_response(
    readiness: PublishReadiness,
) -> PublishReadinessResponse:
    return PublishReadinessResponse(
        dashboard_version=readiness.dashboard_version,
        can_publish=readiness.can_publish,
        blockers=[
            PublishBlockerItem(
                code=blocker.code,
                tile_id=blocker.tile_id,
                tile_title=blocker.tile_title,
                message=blocker.message,
            )
            for blocker in readiness.blockers
        ],
        gaps=[
            PublishGapItem(key=gap.key, title=gap.title, message=gap.message)
            for gap in readiness.gaps
        ],
        source_outage=SourceOutageResponse(
            required=readiness.source_outage.required,
            tile_ids=list(readiness.source_outage.tile_ids),
            oldest_cached_at=readiness.source_outage.oldest_cached_at,
            max_age_seconds=readiness.source_outage.max_age_seconds,
        ),
        published_version=readiness.published_version,
        has_unpublished_changes=readiness.has_unpublished_changes,
        draft_changes=list(readiness.draft_changes),
        recipe_changes=[
            RecipeChangeItem(
                tile_id=change.tile_id,
                tile_title=change.tile_title,
                reason=change.reason,
            )
            for change in readiness.recipe_changes
        ],
        title=readiness.title,
        title_accepted=readiness.title_accepted,
        title_status=readiness.title_status,
    )


@router.get(
    "/dashboards/{dashboard_id}/publish-readiness",
    response_model=PublishReadinessResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.DASHBOARD_EDIT),
    ],
)
async def publish_readiness_endpoint(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    request: Request,
) -> PublishReadinessResponse:
    """Read-only publish-readiness check — same editor gating as `/publish`.

    Backed by the exact same `evaluate_publish_readiness` blocker/gap/outage
    evaluation `publish_report` raises from under its own locks, so this
    endpoint and an actual publish attempt can never disagree.
    """
    await _require_dashboard_editor(
        workspace_id,
        dashboard_id,
        request.state.user_id,
    )
    readiness = await evaluate_publish_readiness(workspace_id, dashboard_id)
    if readiness is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dashboard not found for workspace",
        )
    return _to_publish_readiness_response(readiness)


@router.post(
    "/dashboards/{dashboard_id}/published/refresh",
    response_model=RefreshPublishedReportResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.DASHBOARD_EDIT),
    ],
)
async def refresh_published_report_endpoint(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    request: Request,
) -> RefreshPublishedReportResponse:
    await _require_dashboard_editor(
        workspace_id,
        dashboard_id,
        request.state.user_id,
    )
    result = await refresh_published_report(
        workspace_id,
        dashboard_id,
        pool=build_customer_pool(),
        requested_by=request.state.user_id,
    )
    if result.status == "not_found" or result.report is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Published report not found",
        )
    if result.status == "superseded":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=result.error,
        )
    return RefreshPublishedReportResponse(
        status=cast(Literal["refreshed", "failed"], result.status),
        error=result.error,
        report=_to_report_version_response(result.report, current_id=result.report.id),
    )


@router.put(
    "/dashboards/{dashboard_id}/refresh-policy",
    response_model=HydratedDashboardResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.DASHBOARD_EDIT),
    ],
)
async def update_report_refresh_policy_endpoint(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    body: UpdateReportRefreshPolicyRequest,
    request: Request,
) -> HydratedDashboardResponse:
    await _require_dashboard_editor(
        workspace_id,
        dashboard_id,
        request.state.user_id,
    )
    updated = await set_report_refresh_policy(
        workspace_id,
        dashboard_id,
        freshness_policy_seconds=body.freshness_policy_seconds,
        refresh_schedule=body.refresh_schedule,
    )
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Report not found",
        )
    return await _hydrate_for_user(
        workspace_id,
        updated,
        user_id=request.state.user_id,
    )


def _export_timezone(value: str) -> ZoneInfo:
    try:
        return ZoneInfo(value)
    except ZoneInfoNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Unknown export timezone",
        ) from exc


def _export_filename(value: str, fallback: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug[:80] or fallback


def _csv_filename(title: str, payload: dict[str, object]) -> str:
    # SQL aliases can name the original month long after the Period changes.
    # Preserve those headers for spreadsheets and date the downloaded file.
    stem = _export_filename(title, "artifact")
    label = payload.get("window")
    if payload.get("period_applies") and isinstance(label, dict):
        window = window_from_label(label)
        if window is not None:
            day = timedelta(days=1)
            stem += f"-{window.start}-to-{window.end - day}"
            if payload.get("period_compares"):
                stem += f"-vs-{window.previous_start}-to-{window.previous_end - day}"
    return f"{stem}.csv"


def _export_selections(
    *,
    filters: list[str] | None,
    date_range: str | None,
    date_preset: str | None,
) -> dict[str, object]:
    return {
        "filters": filters or [],
        "date_range": date_range,
        "date_preset": date_preset,
    }


def _require_dashboard_export_access() -> DependsParam:
    """Keep the established direct-export guards, with a token-aware branch.

    A non-empty share token is authorized inside the export handlers through
    the same globally-resolved membership path as Report reads. Empty tokens
    deliberately reach that handler too, where they receive the generic 404.
    Calls without a token continue through the exact existing dependencies.
    """
    workspace_dependency = require_workspace_scope().dependency
    capability_dependency = require_capability(Capability.DASHBOARD_VIEW).dependency
    if not callable(workspace_dependency) or not callable(capability_dependency):
        raise AssertionError("Export access dependencies must be callable")

    async def dependency(
        workspace_id: uuid.UUID,
        dashboard_id: uuid.UUID,
        request: Request,
    ) -> None:
        del dashboard_id
        if "share_token" in request.query_params:
            return
        await workspace_dependency(workspace_id, request)
        await capability_dependency(workspace_id, request)

    dependency.required_capability = Capability.DASHBOARD_VIEW  # type: ignore[attr-defined]
    return cast(DependsParam, Depends(dependency))


async def _get_export_dashboard(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    request: Request,
    *,
    share_token: str | None,
) -> tuple[uuid.UUID, uuid.UUID, StoredDashboard]:
    """Resolve the authorized Report for an export request.

    Direct exports keep their existing workspace/capability dependencies.
    A supplied token (including an empty one) is always treated as a share
    request, so it cannot fall back to a direct Admin or Report grant.
    """
    if share_token is None:
        user_id = request.state.user_id
        dashboard = await _get_dashboard_with_view_access(
            workspace_id,
            user_id,
            dashboard_id,
        )
        return workspace_id, user_id, dashboard

    if not share_token:
        raise _NonEnumeratingShareDenial()
    resolved_workspace_id, _saved_view = await _resolve_public_share_scope(
        dashboard_id,
        share_token=share_token,
    )
    if resolved_workspace_id is None:
        raise _NonEnumeratingShareDenial()
    user_id = await _require_dashboard_read_user_id(
        request,
        resolved_workspace_id,
        share_token=share_token,
    )
    dashboard = await _get_dashboard_with_view_access(
        resolved_workspace_id,
        user_id,
        dashboard_id,
        share_token=share_token,
    )
    if dashboard.published_version_id is None:
        raise _NonEnumeratingShareDenial()
    return resolved_workspace_id, user_id, dashboard


async def _record_report_export(
    *,
    workspace_id: uuid.UUID,
    dashboard: StoredDashboard,
    request: Request,
    export_format: Literal["csv", "pdf"],
    source: Literal["draft", "published"],
    report_version_id: uuid.UUID | None,
    report_version_number: int | None,
    freshness: datetime | None,
    tile_id: str | None,
    controls: dict[str, object],
    timezone_name: str,
    generated_at: datetime,
) -> None:
    role = await resolve_role(workspace_id, request.state.user_id)
    await record_event(
        workspace_id,
        dashboard.id,
        "dashboard.exported",
        payload={
            "format": export_format,
            # What was actually exported: a live editor-only draft snapshot,
            # or the frozen publication. Never inferred after the fact from
            # the dashboard's current state — recorded from the same value
            # that decided which data was read.
            "source": source,
            "dataset_id": str(dashboard.dataset_id),
            "report_version_id": (
                str(report_version_id) if report_version_id is not None else None
            ),
            "report_version": report_version_number,
            "tile_id": tile_id,
            "workspace_role": role.value if role is not None else None,
            "dataset_view": await resolve_dataset_access(
                workspace_id,
                request.state.user_id,
                dashboard.dataset_id,
                DatasetAccess.VIEW,
            ),
            "dashboard_edit": await resolve_dashboard_edit_access(
                workspace_id,
                request.state.user_id,
                dashboard,
            ),
            "controls": controls,
            "timezone": timezone_name,
            "generated_at": generated_at.isoformat(),
            "freshness": freshness.isoformat() if freshness is not None else None,
        },
        created_by=request.state.user_id,
    )


def _require_export_selection(payload: dict[str, object]) -> None:
    # The interactive reader can label a fallback. Exporting its numbers
    # under the requested filters or dates would silently change their meaning.
    if payload.get("reason") in {
        "injection_failed",
        "anchor_unavailable",
        "query_failed",
    }:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The selected controls could not be applied to this data artifact.",
        )


@router.get(
    "/dashboards/{dashboard_id}/tiles/{tile_id}/export.csv",
    response_class=Response,
    dependencies=[_require_dashboard_export_access()],
)
async def export_dashboard_tile_csv_endpoint(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    tile_id: str,
    request: Request,
    filters: Annotated[list[str] | None, Query()] = None,
    date_range: str | None = None,
    date_preset: str | None = None,
    timezone: str = "UTC",
    source: Literal["draft", "published"] | None = None,
    breakdown: str | None = None,
) -> Response:
    timezone_info = _export_timezone(timezone)
    share_token = request.query_params.get("share_token")
    workspace_id, user_id, dashboard = await _get_export_dashboard(
        workspace_id,
        dashboard_id,
        request,
        share_token=share_token,
    )
    is_editor = share_token is None and await resolve_dashboard_edit_access(
        workspace_id,
        user_id,
        dashboard,
    )
    if share_token is not None and source == "draft":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tile pin not found for dashboard",
        )
    if source == "draft" and not is_editor:
        # Same denial shape as any other unauthorized attempt to read the
        # live draft (e.g. `_load_tile_pin` for a non-editor) — a viewer
        # asking for `source=draft` learns nothing beyond "not found".
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tile pin not found for dashboard",
        )
    resolved_source: Literal["draft", "published"] = (
        (source or "draft") if is_editor else "published"
    )
    force_published = share_token is not None or resolved_source == "published"

    payload = await _get_tile_data_response(
        workspace_id,
        dashboard_id,
        tile_id,
        request,
        share_token=share_token,
        filters=filters,
        date_range=date_range,
        date_preset=date_preset,
        force_published=force_published,
        include_export_rows=True,
        breakdown=breakdown,
    )
    _require_export_selection(payload)
    raw_spec = payload.get("widget_spec")
    raw_rows = payload.get("_export_rows")
    rows = artifact_rows(
        [row for row in raw_rows if isinstance(row, dict)]
        if isinstance(raw_rows, list)
        else None,
        raw_spec if isinstance(raw_spec, dict) else None,
        separate_comparison=bool(payload.get("_separate_comparison")),
    )

    # The audit row and the `X-EtchBI-Freshness` header must describe what was
    # ACTUALLY exported, not the publication regardless of source (the bug
    # this fixes): re-resolve the same tile through the same source the data
    # itself came from, and read that pin's own `last_refreshed_at`.
    report_version_id: uuid.UUID | None = None
    report_version_number: int | None = None
    if resolved_source == "published":
        report = await get_report_version(workspace_id, dashboard_id)
        if report is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Published report not found",
            )
        report_version_id = report.id
        report_version_number = report.version
        _, _, pin = await _load_published_tile_pin(workspace_id, dashboard, tile_id)
    else:
        _, _, pin = await _load_tile_pin(
            workspace_id,
            user_id,
            dashboard_id,
            tile_id,
        )
    freshness = pin.last_refreshed_at

    generated_at = datetime.now(UTC)
    controls = _export_selections(
        filters=filters,
        date_range=date_range,
        date_preset=date_preset,
    )
    await _record_report_export(
        workspace_id=workspace_id,
        dashboard=dashboard,
        request=request,
        export_format="csv",
        source=resolved_source,
        report_version_id=report_version_id,
        report_version_number=report_version_number,
        freshness=freshness,
        tile_id=tile_id,
        controls=controls,
        timezone_name=timezone_info.key,
        generated_at=generated_at,
    )
    title = (
        str(raw_spec.get("title"))
        if isinstance(raw_spec, dict) and raw_spec.get("title")
        else pin.title or "artifact"
    )
    return Response(
        content=encode_csv(rows),
        media_type="text/csv",
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": (
                f'attachment; filename="{_csv_filename(title, payload)}"'
            ),
            "X-EtchBI-Generated-At": generated_at.isoformat(),
            "X-EtchBI-Timezone": timezone_info.key,
            "X-EtchBI-Freshness": (
                freshness.isoformat() if freshness is not None else "unknown"
            ),
        },
    )


@router.get(
    "/dashboards/{dashboard_id}/export.pdf",
    response_class=Response,
    dependencies=[_require_dashboard_export_access()],
)
async def export_published_report_pdf_endpoint(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    request: Request,
    filters: Annotated[list[str] | None, Query()] = None,
    date_range: str | None = None,
    date_preset: str | None = None,
    timezone: str = "UTC",
    breakdowns: Annotated[list[str] | None, Query()] = None,
) -> Response:
    timezone_info = _export_timezone(timezone)
    tile_breakdowns = _parse_tile_breakdowns(breakdowns or [])
    share_token = request.query_params.get("share_token")
    workspace_id, _user_id, dashboard = await _get_export_dashboard(
        workspace_id,
        dashboard_id,
        request,
        share_token=share_token,
    )
    if share_token is not None and request.query_params.get("source") == "draft":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Published report not found",
        )
    report = await get_report_version(workspace_id, dashboard_id)
    if report is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Published report not found",
        )
    generated_at = datetime.now(UTC)
    controls = _export_selections(
        filters=filters,
        date_range=date_range,
        date_preset=date_preset,
    )
    export_tiles: list[tuple[str, dict[str, object] | None]] = []
    for item in report.layout:
        if item.get("item_type") == "decoration":
            snapshot = report.tile_snapshots.get(str(item.get("i", "")), {})
            spec = snapshot.get("widget_spec")
            heading = spec.get("text") if isinstance(spec, dict) else None
            if isinstance(heading, str):
                export_tiles.append((heading, {"widget": "section_heading"}))
            continue
        tile_id = str(item.get("i", ""))
        payload = await _get_tile_data_response(
            workspace_id,
            dashboard_id,
            tile_id,
            request,
            share_token=share_token,
            filters=filters,
            date_range=date_range,
            date_preset=date_preset,
            force_published=True,
            report_override=report,
            breakdown=tile_breakdowns.get(tile_id),
        )
        _require_export_selection(payload)
        raw_spec = {} if payload.get("empty_reason") else payload.get("widget_spec")
        spec = raw_spec if isinstance(raw_spec, dict) else None
        snapshot = report.tile_snapshots.get(tile_id, {})
        title = snapshot.get("pin_title") or (spec or {}).get("title") or tile_id
        export_tiles.append((str(title), spec))

    report_period = (
        report.controls.get("period") if isinstance(report.controls, dict) else None
    )
    if not isinstance(report_period, dict):
        report_period = None

    lines = report_pdf_lines(
        title=report.title,
        version=report.version,
        generated_at=generated_at,
        freshness=report.last_refreshed_at,
        timezone=timezone_info,
        controls=controls,
        report_period=report_period,
        tiles=export_tiles,
    )

    await _record_report_export(
        workspace_id=workspace_id,
        dashboard=dashboard,
        request=request,
        export_format="pdf",
        source="published",
        report_version_id=report.id,
        report_version_number=report.version,
        freshness=report.last_refreshed_at,
        tile_id=None,
        controls=controls,
        timezone_name=timezone_info.key,
        generated_at=generated_at,
    )
    return Response(
        content=encode_text_pdf(lines),
        media_type="application/pdf",
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": (
                f'attachment; filename="{_export_filename(report.title, "report")}.pdf"'
            ),
            "X-EtchBI-Generated-At": generated_at.isoformat(),
            "X-EtchBI-Timezone": timezone_info.key,
            "X-EtchBI-Freshness": (
                report.last_refreshed_at.isoformat()
                if report.last_refreshed_at is not None
                else "unknown"
            ),
        },
    )


@router.get(
    "/dashboards/{dashboard_id}/versions",
    response_model=list[ReportVersionResponse],
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.DASHBOARD_EDIT),
    ],
)
async def list_report_versions_endpoint(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    request: Request,
) -> list[ReportVersionResponse]:
    dashboard = await _require_dashboard_editor(
        workspace_id,
        dashboard_id,
        request.state.user_id,
    )
    versions = await list_report_versions(workspace_id, dashboard_id)
    return [
        _to_report_version_response(
            version,
            current_id=dashboard.published_version_id,
        )
        for version in versions
    ]


@router.post(
    "/dashboards/{dashboard_id}/versions/{report_version}/restore",
    response_model=RestoreReportVersionResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.DASHBOARD_EDIT),
    ],
)
async def restore_report_version_endpoint(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    report_version: int,
    body: RestoreReportVersionRequest,
    request: Request,
) -> RestoreReportVersionResponse:
    await _require_dashboard_editor(
        workspace_id,
        dashboard_id,
        request.state.user_id,
    )
    result = await restore_report_version(
        workspace_id,
        dashboard_id,
        report_version,
        expected_dashboard_version=body.expected_version,
        restored_by=request.state.user_id,
    )
    if result == "version_conflict":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Dashboard version conflict — reload and retry",
        )
    if result == "not_found":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Report version not found",
        )
    assert isinstance(result, RestoreOutcome)
    restored = await get_dashboard(workspace_id, dashboard_id)
    if restored is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dashboard not found for workspace",
        )
    hydrated = await _hydrate_for_user(
        workspace_id,
        restored,
        user_id=request.state.user_id,
    )
    return RestoreReportVersionResponse(
        **hydrated.model_dump(), operation_id=result.operation_id
    )


@router.put(
    "/dashboards/{dashboard_id}/controls",
    response_model=HydratedDashboardResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.DASHBOARD_EDIT),
    ],
)
async def update_dashboard_controls_endpoint(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    body: DashboardControls,
    request: Request,
) -> HydratedDashboardResponse:
    """Persist the declared control bar (Period, filter kinds + cascade).

    Only a Report editor may change the controls. The blob is validated by the
    DashboardControls model (version stamp, declared depends_on targets,
    no cycles) before it is stored.
    """
    previous = await _require_dashboard_editor(
        workspace_id,
        dashboard_id,
        request.state.user_id,
    )
    # Persist the declared control bar: the Period and the filters.
    controls = body.model_dump(mode="json")
    updated = await set_controls(workspace_id, dashboard_id, controls)
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dashboard not found for workspace",
        )
    assert isinstance(updated, StoredDashboard)
    # One compact structured operation per manual controls PUT (story 17):
    # the blob is persisted atomically, so one op snapshots before/after and
    # undo restores the whole bar in a single reversible step.
    controls_operation = controls_diff_operation(previous.controls, controls)
    if controls_operation is not None:
        # Best-effort: the controls blob is already persisted (see above).
        await record_operation_best_effort(
            workspace_id,
            dashboard_id,
            controls_operation,
            summary=timeline_item(controls_operation),
            source="manual",
        )
    return await _hydrate_for_user(
        workspace_id,
        updated,
        user_id=request.state.user_id,
    )


@router.put(
    "/dashboards/{dashboard_id}/visibility",
    response_model=HydratedDashboardResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.DASHBOARD_VIEW),
    ],
)
async def update_dashboard_visibility_endpoint(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    body: UpdateDashboardVisibilityRequest,
    request: Request,
) -> HydratedDashboardResponse:
    dashboard = await _require_dashboard_share_manage(
        workspace_id,
        request.state.user_id,
        dashboard_id,
    )
    if (
        dashboard.published_version_id is not None
        and body.visibility is DashboardVisibility.WORKSPACE
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Published reports can be shared only with Dataset members",
        )
    updated = await set_visibility(workspace_id, dashboard_id, body.visibility)
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dashboard not found for workspace",
        )
    await record_event(
        workspace_id,
        dashboard_id,
        "dashboard.visibility_changed",
        payload={
            "from_visibility": dashboard.visibility.value,
            "to_visibility": updated.visibility.value,
        },
        created_by=request.state.user_id,
    )
    return await _hydrate_for_user(
        workspace_id,
        updated,
        user_id=request.state.user_id,
    )


@router.get(
    "/dashboards/{dashboard_id}/shares",
    response_model=DashboardSharesResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.DASHBOARD_VIEW),
    ],
)
async def get_dashboard_shares_endpoint(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    request: Request,
) -> DashboardSharesResponse:
    await _require_dashboard_share_manage(
        workspace_id,
        request.state.user_id,
        dashboard_id,
    )
    viewers = [
        _to_dashboard_share_viewer_response(member)
        for member in await list_viewer_grants(workspace_id, dashboard_id)
    ]
    # Editors must be able to retire a suspended grant without first
    # restoring the recipient's access to the underlying Dataset.
    return DashboardSharesResponse(
        viewers=[v for v in viewers if v.has_dataset_access or v.has_viewer_grant],
        links=[
            _to_dashboard_share_link_response(link)
            for link in await list_share_links(workspace_id, dashboard_id)
        ],
    )


@router.put(
    "/dashboards/{dashboard_id}/shares/viewers/{member_id}",
    response_model=DashboardShareViewerResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.DASHBOARD_VIEW),
    ],
)
async def put_dashboard_viewer_grant_endpoint(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    member_id: uuid.UUID,
    request: Request,
) -> DashboardShareViewerResponse:
    dashboard = await _require_dashboard_share_manage(
        workspace_id,
        request.state.user_id,
        dashboard_id,
    )
    if not await resolve_dataset_access(
        workspace_id,
        member_id,
        dashboard.dataset_id,
        DatasetAccess.VIEW,
    ):
        raise PermissionDenied(
            "Give this person Dataset access before granting Report access."
        )
    members = await list_viewer_grants(workspace_id, dashboard_id)
    member = next((item for item in members if item.user_id == member_id), None)
    if member is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace member not found for dashboard sharing",
        )

    await set_viewer_grant(
        workspace_id,
        dashboard_id,
        member_id,
        granted_by=request.state.user_id,
    )
    await record_event(
        workspace_id,
        dashboard_id,
        "dashboard.viewer_granted",
        payload={"user_id": str(member_id)},
        created_by=request.state.user_id,
    )

    updated_members = await list_viewer_grants(workspace_id, dashboard_id)
    updated_member = next(
        (item for item in updated_members if item.user_id == member_id),
        None,
    )
    if updated_member is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace member not found for dashboard sharing",
        )
    return _to_dashboard_share_viewer_response(updated_member)


@router.delete(
    "/dashboards/{dashboard_id}/shares/viewers/{member_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.DASHBOARD_VIEW),
    ],
)
async def delete_dashboard_viewer_grant_endpoint(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    member_id: uuid.UUID,
    request: Request,
) -> Response:
    await _require_dashboard_share_manage(
        workspace_id,
        request.state.user_id,
        dashboard_id,
    )
    if not await revoke_viewer_grant(workspace_id, dashboard_id, member_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Viewer grant not found for dashboard",
        )
    await record_event(
        workspace_id,
        dashboard_id,
        "dashboard.viewer_revoked",
        payload={"user_id": str(member_id)},
        created_by=request.state.user_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/dashboards/{dashboard_id}/shares/links",
    response_model=DashboardShareLinkResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.DASHBOARD_VIEW),
    ],
)
async def post_dashboard_share_link_endpoint(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    request: Request,
    body: CreateDashboardShareLinkRequest | None = None,
) -> DashboardShareLinkResponse:
    dashboard = await _require_dashboard_share_manage(
        workspace_id,
        request.state.user_id,
        dashboard_id,
    )
    if dashboard.published_version_id is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Publish the report before creating a share link.",
        )
    created = await create_share_link(
        workspace_id,
        dashboard_id,
        created_by=request.state.user_id,
        saved_view=(
            body.saved_view.model_dump(mode="json", exclude_none=True)
            if body is not None and body.saved_view is not None
            else None
        ),
    )
    await record_event(
        workspace_id,
        dashboard_id,
        "dashboard.share_link_created",
        payload={
            "link_id": str(created.id),
            "has_saved_view": created.saved_view is not None,
        },
        created_by=request.state.user_id,
    )
    base_url = get_settings().etchbi_public_app_url
    share_url = (
        f"{base_url}/datasets/{dashboard.dataset_id}/dashboards/{dashboard.id}"
        f"?share_token={created.share_token}"
    )
    return _to_dashboard_share_link_response(created, share_url=share_url)


@router.delete(
    "/dashboards/{dashboard_id}/shares/links/{link_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.DASHBOARD_VIEW),
    ],
)
async def delete_dashboard_share_link_endpoint(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    link_id: uuid.UUID,
    request: Request,
) -> Response:
    await _require_dashboard_share_manage(
        workspace_id,
        request.state.user_id,
        dashboard_id,
    )
    revoked = await revoke_share_link(workspace_id, dashboard_id, link_id)
    if revoked is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Share link not found for dashboard",
        )
    await record_event(
        workspace_id,
        dashboard_id,
        "dashboard.share_link_revoked",
        payload={"link_id": str(link_id)},
        created_by=request.state.user_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete(
    "/dashboards/{dashboard_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.DASHBOARD_EDIT),
    ],
)
async def soft_delete_dashboard_endpoint(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    request: Request,
) -> Response:
    await _require_dashboard_editor(
        workspace_id,
        dashboard_id,
        request.state.user_id,
    )
    deleted = await soft_delete_dashboard(workspace_id, dashboard_id)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dashboard not found for workspace",
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/dashboards/{dashboard_id}/restore",
    response_model=HydratedDashboardResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.DASHBOARD_EDIT),
    ],
)
async def restore_dashboard_endpoint(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    request: Request,
) -> HydratedDashboardResponse:
    await _require_dashboard_editor(
        workspace_id,
        dashboard_id,
        request.state.user_id,
        include_deleted=True,
    )
    result: RestoreResult = await restore_dashboard(workspace_id, dashboard_id)
    if result == "expired":
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="Dashboard can no longer be restored",
        )
    dashboard = await get_dashboard(workspace_id, dashboard_id)
    if dashboard is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dashboard not found for workspace",
        )
    return await _hydrate_for_user(
        workspace_id,
        dashboard,
        user_id=request.state.user_id,
    )


def _layout_item_for(
    dashboard: StoredDashboard,
    item_id: str,
) -> dict[str, object] | None:
    for item in dashboard.layout:
        if str(item.get("i")) == item_id:
            return dict(item)
    return None


async def _record_tile_added_operation(
    *,
    workspace_id: uuid.UUID,
    dashboard: StoredDashboard,
    pin: StoredPin,
    source: Literal["ai", "manual"] = "manual",
    conversation_id: uuid.UUID | None = None,
    turn_id: uuid.UUID | None = None,
) -> OperationRecord | None:
    """Record an undoable AddTileOp for a pin that landed on the layout."""
    item = _layout_item_for(dashboard, str(pin.id))
    if item is None:
        return None
    raw_widget = pin.widget_spec.get("widget")
    operation = AddTileOp(
        tile_id=str(pin.id),
        tile_title=pin.title,
        widget_type=raw_widget if isinstance(raw_widget, str) else None,
        layout_item=item,
    )
    # Best-effort: the pin is already created and attached by the time we
    # record, so a recording failure must not 500 a succeeded add (clients
    # retry, and the retried create is not idempotent → duplicate tile).
    return await record_operation_best_effort(
        workspace_id,
        dashboard.id,
        operation,
        summary=timeline_item(operation),
        source=source,
        conversation_id=conversation_id,
        turn_id=turn_id,
    )


# ---------------------------------------------------------------------------
# Shared report construction helpers
# ---------------------------------------------------------------------------


# The Report Brief's goal is a concise statement of the user's objective.
_BRIEF_GOAL_FALLBACK = "Confirmed dashboard plan"
_BRIEF_GOAL_MAX_CHARS = 140
_SENTENCE_END = re.compile(r"^.*?[.!?](?=\s|$)", re.DOTALL)


# ---------------------------------------------------------------------------
# Dashboard operation timeline + undo (dashboard AI editing workspace PRD)
# ---------------------------------------------------------------------------


def _operation_item(item: OperationTimelineItem) -> DashboardOperationItem:
    return DashboardOperationItem(
        id=item.id,
        seq=item.seq,
        op_type=item.op_type,
        status=item.status,
        summary=item.summary,
        created_at=item.created_at,
        undoable=item.undoable,
    )


def _operation_item_from_record(record: OperationRecord) -> DashboardOperationItem:
    return DashboardOperationItem(
        id=record.id,
        seq=record.seq,
        op_type=record.op_type,
        status=record.status,
        summary=record.summary,
        created_at=record.created_at,
        undoable=record.undoable,
        undone_at=record.undone_at,
    )


@router.get(
    "/dashboards/{dashboard_id}/operations",
    response_model=DashboardOperationsPage,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.DASHBOARD_VIEW),
    ],
)
async def list_dashboard_operations_endpoint(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = Query(default=None),
) -> DashboardOperationsPage:
    """Newest-first structured operation timeline with cursor pagination."""
    await _require_dashboard_editor(
        workspace_id,
        dashboard_id,
        request.state.user_id,
    )
    try:
        items, next_cursor = await list_operations(
            workspace_id,
            dashboard_id,
            limit=limit,
            cursor=cursor,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    return DashboardOperationsPage(
        items=[_operation_item(item) for item in items],
        next_cursor=next_cursor,
    )


@router.post(
    "/dashboards/{dashboard_id}/operations/{operation_id}/undo",
    response_model=UndoDashboardOperationResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.DASHBOARD_EDIT),
    ],
)
async def undo_dashboard_operation_endpoint(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    operation_id: uuid.UUID,
    request: Request,
) -> UndoDashboardOperationResponse:
    """Undo one reversible operation (the visible undo button, story 19).

    Workspace scoping is enforced at both layers: the API resolves the
    dashboard through view access here, and ``undo_operation`` re-scopes the
    row by workspace inside its transaction. 409 covers both "not undoable"
    (failed/noop/already-undone rows) and "state drifted since the edit".
    """
    await _require_dashboard_editor(
        workspace_id,
        dashboard_id,
        request.state.user_id,
    )
    record = await get_operation(workspace_id, operation_id)
    if record is None or record.dashboard_id != dashboard_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Operation not found for dashboard",
        )
    try:
        async with metadata_session() as session:
            undone = await undo_operation(
                session,
                operation_id,
                workspace_id=workspace_id,
            )
    except OperationNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except (OperationNotUndoableError, OperationStateConflictError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    updated_dashboard = await get_dashboard(workspace_id, dashboard_id)
    if updated_dashboard is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dashboard not found for workspace",
        )
    return UndoDashboardOperationResponse(
        operation=_operation_item_from_record(undone),
        dashboard=await _hydrate_for_user(
            workspace_id,
            updated_dashboard,
            user_id=request.state.user_id,
        ),
    )


async def _swap_tile_layout_transactionally(
    *,
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    tile_id: str,
    new_item: dict[str, object],
) -> tuple[dict[str, object], dict[str, object]]:
    """Atomically point one layout slot at a different pin.

    Returns ``(previous_layout_item, new_layout_item)``. The existing pin
    row is never touched — only the layout reference swaps, so undo can
    restore the previous item and the old tile is intact throughout.
    """
    async with metadata_session() as session:
        row = await session.execute(
            sa.select(Dashboard)
            .where(
                dashboards_table.c.workspace_id == workspace_id,
                dashboards_table.c.id == dashboard_id,
                dashboards_table.c.soft_deleted_at.is_(None),
            )
            .with_for_update()
        )
        dashboard_model = row.scalar_one_or_none()
        if dashboard_model is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Dashboard not found for workspace",
            )
        layout = [dict(item) for item in dashboard_model.layout or []]
        index = next(
            (i for i, item in enumerate(layout) if str(item.get("i")) == tile_id),
            None,
        )
        if index is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Tile not found on dashboard",
            )
        previous_item = layout[index]
        if previous_item.get("item_type") == "decoration":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Section headings cannot be replaced with a tile",
            )
        replacement = dict(new_item)
        for key in ("x", "y", "w", "h"):
            if key in previous_item:
                replacement[key] = previous_item[key]
        dashboard_model.layout = layout[:index] + [replacement] + layout[index + 1 :]
        dashboard_model.version = int(dashboard_model.version) + 1
        await session.commit()
        return previous_item, replacement


_PLAN_MAX_DURATION_SECONDS = 600
_REVISE_INTENT_MAX_DURATION_SECONDS = 90


class _ValidatedTurnSqlRun(NamedTuple):
    sql_run: dict[str, object]
    result_rows: list[dict[str, object]]
    widget_spec: dict[str, object]


def _select_validated_sql_run_for_widget(
    widget_spec: dict[str, object],
    sql_runs: Sequence[Mapping[str, object]],
    *,
    enforce_claim_fidelity: bool = True,
) -> _ValidatedTurnSqlRun | PinShapeValidationError:
    """Pick the latest SQL run whose rows can back the widget spec.

    Real Insight turns may run answer queries and then finish with diagnostic
    checks. Applying a turn must persist the query that actually shaped the
    widget, not blindly use the final diagnostic query.

    ``enforce_claim_fidelity`` gates the spec-fidelity guard
    (`check_spec_fidelity`), which asks whether the persisted spec still
    makes the SAME numeric claim as the one the caller is keeping/remapping.
    That question only makes sense when the artifact being persisted is
    supposed to stand in for something already on screen — Keep, harvest, and
    "pin this turn" all create a brand-new pin whose only job is to freeze
    the turn's own claim faithfully. A *regeneration* (`save_from_turn`)
    intentionally overwrites an existing pin's SQL/widget/rows with a new
    turn's answer; the old widget it is replacing (e.g. a `prose` placeholder)
    is not a claim the new one owes agreement with, so callers on that path
    pass ``enforce_claim_fidelity=False`` and rely on `validate_pin_shape`
    alone to confirm the new widget can actually be built from its own rows.
    """
    selected = select_widget_sql_run(
        widget_spec,
        sql_runs,
        enforce_claim_fidelity=enforce_claim_fidelity,
    )
    if isinstance(selected, PinShapeValidationError):
        return selected
    return _ValidatedTurnSqlRun(
        sql_run=selected.sql_run,
        result_rows=selected.rows,
        widget_spec=selected.widget_spec,
    )


def _raise_shape_validation_error(error: PinShapeValidationError) -> NoReturn:
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=error.message,
    )


async def _create_pin_from_turn(
    *,
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    dashboard_id: uuid.UUID | None,
    turn_id: uuid.UUID,
    created_by: uuid.UUID | None,
    layout_hint: LayoutHint | None,
    origin: str,
    prefetched_turn: StoredConversationTurn | None = None,
    semantic_placement: bool = False,
    visual_id: str | None = None,
    session: AsyncSession | None = None,
) -> StoredPin:
    """Pin a turn's answer. ``dashboard_id=None`` saves it without placing it.

    ``visual_id`` names which of the answer's visuals this Pin keeps; the caller
    passes that visual's view of the turn as ``prefetched_turn``.
    """
    # HTTPException is intentional here: callers in the build stream catch it
    # via the per-tile `except Exception` block and emit it as TILE_FAILED.
    turn: StoredConversationTurn | None
    if prefetched_turn is not None and prefetched_turn.id == turn_id:
        turn = prefetched_turn
    else:
        turn = await get_turn(workspace_id, turn_id)
    if turn is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Turn not found",
        )
    if turn.role != "assistant":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only assistant turns can be pinned",
        )
    if turn.widget_spec is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Turn has no widget to pin",
        )
    if not turn.sql_runs:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Turn has no SQL result to pin",
        )
    conversation = await get_conversation(workspace_id, turn.conversation_id)
    if conversation is None or conversation.dataset_id != dataset_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Turn does not belong to this dashboard dataset",
        )
    try:
        WidgetRegistry().parse(turn.widget_spec)
    except WidgetSpecError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    # The published widget is what the card drew. Remap over the persisted
    # sample still has to succeed (refresh will draw that projection) and
    # match the numeric claim, but first paint must not become a shorter
    # chart because result_sample was a prefix of the painted items.
    selected_sql_run = _select_validated_sql_run_for_widget(
        turn.widget_spec,
        turn.sql_runs,
    )
    if isinstance(selected_sql_run, PinShapeValidationError):
        _raise_shape_validation_error(selected_sql_run)

    turns = await list_turns(workspace_id, turn.conversation_id)
    question = question_for_assistant_turn(turns, turn.id)
    if question is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not resolve the source question for this turn",
        )

    published_spec = turn.widget_spec
    draft = PinDraft(
        dataset_id=dataset_id,
        conversation_id=turn.conversation_id,
        turn_id=turn.id,
        visual_id=visual_id,
        title=resolve_tile_title(
            widget_spec=published_spec,
            question=question,
        ),
        original_question=question,
        sql=str(selected_sql_run.sql_run.get("sql", "")),
        widget_spec=published_spec,
        prose=turn.content or "",
        widget_catalog_version=CATALOG_VERSION,
        skill_version=default_pin_skill_version(),
        created_by=created_by,
        origin=origin,
        semantic_layer_version=turn.semantic_layer_version,
        context_policy_version=turn.context_policy_version,
    )
    if session is not None:
        model = await persist_pin_in_session(
            session,
            workspace_id,
            dashboard_id,
            draft,
            result_rows=selected_sql_run.result_rows,
            layout_hint=layout_hint,
            place=dashboard_id is not None,
            semantic_placement=semantic_placement,
        )
        from backend.storage.pins import to_stored_pin

        pin = to_stored_pin(model)
    else:
        pin = await persist_pin_to_dashboard(
            workspace_id,
            dashboard_id,
            draft,
            result_rows=selected_sql_run.result_rows,
            layout_hint=layout_hint,
            place=dashboard_id is not None,
            semantic_placement=semantic_placement,
        )
    return pin


# Shared with authoring_workspace — one implementation of the layout walk.
_layout_pin_ids = layout_pin_ids


# ---------------------------------------------------------------------------
# Save turn back to dashboard tile (regenerate mode)
# ---------------------------------------------------------------------------
