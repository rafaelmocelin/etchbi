"""Wiring helpers for the dashboard AI editing workspace (PRD).

Bridges the stored dashboard shapes (``StoredDashboard``, pins, the declared
controls blob) to the pure wave-1 deep modules:

* :mod:`backend.storage.dashboard_operations` — derives the typed operations
  a *manual* edit implies (layout diff → move/resize/remove ops; controls
  blob diff → one control op), so manual endpoints record compact activity
  events (PRD story 17) without hand-rolled prose.

Everything here is thin glue: one batched pins query plus pure diffing. The
deep behavior lives in the wave-1 modules.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa
import structlog

from backend.models.schema import pins_table
from backend.reports.titles import title_override, title_overrides
from backend.shared.db import metadata_session
from backend.storage.dashboard_operations import (
    AddControlOp,
    DashboardOperation,
    EditControlOp,
    MoveResizeTileOp,
    OperationRecord,
    OperationSource,
    RemoveControlOp,
    RemoveHeadingOp,
    RemoveTileOp,
    RetitleTileOp,
    record_operation,
)
from backend.storage.dashboards import StoredDashboard

__all__ = [
    "PinTileInfo",
    "controls_diff_operation",
    "layout_diff_operations",
    "layout_pin_ids",
    "load_pin_tile_info",
    "record_operation_best_effort",
]

logger = structlog.get_logger(__name__)


async def record_operation_best_effort(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    operation: DashboardOperation,
    *,
    summary: str,
    source: OperationSource = "manual",
    conversation_id: uuid.UUID | None = None,
    turn_id: uuid.UUID | None = None,
) -> OperationRecord | None:
    """Record a timeline operation without failing the caller.

    Used at REST call sites where the primary effect (pin create, layout
    save, controls save, tile attach) has already committed: a recording
    failure must not turn a succeeded request into a 500 — clients retry
    500s, and the retried primary effect is not idempotent (e.g. quick-tile
    confirm would create a duplicate tile). Timeline completeness is
    deliberately subordinate to endpoint correctness; failures are logged
    for observability instead. Streaming (SSE) call sites keep the strict
    `record_operation` because their per-op failure handling records a
    visible FailedOp instead.
    """
    try:
        return await record_operation(
            workspace_id,
            dashboard_id,
            operation,
            summary=summary,
            source=source,
            conversation_id=conversation_id,
            turn_id=turn_id,
        )
    except Exception:  # noqa: BLE001 — deliberate: recording is best-effort
        logger.warning(
            "dashboard_operation_recording_failed",
            workspace_id=str(workspace_id),
            dashboard_id=str(dashboard_id),
            op_type=operation.op_type,
            exc_info=True,
        )
        return None


_GEOMETRY_KEYS = ("x", "y", "w", "h")


@dataclass(frozen=True, slots=True)
class PinTileInfo:
    """Slim per-pin projection used for tile summaries and op recording."""

    title: str
    widget_type: str | None
    sql: str | None
    original_question: str | None


def layout_pin_ids(
    dashboard: StoredDashboard, *, include_decorations: bool = False
) -> list[uuid.UUID]:
    """Pin ids in a Report. Check all UUIDs on writes, even on decorations."""
    pin_ids: list[uuid.UUID] = []
    for item in dashboard.layout:
        if not include_decorations and item.get("item_type") == "decoration":
            continue
        raw = item.get("i")
        if raw is None:
            continue
        try:
            pin_ids.append(uuid.UUID(str(raw)))
        except ValueError:
            continue
    return pin_ids


async def load_pin_tile_info(
    workspace_id: uuid.UUID,
    dashboard: StoredDashboard,
) -> dict[str, PinTileInfo]:
    """One batched pins query for every pin referenced by the layout."""
    pin_ids = layout_pin_ids(dashboard)
    if not pin_ids:
        return {}

    async with metadata_session() as session:
        rows = await session.execute(
            sa.select(
                pins_table.c.id,
                pins_table.c.title,
                pins_table.c.widget_spec,
                pins_table.c.sql,
                pins_table.c.original_question,
            ).where(
                pins_table.c.workspace_id == workspace_id,
                pins_table.c.id.in_(pin_ids),
                pins_table.c.soft_deleted_at.is_(None),
            )
        )
        titles = title_overrides(dashboard.layout)
        result: dict[str, PinTileInfo] = {}
        for row in rows:
            widget_type: str | None = None
            if isinstance(row.widget_spec, dict):
                raw_widget = row.widget_spec.get("widget")
                if isinstance(raw_widget, str) and raw_widget.strip():
                    widget_type = raw_widget.strip()
            result[str(row.id)] = PinTileInfo(
                title=titles.get(str(row.id), str(row.title)),
                widget_type=widget_type,
                sql=str(row.sql) if row.sql is not None else None,
                original_question=(
                    str(row.original_question)
                    if row.original_question is not None
                    else None
                ),
            )
    return result


# ---------------------------------------------------------------------------
# Manual-edit diffing → typed operations (PRD story 17)
# ---------------------------------------------------------------------------


def _decoration_text(item: dict[str, object]) -> str:
    raw_spec = item.get("widget_spec")
    if isinstance(raw_spec, dict):
        raw_text = raw_spec.get("text")
        if isinstance(raw_text, str) and raw_text.strip():
            return raw_text.strip()
    return "Section heading"


def _geometry_of(item: dict[str, object]) -> dict[str, int]:
    geometry: dict[str, int] = {}
    for key in _GEOMETRY_KEYS:
        value = item.get(key)
        if isinstance(value, bool):
            continue
        if isinstance(value, int):
            geometry[key] = value
        elif isinstance(value, float):
            geometry[key] = int(value)
    return geometry


def layout_diff_operations(
    previous_layout: list[dict[str, object]],
    new_layout: list[dict[str, object]],
    tile_titles: dict[str, str],
) -> list[DashboardOperation]:
    """Typed removals, renames and geometry changes from a manual layout PUT."""
    previous_by_id: dict[str, tuple[int, dict[str, object]]] = {}
    for index, item in enumerate(previous_layout):
        raw = item.get("i")
        if isinstance(raw, str):
            previous_by_id[raw] = (index, item)
    new_by_id: dict[str, dict[str, object]] = {}
    for item in new_layout:
        raw = item.get("i")
        if isinstance(raw, str):
            new_by_id[raw] = item

    operations: list[DashboardOperation] = []
    for item_id, (index, item) in previous_by_id.items():
        new_item = new_by_id.get(item_id)
        if new_item is None:
            if item.get("item_type") == "decoration":
                operations.append(
                    RemoveHeadingOp(
                        heading_id=item_id,
                        text=_decoration_text(item),
                        layout_index=index,
                        layout_item=dict(item),
                    )
                )
            else:
                operations.append(
                    RemoveTileOp(
                        tile_id=item_id,
                        tile_title=tile_titles.get(item_id),
                        layout_index=index,
                        layout_item=dict(item),
                    )
                )
            continue
        title = title_override(new_item)
        if title and title != title_override(item) and item_id in tile_titles:
            operations.append(
                RetitleTileOp.for_report(item, tile_titles[item_id], title)
            )
        previous_geometry = _geometry_of(item)
        new_geometry = _geometry_of(new_item)
        if previous_geometry != new_geometry:
            operations.append(
                MoveResizeTileOp(
                    tile_id=item_id,
                    tile_title=tile_titles.get(item_id),
                    previous_geometry=previous_geometry,
                    new_geometry=new_geometry,
                )
            )
    return operations


def _filters_by_column(blob: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    if blob is None:
        return {}
    raw_filters = blob.get("filters")
    if not isinstance(raw_filters, list):
        return {}
    result: dict[str, dict[str, Any]] = {}
    for raw in raw_filters:
        if isinstance(raw, dict) and isinstance(raw.get("column"), str):
            result[raw["column"]] = raw
    return result


def controls_diff_operation(
    previous: dict[str, object] | None,
    new: dict[str, object],
) -> DashboardOperation | None:
    """One typed op for a manual controls PUT, or None when nothing changed.

    The declared-controls blob is persisted atomically, so a single PUT
    records a single operation snapshotting the whole blob before/after —
    undo restores the entire bar in one step, which is also what keeps the
    scoped-state conflict check sound. The op type reflects the change when
    it is exactly one addition or one removal; anything else is an edit.
    """
    previous_any: dict[str, Any] | None = (
        dict(previous) if previous is not None else None
    )
    new_any: dict[str, Any] = dict(new)
    if previous_any == new_any:
        return None

    previous_filters = _filters_by_column(previous_any)
    new_filters = _filters_by_column(new_any)

    added_filters = sorted(set(new_filters) - set(previous_filters))
    removed_filters = sorted(set(previous_filters) - set(new_filters))
    changed_filters = sorted(
        column
        for column in set(new_filters) & set(previous_filters)
        if new_filters[column] != previous_filters[column]
    )

    changes = len(added_filters) + len(removed_filters) + len(changed_filters)

    if changes == 1 and added_filters:
        return AddControlOp(
            control_type="filter",
            column=added_filters[0],
            previous_controls=previous_any,
            new_controls=new_any,
        )
    if changes == 1 and removed_filters:
        return RemoveControlOp(
            control_type="filter",
            column=removed_filters[0],
            previous_controls=previous_any,
            new_controls=new_any,
        )
    if changes == 1 and changed_filters:
        return EditControlOp(
            control_type="filter",
            column=changed_filters[0],
            previous_controls=previous_any,
            new_controls=new_any,
        )
    return EditControlOp(
        control_type="filter",
        column=changed_filters[0] if changed_filters else None,
        previous_controls=previous_any,
        new_controls=new_any,
    )
