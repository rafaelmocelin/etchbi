"""Apply one conversation edit tool through existing operations + policy."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import ValidationError

from backend.api.authoring_workspace import load_pin_tile_info
from backend.api.operation_summary import timeline_item
from backend.canvas_edit.filter_scope import (
    TileColumns,
    incompatible_tiles,
    resolve_filter_scope,
)
from backend.canvas_edit.recompose import recompose_layout
from backend.canvas_edit.revision import check_revision
from backend.canvas_edit.target import (
    ArtifactCandidate,
    TargetResolution,
    resolve_target,
)
from backend.canvas_edit.tools import CONVERSATION_EDIT_TOOLS
from backend.reports.titles import title_override
from backend.shared.db import metadata_session
from backend.shared.errors import (
    OperationNotUndoableError,
    OperationStateConflictError,
    WidgetSpecError,
)
from backend.storage.dashboard_controls import (
    ControlFilterDeclaration,
    DashboardControls,
)
from backend.storage.dashboard_operations import (
    AddControlOp,
    AddHeadingOp,
    DashboardOperation,
    EditControlOp,
    MoveResizeTileOp,
    RemoveControlOp,
    RemoveHeadingOp,
    RemoveTileOp,
    RetitleDashboardOp,
    RetitleTileOp,
    SwapWidgetOp,
    list_operations,
    record_operation,
    undo_operation,
)
from backend.storage.dashboards import StoredDashboard, set_controls, update_dashboard
from backend.storage.pins import get_pin
from backend.widgets.registry import WidgetRegistry
from backend.widgets.specs import SectionHeadingWidgetSpec
from backend.widgets.swap import synthesize_swap_spec

__all__ = ["ApplyResult", "apply_edit"]

_WIDGETS = WidgetRegistry()
_TARGETED = frozenset({"retitle_tile", "remove_tile", "swap_widget"})


@dataclass(frozen=True, slots=True)
class ApplyResult:
    status: Literal["applied", "clarify", "denied", "conflict", "failed"]
    operation_id: uuid.UUID | None = None
    dashboard: StoredDashboard | None = None
    summary: str | None = None
    undoable: bool = False
    clarification: str | None = None
    incompatibilities: tuple[str, ...] = ()
    current_version: int | None = None


def _as_int(value: object, default: int = 0) -> int:
    if isinstance(value, bool) or value is None:
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return default
    return default


async def apply_edit(
    workspace_id: uuid.UUID,
    dashboard: StoredDashboard,
    *,
    tool: str,
    arguments: dict[str, Any],
    can_edit: bool,
    expected_version: int | None,
    selected_tile_id: str | None = None,
    explicit_ref: str | None = None,
    utterance: str = "",
    conversation_id: uuid.UUID | None = None,
    source: Literal["ai", "manual"] = "manual",
) -> ApplyResult:
    """Authorize, resolve, validate, then persist. Never persist on deny."""
    if tool == "finish_refinement":
        return ApplyResult(status="applied", dashboard=dashboard)
    if tool not in CONVERSATION_EDIT_TOOLS:
        return ApplyResult(status="failed", summary="Unknown edit tool.")
    if not can_edit:
        return ApplyResult(
            status="denied",
            summary="You can look at this report, but you cannot change it.",
            current_version=dashboard.version,
        )

    if tool == "undo_last_operation":
        conflict = _revision_conflict(dashboard, expected_version)
        if conflict is not None:
            return conflict
        return await _undo(workspace_id, dashboard)

    candidates = await _candidates(workspace_id, dashboard)
    if tool == "retitle":
        renamed = _rename_target(arguments)
        if renamed is None:
            # The kind of thing being renamed is declared, never detected. Both
            # halves of that used to be guessed from the sentence: a regex
            # decided whether "the report" was meant, and a unique title match
            # could turn a report rename into a tile rename. "Give the report a
            # new title: Revenue" was then read as renaming the Revenue tile,
            # because the new name matched one. Rather than sharpen the regex,
            # ask — a rename is cheap to confirm and confusing to get wrong.
            return ApplyResult(
                status="clarify",
                clarification=("Should I rename the whole report, or one view on it?"),
                current_version=dashboard.version,
            )
        tool = renamed

    target = _resolve_tool_target(
        dashboard,
        candidates,
        tool=tool,
        arguments=arguments,
        selected_tile_id=selected_tile_id,
        explicit_ref=explicit_ref,
        utterance=utterance,
    )
    if tool in _TARGETED and target.status == "ambiguous":
        return _which_view(dashboard)
    if tool == "remove_tile":
        # Direct manipulation is its own confirmation. Otherwise the model says
        # whether the user actually asked for a removal, as a typed argument:
        # a removal made as a side effect of some other request is not applied.
        # This used to scan the sentence for "remove"/"delete"/"drop"/"get rid",
        # which missed "take out the Revenue tile" and "I don't need this any
        # more" and so skipped the confirmation those deserve.
        if source != "manual" and not bool(arguments.get("confirmed_removal", False)):
            return _which_view(dashboard)

    conflict = _revision_conflict(dashboard, expected_version)
    if conflict is not None:
        return conflict

    try:
        return await _apply_tool(
            workspace_id,
            dashboard,
            tool=tool,
            arguments=arguments,
            target_id=target.tile_id,
            utterance=utterance,
            conversation_id=conversation_id,
            source=source,
        )
    except ValidationError:
        return ApplyResult(
            status="failed",
            summary="That edit is not valid.",
            current_version=dashboard.version,
        )


def _which_view(dashboard: StoredDashboard) -> ApplyResult:
    return ApplyResult(
        status="clarify",
        clarification="Which view should I change? Select it, or name it uniquely.",
        current_version=dashboard.version,
    )


def _rename_target(arguments: dict[str, Any]) -> str | None:
    """Which internal rename tool a `retitle` call means. None means ask.

    Nothing here reads the request. `target` is stated or it is not, so a
    rename can no longer be reversed into the other kind behind the user's
    back — which is the whole of this change. Renaming a tile by direct
    manipulation states its target the same way, by calling `retitle_tile`
    with the tile it was performed on, and never reaches here.
    """

    target = str(arguments.get("target") or "").strip().casefold()
    if target == "report":
        return "retitle"
    if target == "tile":
        return "retitle_tile"
    return None


def _resolve_tool_target(
    dashboard: StoredDashboard,
    candidates: tuple[ArtifactCandidate, ...],
    *,
    tool: str,
    arguments: dict[str, Any],
    selected_tile_id: str | None,
    explicit_ref: str | None,
    utterance: str,
) -> TargetResolution:
    tile_id_arg = arguments.get("tile_id")
    if isinstance(tile_id_arg, str) and tile_id_arg:
        return resolve_target(explicit_ref=tile_id_arg, artifacts=candidates)
    index = arguments.get("tile_index")
    if isinstance(index, int) and 0 <= index < len(dashboard.layout):
        tile_id = str(dashboard.layout[index].get("i"))
        return TargetResolution("resolved", tile_id, "tile_index", (tile_id,))
    return resolve_target(
        explicit_ref=explicit_ref,
        selected_tile_id=selected_tile_id,
        query=utterance,
        artifacts=candidates,
        compatible_with=_compatibility_for(tool, arguments),
    )


def _compatibility_for(
    tool: str,
    arguments: dict[str, Any],
) -> Callable[[ArtifactCandidate], bool] | None:
    """What it would even mean for a view to satisfy this edit.

    The approved precedence resolves to a unique *compatible* match, not
    merely a unique one. "Draw that as a bar chart" over a canvas holding a
    KPI and a breakdown names neither, but only one of them can become a bar
    chart — asking which would be pedantry. The registry, not the sentence,
    decides that, and this narrows only the steps that were already guessing:
    an explicitly referenced or selected view is never filtered out from
    under the person who pointed at it.
    """

    if tool != "swap_widget":
        return None
    target = str(arguments.get("target_widget") or "").strip()
    if not target:
        return None
    target_key = (target.split("@", maxsplit=1)[0], 1)

    def can_become(candidate: ArtifactCandidate) -> bool:
        source = candidate.widget_type.split("@", maxsplit=1)[0]
        if not source or source == target_key[0]:
            return False
        try:
            return target_key in set(_WIDGETS.compatible_specs(source, 1))
        except WidgetSpecError:
            return False

    return can_become


async def _apply_tool(
    workspace_id: uuid.UUID,
    dashboard: StoredDashboard,
    *,
    tool: str,
    arguments: dict[str, Any],
    target_id: str | None,
    utterance: str,
    conversation_id: uuid.UUID | None,
    source: Literal["ai", "manual"],
) -> ApplyResult:
    if tool == "retitle":
        return await _retitle_report(
            workspace_id, dashboard, arguments, conversation_id, source
        )
    if tool == "retitle_tile":
        return await _retitle_tile(
            workspace_id, dashboard, target_id, arguments, conversation_id, source
        )
    if tool == "remove_tile":
        return await _remove_tile(
            workspace_id, dashboard, target_id, conversation_id, source
        )
    if tool == "swap_widget":
        return await _swap_widget(
            workspace_id, dashboard, target_id, arguments, conversation_id, source
        )
    if tool == "add_heading":
        return await _add_heading(
            workspace_id, dashboard, arguments, conversation_id, source
        )
    if tool in {
        "upsert_filter_control",
        "remove_filter_control",
        "save_control_default",
    }:
        return await _apply_control(
            workspace_id,
            dashboard,
            tool=tool,
            arguments=arguments,
            utterance=utterance,
            conversation_id=conversation_id,
            source=source,
        )
    if tool == "save_layout":
        return await _save_layout(
            workspace_id, dashboard, arguments, conversation_id, source
        )
    return ApplyResult(
        status="failed",
        summary="That edit is not available yet.",
        current_version=dashboard.version,
    )


async def _retitle_report(
    workspace_id: uuid.UUID,
    dashboard: StoredDashboard,
    arguments: dict[str, Any],
    conversation_id: uuid.UUID | None,
    source: Literal["ai", "manual"],
) -> ApplyResult:
    title = str(arguments.get("title") or "").strip()
    if not title:
        return ApplyResult(status="failed", summary="A title is required.")
    previous = dashboard.title
    updated = await update_dashboard(
        workspace_id, dashboard.id, title=title, expected_version=dashboard.version
    )
    conflict = _conflict(updated, dashboard)
    if conflict is not None:
        return conflict
    assert isinstance(updated, StoredDashboard)
    return await _record(
        workspace_id,
        updated,
        RetitleDashboardOp(previous_title=previous, new_title=title),
        conversation_id,
        source,
    )


async def _retitle_tile(
    workspace_id: uuid.UUID,
    dashboard: StoredDashboard,
    target_id: str | None,
    arguments: dict[str, Any],
    conversation_id: uuid.UUID | None,
    source: Literal["ai", "manual"],
) -> ApplyResult:
    title = str(arguments.get("title") or "").strip()
    if not title or not target_id:
        return ApplyResult(status="failed", summary="A tile and title are required.")
    try:
        pin_id = uuid.UUID(target_id)
    except ValueError:
        return ApplyResult(
            status="failed", summary="That view is no longer on the report."
        )
    pin = await get_pin(workspace_id, pin_id)
    if pin is None:
        return ApplyResult(
            status="failed", summary="That view is no longer on the report."
        )
    layout = [dict(item) for item in dashboard.layout]
    slot = next((item for item in layout if item.get("i") == target_id), None)
    if slot is None:
        return ApplyResult(
            status="failed", summary="That view is no longer on the report."
        )
    operation = RetitleTileOp.for_report(slot, pin.title, title)
    slot["pin_title_override"] = title
    updated = await update_dashboard(
        workspace_id, dashboard.id, layout=layout, expected_version=dashboard.version
    )
    conflict = _conflict(updated, dashboard)
    if conflict is not None:
        return conflict
    assert isinstance(updated, StoredDashboard)
    return await _record(workspace_id, updated, operation, conversation_id, source)


async def _remove_tile(
    workspace_id: uuid.UUID,
    dashboard: StoredDashboard,
    target_id: str | None,
    conversation_id: uuid.UUID | None,
    source: Literal["ai", "manual"],
) -> ApplyResult:
    if not target_id:
        return ApplyResult(status="failed", summary="Select a view to remove.")
    layout = [dict(item) for item in dashboard.layout]
    index = next(
        (i for i, item in enumerate(layout) if str(item.get("i")) == target_id),
        None,
    )
    if index is None:
        return ApplyResult(
            status="failed", summary="That view is no longer on the report."
        )
    removed = layout.pop(index)
    updated = await update_dashboard(
        workspace_id, dashboard.id, layout=layout, expected_version=dashboard.version
    )
    conflict = _conflict(updated, dashboard)
    if conflict is not None:
        return conflict
    assert isinstance(updated, StoredDashboard)
    if removed.get("item_type") == "decoration":
        text = ""
        spec = removed.get("widget_spec")
        if isinstance(spec, dict) and isinstance(spec.get("text"), str):
            text = str(spec["text"])
        operation: DashboardOperation = RemoveHeadingOp(
            heading_id=target_id,
            text=text,
            layout_index=index,
            layout_item=removed,
        )
    else:
        pin = None
        with suppress(ValueError):
            pin = await get_pin(workspace_id, uuid.UUID(target_id))
        operation = RemoveTileOp(
            tile_id=target_id,
            tile_title=title_override(removed)
            or (pin.title if pin is not None else None),
            layout_index=index,
            layout_item=removed,
        )
    return await _record(workspace_id, updated, operation, conversation_id, source)


async def _swap_widget(
    workspace_id: uuid.UUID,
    dashboard: StoredDashboard,
    target_id: str | None,
    arguments: dict[str, Any],
    conversation_id: uuid.UUID | None,
    source: Literal["ai", "manual"],
) -> ApplyResult:
    if not target_id:
        return ApplyResult(status="failed", summary="Select a view to change.")
    target_widget = str(arguments.get("target_widget") or "").strip()
    if not target_widget:
        return ApplyResult(status="failed", summary="A widget type is required.")
    layout = [dict(item) for item in dashboard.layout]
    index = next(
        (i for i, item in enumerate(layout) if str(item.get("i")) == target_id),
        None,
    )
    if index is None:
        return ApplyResult(
            status="failed", summary="That view is no longer on the report."
        )
    slot = layout[index]
    pin = await get_pin(workspace_id, uuid.UUID(target_id))
    if pin is None:
        return ApplyResult(
            status="failed", summary="That view is no longer on the report."
        )
    previous_override = (
        dict(override)
        if isinstance((override := slot.get("widget_override")), dict)
        else None
    )
    source_spec = previous_override or dict(pin.widget_spec or {})
    spec = synthesize_swap_spec(
        target_widget, source_spec, list(pin.last_result_rows or [])
    )
    slot["widget_override"] = spec
    updated = await update_dashboard(
        workspace_id, dashboard.id, layout=layout, expected_version=dashboard.version
    )
    conflict = _conflict(updated, dashboard)
    if conflict is not None:
        return conflict
    assert isinstance(updated, StoredDashboard)
    return await _record(
        workspace_id,
        updated,
        SwapWidgetOp(
            tile_id=target_id,
            tile_title=title_override(slot) or pin.title,
            previous_widget_override=previous_override,
            new_widget_override=spec,
        ),
        conversation_id,
        source,
    )


async def _add_heading(
    workspace_id: uuid.UUID,
    dashboard: StoredDashboard,
    arguments: dict[str, Any],
    conversation_id: uuid.UUID | None,
    source: Literal["ai", "manual"],
) -> ApplyResult:
    text = str(arguments.get("text") or "").strip()
    if not text:
        return ApplyResult(status="failed", summary="Heading text is required.")
    eyebrow = arguments.get("eyebrow")
    spec = SectionHeadingWidgetSpec(
        widget="section_heading",
        version=1,
        text=text,
        eyebrow=(
            str(eyebrow).strip()
            if isinstance(eyebrow, str) and eyebrow.strip()
            else None
        ),
    ).model_dump(mode="json", exclude_none=True)
    item_id = f"heading-{uuid.uuid4()}"
    layout = [dict(item) for item in dashboard.layout]
    layout.append(
        {
            "i": item_id,
            "x": 0,
            "y": 0,
            "w": 12,
            "h": 2,
            "item_type": "decoration",
            "widget_spec": spec,
            "user_placed": False,
        }
    )
    updated = await update_dashboard(
        workspace_id,
        dashboard.id,
        layout=recompose_layout(layout),
        expected_version=dashboard.version,
    )
    conflict = _conflict(updated, dashboard)
    if conflict is not None:
        return conflict
    assert isinstance(updated, StoredDashboard)
    heading_item = next(
        item for item in updated.layout if str(item.get("i")) == item_id
    )
    return await _record(
        workspace_id,
        updated,
        AddHeadingOp(heading_id=item_id, text=text, layout_item=heading_item),
        conversation_id,
        source,
    )


async def _apply_control(
    workspace_id: uuid.UUID,
    dashboard: StoredDashboard,
    *,
    tool: str,
    arguments: dict[str, Any],
    utterance: str,
    conversation_id: uuid.UUID | None,
    source: Literal["ai", "manual"],
) -> ApplyResult:
    previous_blob = dict(dashboard.controls) if dashboard.controls else None
    current = DashboardControls.model_validate(dashboard.controls or {"version": 1})
    incompat: tuple[str, ...] = ()
    column = str(arguments.get("column") or "").strip()

    if tool == "upsert_filter_control":
        if not column:
            return ApplyResult(status="failed", summary="A filter column is required.")
        explicit = arguments.get("scope")
        scope = resolve_filter_scope(
            column=column,
            utterance=utterance,
            explicit_scope=explicit if explicit in {"tile", "report"} else None,
            existing_global_columns=tuple(item.column for item in current.filters),
        )
        if scope.status == "clarify":
            return ApplyResult(
                status="clarify",
                clarification=(
                    "Should that filter apply to this view, or to the whole report?"
                ),
                current_version=dashboard.version,
            )
        if scope.status == "tile":
            return ApplyResult(
                status="applied",
                dashboard=dashboard,
                summary=(
                    "Tile-local filters stay on the view and are not saved as "
                    "report defaults."
                ),
            )
        incompat = await _control_incompatibilities(workspace_id, dashboard, column)
        raw_kind = arguments.get("kind")
        kind: Literal["multi_select", "required_single"] = (
            "required_single" if raw_kind == "required_single" else "multi_select"
        )
        depends = arguments.get("depends_on")
        depends_on = (
            depends.strip() if isinstance(depends, str) and depends.strip() else None
        )
        filters = [item for item in current.filters if item.column != column]
        filters.append(
            ControlFilterDeclaration(column=column, kind=kind, depends_on=depends_on)
        )
        current = current.model_copy(update={"filters": filters})
        raw_filters = (previous_blob or {}).get("filters") or []
        existing = any(
            isinstance(item, dict) and item.get("column") == column
            for item in (raw_filters if isinstance(raw_filters, list) else [])
        )
        operation: DashboardOperation = (EditControlOp if existing else AddControlOp)(
            control_type="filter",
            column=column,
            previous_controls=previous_blob,
            new_controls=current.model_dump(mode="json"),
        )
    elif tool == "remove_filter_control":
        if not column:
            return ApplyResult(status="failed", summary="A filter column is required.")
        current = current.model_copy(
            update={
                "filters": [item for item in current.filters if item.column != column]
            }
        )
        operation = RemoveControlOp(
            control_type="filter",
            column=column,
            previous_controls=previous_blob,
            new_controls=current.model_dump(mode="json"),
        )
    else:
        current = _merge_saved_defaults(current, arguments)
        operation = EditControlOp(
            control_type="filter",
            previous_controls=previous_blob,
            new_controls=current.model_dump(mode="json"),
        )

    blob = current.model_dump(mode="json")
    updated = await set_controls(
        workspace_id, dashboard.id, blob, expected_version=dashboard.version
    )
    conflict = _conflict(updated, dashboard)
    if conflict is not None:
        return conflict
    if updated is None:
        return ApplyResult(status="failed", summary="Could not save the control.")
    assert isinstance(updated, StoredDashboard)
    recorded = await _record(workspace_id, updated, operation, conversation_id, source)
    return ApplyResult(
        status=recorded.status,
        operation_id=recorded.operation_id,
        dashboard=recorded.dashboard,
        summary=recorded.summary,
        undoable=recorded.undoable,
        incompatibilities=incompat,
        current_version=updated.version,
    )


async def _control_incompatibilities(
    workspace_id: uuid.UUID,
    dashboard: StoredDashboard,
    column: str,
) -> tuple[str, ...]:
    tiles: list[TileColumns] = []
    for item in dashboard.layout:
        if item.get("item_type") == "decoration":
            continue
        tile_id = str(item.get("i") or "")
        if not tile_id:
            continue
        pin = None
        with suppress(ValueError):
            pin = await get_pin(workspace_id, uuid.UUID(tile_id))
        columns: tuple[str, ...] = ()
        if pin is not None and pin.last_result_rows:
            columns = tuple(str(key) for key in pin.last_result_rows[0].keys())
        tiles.append(
            TileColumns(
                tile_id=tile_id,
                title=title_override(item)
                or (pin.title if pin is not None else tile_id),
                columns=columns,
            )
        )
    return tuple(
        f"{item.title} does not have {column}"
        for item in incompatible_tiles(column, tiles)
        if item.columns
    )


async def _undo(workspace_id: uuid.UUID, dashboard: StoredDashboard) -> ApplyResult:
    recent, _cursor = await list_operations(workspace_id, dashboard.id, limit=20)
    target = next((item for item in recent if item.undoable), None)
    if target is None:
        return ApplyResult(
            status="failed",
            summary="There is nothing to undo.",
            current_version=dashboard.version,
        )
    try:
        async with metadata_session() as session:
            undone = await undo_operation(session, target.id, workspace_id=workspace_id)
    except (OperationStateConflictError, OperationNotUndoableError):
        return ApplyResult(
            status="failed",
            summary="Undo is no longer available.",
            current_version=dashboard.version,
        )
    from backend.storage.dashboards import get_dashboard

    refreshed = await get_dashboard(workspace_id, dashboard.id)
    return ApplyResult(
        status="applied",
        operation_id=undone.id,
        dashboard=refreshed,
        summary=f"Undid: {undone.summary}",
        undoable=False,
        current_version=refreshed.version if refreshed else dashboard.version,
    )


async def _record(
    workspace_id: uuid.UUID,
    dashboard: StoredDashboard,
    operation: DashboardOperation,
    conversation_id: uuid.UUID | None,
    source: Literal["ai", "manual"],
) -> ApplyResult:
    record = await record_operation(
        workspace_id,
        dashboard.id,
        operation,
        summary=timeline_item(operation),
        source=source,
        conversation_id=conversation_id,
    )
    return ApplyResult(
        status="applied",
        operation_id=record.id,
        dashboard=dashboard,
        summary=record.summary,
        undoable=record.undoable,
        current_version=dashboard.version,
    )


def _conflict(updated: object, dashboard: StoredDashboard) -> ApplyResult | None:
    if updated == "version_conflict":
        return ApplyResult(
            status="conflict",
            current_version=dashboard.version,
            summary="The report changed since you last saw it. Reload and retry.",
        )
    return None


def _revision_conflict(
    dashboard: StoredDashboard, expected_version: int | None
) -> ApplyResult | None:
    if expected_version is None:
        return None
    revision = check_revision(
        expected_version=expected_version, current_version=dashboard.version
    )
    if revision.status == "conflict":
        return ApplyResult(
            status="conflict",
            current_version=dashboard.version,
            summary="The report changed since you last saw it. Reload and retry.",
        )
    return None


async def _candidates(
    workspace_id: uuid.UUID, dashboard: StoredDashboard
) -> tuple[ArtifactCandidate, ...]:
    pins = await load_pin_tile_info(workspace_id, dashboard)
    out: list[ArtifactCandidate] = []
    for item in dashboard.layout:
        tile_id = str(item.get("i") or "")
        if not tile_id or item.get("item_type") == "decoration":
            continue
        pin = pins.get(tile_id)
        out.append(
            ArtifactCandidate(
                tile_id=tile_id,
                title=pin.title if pin is not None else tile_id,
                labels=(pin.title,) if pin is not None else (),
                widget_type=(pin.widget_type or "") if pin is not None else "",
            )
        )
    return tuple(out)


def _merge_saved_defaults(
    current: DashboardControls, arguments: dict[str, Any]
) -> DashboardControls:
    updates: dict[str, Any] = {}
    raw_filters = arguments.get("filters")
    if isinstance(raw_filters, list):
        filters: list[ControlFilterDeclaration] = []
        for item in raw_filters:
            if not isinstance(item, dict):
                continue
            column = str(item.get("column") or "").strip()
            if not column:
                continue
            raw_kind = item.get("kind")
            kind: Literal["multi_select", "required_single"] = (
                "required_single" if raw_kind == "required_single" else "multi_select"
            )
            depends = item.get("depends_on")
            filters.append(
                ControlFilterDeclaration(
                    column=column,
                    kind=kind,
                    depends_on=(
                        depends.strip()
                        if isinstance(depends, str) and depends.strip()
                        else None
                    ),
                )
            )
        if filters:
            updates["filters"] = filters
    if not updates:
        return current
    return current.model_copy(update=updates)


async def _save_layout(
    workspace_id: uuid.UUID,
    dashboard: StoredDashboard,
    arguments: dict[str, Any],
    conversation_id: uuid.UUID | None,
    source: Literal["ai", "manual"],
) -> ApplyResult:
    raw = arguments.get("layout")
    if not isinstance(raw, list) or not raw:
        return ApplyResult(status="failed", summary="A layout is required.")
    incoming = {str(item.get("i")): item for item in raw if isinstance(item, dict)}
    layout = [dict(item) for item in dashboard.layout]
    changed: list[tuple[str, dict[str, int], dict[str, int]]] = []
    for item in layout:
        tile_id = str(item.get("i") or "")
        next_item = incoming.get(tile_id)
        if next_item is None:
            continue
        previous_geo = {
            "x": _as_int(item.get("x", 0)),
            "y": _as_int(item.get("y", 0)),
            "w": _as_int(item.get("w", 0)),
            "h": _as_int(item.get("h", 0)),
        }
        new_geo = {
            "x": int(next_item.get("x", previous_geo["x"])),
            "y": int(next_item.get("y", previous_geo["y"])),
            "w": int(next_item.get("w", previous_geo["w"])),
            "h": int(next_item.get("h", previous_geo["h"])),
        }
        item["x"] = new_geo["x"]
        item["y"] = new_geo["y"]
        item["w"] = new_geo["w"]
        item["h"] = new_geo["h"]
        if next_item.get("user_placed") is True or previous_geo != new_geo:
            item["user_placed"] = True
        if previous_geo != new_geo:
            changed.append((tile_id, previous_geo, new_geo))
    if not changed:
        return ApplyResult(
            status="applied",
            dashboard=dashboard,
            summary="Layout is unchanged.",
            current_version=dashboard.version,
        )
    updated = await update_dashboard(
        workspace_id, dashboard.id, layout=layout, expected_version=dashboard.version
    )
    conflict = _conflict(updated, dashboard)
    if conflict is not None:
        return conflict
    assert isinstance(updated, StoredDashboard)
    recorded: ApplyResult | None = None
    for tile_id, previous_geo, new_geo in changed:
        recorded = await _record(
            workspace_id,
            updated,
            MoveResizeTileOp(
                tile_id=tile_id,
                previous_geometry=previous_geo,
                new_geometry=new_geo,
            ),
            conversation_id,
            source,
        )
    assert recorded is not None
    return recorded
