"""Batched list-page metadata for the Dashboards gallery.

The redesigned Dashboards list groups named "reports" vs untitled drafts and
renders a mini layout preview per card. This module computes the metadata
that view needs — tile count, last-edited timestamp, and a capped set of
tile previews (kind/title/position) — for a whole page of dashboards in a
constant number of queries, mirroring the batching approach in
``backend.api.dashboard_hydration.hydrate_dashboard``.

Public interface: ``summarize_dashboards``. No LLM calls, no per-dashboard
N+1 queries — one batched pins query and one grouped
``dashboard_operations`` query cover every dashboard passed in.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime

import sqlalchemy as sa

from backend.models.schema import Pin, dashboard_operations_table, pins_table
from backend.shared.db import metadata_session
from backend.storage.dashboards import StoredDashboard
from backend.widgets.specs import SectionHeadingWidgetSpec

# Tile previews are a mini layout thumbnail, not the full grid — cap at 8
# slots regardless of how many tiles the dashboard actually has.
MAX_TILE_PREVIEWS = 8

_DEFAULT_X = 0
_DEFAULT_Y = 0
_DEFAULT_W = 4
_DEFAULT_H = 3


@dataclass(frozen=True, slots=True)
class TilePreview:
    kind: str | None
    title: str | None
    x: int
    y: int
    w: int
    h: int


@dataclass(frozen=True, slots=True)
class DashboardListSummary:
    tile_count: int
    last_edited_at: datetime
    tile_previews: list[TilePreview] = field(default_factory=list)


def _extract_int(value: object, default: int) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return int(value)
    return default


def _decoration_preview(item: dict[str, object]) -> TilePreview:
    title: str | None = None
    raw_spec = item.get("widget_spec")
    if isinstance(raw_spec, dict):
        try:
            parsed = SectionHeadingWidgetSpec.model_validate(raw_spec)
            title = parsed.text
        except Exception:  # noqa: BLE001 - malformed spec degrades to null title
            title = None
    return TilePreview(
        kind="section_heading",
        title=title,
        x=_extract_int(item.get("x"), _DEFAULT_X),
        y=_extract_int(item.get("y"), _DEFAULT_Y),
        w=_extract_int(item.get("w"), _DEFAULT_W),
        h=_extract_int(item.get("h"), _DEFAULT_H),
    )


def _pin_preview(item: dict[str, object], pin: Pin | None) -> TilePreview:
    x = _extract_int(item.get("x"), _DEFAULT_X)
    y = _extract_int(item.get("y"), _DEFAULT_Y)
    w = _extract_int(item.get("w"), _DEFAULT_W)
    h = _extract_int(item.get("h"), _DEFAULT_H)

    if pin is None or pin.soft_deleted_at is not None:
        return TilePreview(kind=None, title=None, x=x, y=y, w=w, h=h)

    widget_spec = pin.widget_spec if isinstance(pin.widget_spec, dict) else {}
    raw_kind = widget_spec.get("widget")
    kind = raw_kind if isinstance(raw_kind, str) else None
    return TilePreview(kind=kind, title=pin.title, x=x, y=y, w=w, h=h)


def _pin_id_from_item(item: dict[str, object]) -> uuid.UUID | None:
    raw = item.get("i")
    if raw is None:
        return None
    try:
        return uuid.UUID(str(raw))
    except (ValueError, AttributeError):
        return None


async def summarize_dashboards(
    workspace_id: uuid.UUID,
    dashboards: list[StoredDashboard],
) -> dict[uuid.UUID, DashboardListSummary]:
    """Batch-compute gallery metadata for a page of dashboards.

    Callers may pass dashboards spanning multiple datasets (e.g. a
    cross-dataset gallery), so this only enforces workspace scoping — never
    filters by dataset. Exactly two queries run regardless of how many
    dashboards are passed: one batched pin lookup across every referenced
    pin id, and one grouped max(created_at) over ``dashboard_operations``.
    """
    if not dashboards:
        return {}

    pin_ids: set[uuid.UUID] = set()
    for dashboard in dashboards:
        for item in dashboard.layout:
            if item.get("item_type") == "decoration":
                continue
            pin_id = _pin_id_from_item(item)
            if pin_id is not None:
                pin_ids.add(pin_id)

    dashboard_ids = [dashboard.id for dashboard in dashboards]
    pins_by_id: dict[uuid.UUID, Pin] = {}
    last_op_by_dashboard: dict[uuid.UUID, datetime] = {}

    async with metadata_session() as session:
        if pin_ids:
            pin_rows = await session.execute(
                sa.select(Pin).where(
                    pins_table.c.workspace_id == workspace_id,
                    pins_table.c.id.in_(pin_ids),
                )
            )
            for pin_model in pin_rows.scalars():
                pins_by_id[pin_model.id] = pin_model

        op_rows = await session.execute(
            sa.select(
                dashboard_operations_table.c.dashboard_id,
                sa.func.max(dashboard_operations_table.c.created_at).label(
                    "last_op_at"
                ),
            )
            .where(
                dashboard_operations_table.c.workspace_id == workspace_id,
                dashboard_operations_table.c.dashboard_id.in_(dashboard_ids),
            )
            .group_by(dashboard_operations_table.c.dashboard_id)
        )
        for row in op_rows:
            last_op_by_dashboard[row.dashboard_id] = row.last_op_at

    summaries: dict[uuid.UUID, DashboardListSummary] = {}
    for dashboard in dashboards:
        tile_count = 0
        previews: list[TilePreview] = []

        for item in dashboard.layout:
            if item.get("item_type") == "decoration":
                previews.append(_decoration_preview(item))
                continue

            tile_count += 1
            pin_id = _pin_id_from_item(item)
            pin = pins_by_id.get(pin_id) if pin_id is not None else None
            previews.append(_pin_preview(item, pin))

        previews.sort(key=lambda preview: (preview.y, preview.x))

        summaries[dashboard.id] = DashboardListSummary(
            tile_count=tile_count,
            last_edited_at=last_op_by_dashboard.get(
                dashboard.id, dashboard.created_at
            ),
            tile_previews=previews[:MAX_TILE_PREVIEWS],
        )

    return summaries
