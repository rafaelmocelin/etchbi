"""The report surface block of the model's context (ADR 0024).

When a conversation has a report, the model reads each view in full: its id,
title, widget, SQL as written (with its period slots), Reading, and what the
Reading was written for, plus the report's Period control and filters. That is
what lets it answer questions about a view, change the report with `edit_report`
by view id, or build the whole report again with `submit_report`.
"""

from __future__ import annotations

import uuid

import sqlalchemy as sa

from backend.models.schema import pins_table
from backend.query.period_slots import period_slots_in
from backend.reports.edit import chart_suggestion_from_spec
from backend.reports.titles import title_overrides
from backend.reports.view_run import EditableView
from backend.shared.db import metadata_session
from backend.storage.dashboards import StoredDashboard

__all__ = ["load_editable_views", "report_surface_block"]


async def _load_layout_pins(
    workspace_id: uuid.UUID, dashboard: StoredDashboard
) -> dict[str, dict[str, object]]:
    """The pins on the report's layout by id: title, widget, SQL, Reading, label."""
    pin_ids: list[uuid.UUID] = []
    for item in dashboard.layout:
        if item.get("item_type") == "decoration":
            continue
        try:
            pin_ids.append(uuid.UUID(str(item.get("i"))))
        except ValueError:
            continue
    if not pin_ids:
        return {}
    async with metadata_session() as session:
        rows = await session.execute(
            sa.select(
                pins_table.c.id,
                pins_table.c.title,
                pins_table.c.widget_spec,
                pins_table.c.sql,
                pins_table.c.prose,
                pins_table.c.reading_label,
                pins_table.c.breakdown,
            ).where(
                pins_table.c.workspace_id == workspace_id,
                pins_table.c.id.in_(pin_ids),
                pins_table.c.soft_deleted_at.is_(None),
            )
        )
        pins = {str(row["id"]): dict(row) for row in rows.mappings()}
        for tile_id, title in title_overrides(dashboard.layout).items():
            if tile_id in pins:
                pins[tile_id]["title"] = title
        return pins


async def load_editable_views(
    workspace_id: uuid.UUID, dashboard: StoredDashboard
) -> dict[str, EditableView]:
    """The views `edit_report` may name, by id, in layout order."""
    pins = await _load_layout_pins(workspace_id, dashboard)
    views: dict[str, EditableView] = {}
    for item in dashboard.layout:
        item_id = str(item.get("i"))
        row = pins.get(item_id)
        if row is None or item_id in views:
            continue
        views[item_id] = EditableView(
            view_id=item_id,
            title=str(row["title"]),
            sql=str(row["sql"]),
            reading=str(row["prose"] or ""),
            chart=chart_suggestion_from_spec(row["widget_spec"]),
            breakdown=_breakdown_dict(row["breakdown"]),
        )
    return views


def _breakdown_dict(raw: object) -> dict[str, object] | None:
    return raw if isinstance(raw, dict) else None


def _describe_breakdown(breakdown: dict[str, object]) -> str:
    """`region (default), operator`: the columns a reader can group by."""
    options = breakdown.get("options")
    default = breakdown.get("default")
    if not isinstance(options, list):
        return ""
    columns = [
        str(option.get("column"))
        for option in options
        if isinstance(option, dict) and option.get("column")
    ]
    return ", ".join(
        f"{column} (default)" if column == default else column for column in columns
    )


async def report_surface_block(
    workspace_id: uuid.UUID, dashboard: StoredDashboard
) -> str:
    """One compact block describing the open report, views in layout order."""
    pins = await _load_layout_pins(workspace_id, dashboard)

    controls = dashboard.controls if isinstance(dashboard.controls, dict) else {}
    lines = [f'Report "{dashboard.title}"']
    lines.append(f"Period control: {_describe_period(controls.get('period'))}")
    filters = controls.get("filters")
    if isinstance(filters, list) and filters:
        columns = [
            str(item.get("column"))
            for item in filters
            if isinstance(item, dict) and item.get("column")
        ]
        if columns:
            lines.append("Filter controls: " + ", ".join(columns))
    lines.append("Views, in layout order (each with its id, which edit_report names):")
    for index, item in enumerate(dashboard.layout):
        item_id = str(item.get("i"))
        if item.get("item_type") == "decoration":
            spec = item.get("widget_spec")
            text = spec.get("text") if isinstance(spec, dict) else None
            lines.append(f"[{index}] Section heading: {text or ''}".rstrip())
            continue
        row = pins.get(item_id)
        if row is None:
            lines.append(f"[{index}] (unavailable view, id {item_id})")
            continue
        spec = row["widget_spec"]
        widget = spec.get("widget") if isinstance(spec, dict) else None
        sql = str(row["sql"])
        lines.append(f"[{index}] {row['title']} (id {item_id}, {widget or 'view'})")
        lines.append(f"    SQL: {sql}")
        breakdown = _breakdown_dict(row["breakdown"])
        if breakdown is not None:
            lines.append(f"    Breakdown: {_describe_breakdown(breakdown)}")
        if row["prose"]:
            lines.append(f"    Reading: {row['prose']}")
        label = row["reading_label"]
        if not period_slots_in(sql):
            lines.append("    Not filtered by period.")
        elif isinstance(label, dict):
            lines.append(
                "    Reading written for "
                f"{label.get('period_start')} to {label.get('period_end')} "
                f"(end exclusive), previous {label.get('previous_start')} to "
                f"{label.get('previous_end')}."
            )
    return "\n".join(lines)


def _describe_period(period: object) -> str:
    if not isinstance(period, dict):
        return "none set"
    if period.get("kind") == "preset":
        return f"relative preset {period.get('preset')}"
    if period.get("kind") == "fixed":
        return f"{period.get('start')} to {period.get('end')} (end exclusive)"
    return "none set"
