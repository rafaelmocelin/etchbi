"""Save a new private Report and its generated, versioned Pins in one transaction."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Annotated
from uuid import UUID, uuid5

import sqlalchemy as sa
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.plan_layout import (
    apply_row_heights,
    compute_plan_layout,
    height_from_widget_spec,
    resolve_plan_layout,
)
from backend.mcp_server.analysis_query import (
    AnalysisError,
    Fields,
    Query,
    Recipe,
    Selection,
    Source,
    measure_keys,
)
from backend.models.schema import (
    dashboard_members_table,
    dashboard_share_links_table,
    dashboards_table,
)
from backend.reports.build import layout_order
from backend.reports.persist import LayoutHint, persist_pin_in_session
from backend.shared.config import get_settings
from backend.storage.mcp_access import McpAccessDenied, McpPrincipal
from backend.storage.pins import PinDraft
from backend.widgets.declared_format import widget_format
from backend.widgets.emitted import project_emitted_widget
from backend.widgets.from_result import SHAPE_RANKED_MAX_ROWS
from backend.widgets.registry import CATALOG_VERSION

_Title = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=240, pattern=r"^[^\x00-\x1f]+$"
    ),
]
type Result = list[dict[str, object]]


class LayoutTile(BaseModel, extra="forbid"):
    index: int = Field(ge=0, strict=True)
    span: int = Field(ge=2, le=12, strict=True)


class LayoutRow(BaseModel, extra="forbid"):
    tiles: list[LayoutTile] = Field(min_length=1, max_length=4)


class View(Query):
    compare_previous: bool = False
    title: _Title


class CreateReport(Selection):
    title: _Title
    views: list[View] = Field(min_length=1, max_length=8)
    layout: list[LayoutRow] | None = Field(default=None, max_length=8)

    def report_id(self, principal: McpPrincipal) -> UUID:
        # Preserve pre-v0.2.0 serialization when new optional fields retain
        # their defaults so retries across upgrades map to the same UUID.
        payload = self.model_dump(mode="json")
        if payload.get("layout") is None:
            payload.pop("layout", None)
        for view in payload["views"]:
            if view.get("limit") is None:
                view.pop("limit", None)
            if view.get("compare_previous") is False:
                view.pop("compare_previous", None)
        serialized = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
        return uuid5(
            principal.workspace_id,
            f"mcp-report:{principal.user_id}:{serialized}",
        )


def _receipt(
    report_id: UUID, dataset_id: UUID, title: str, *, created: bool
) -> dict[str, object]:
    base = get_settings().etchbi_public_app_url
    return {
        "id": str(report_id),
        "kind": "report",
        "dataset_id": str(dataset_id),
        "title": title,
        "created": created,
        "visibility": "private",
        "status": "draft",
        "link": f"{base}/datasets/{dataset_id}/reports/{report_id}?view=draft",
    }


async def existing_draft(
    session: AsyncSession, principal: McpPrincipal, args: CreateReport
) -> dict[str, object] | None:
    d = dashboards_table.c
    m = dashboard_members_table.c
    link = dashboard_share_links_table.c
    # Direct grants and live share links do not change the visibility flag.
    shared = sa.or_(
        sa.exists().where(
            m.workspace_id == d.workspace_id,
            m.dashboard_id == d.id,
            m.user_id != d.created_by,
        ),
        sa.exists().where(
            link.workspace_id == d.workspace_id,
            link.dashboard_id == d.id,
            link.revoked_at.is_(None),
            sa.or_(link.expires_at.is_(None), link.expires_at > sa.func.now()),
        ),
    )
    row = (
        await session.execute(
            sa.select(
                d.id,
                d.title,
                d.visibility,
                d.soft_deleted_at,
                d.archived_at,
                d.published_version_id,
                shared.label("shared"),
            ).where(
                d.workspace_id == principal.workspace_id,
                d.dataset_id == args.dataset_id,
                d.created_by == principal.user_id,
                d.id == args.report_id(principal),
            )
        )
    ).one_or_none()
    if row is None:
        return None
    if (
        row.soft_deleted_at
        or row.archived_at
        or row.published_version_id
        or row.shared
        or row.visibility != "private"
    ):
        raise AnalysisError(
            "That draft is no longer available. Use a new title for a separate Report."
        )
    return _receipt(row.id, args.dataset_id, row.title, created=False)


def _widget(view: View, fields: Fields, rows: Result) -> dict[str, object]:
    """Use explicit result bindings so missing rates stay missing on refresh."""
    formats = measure_keys(view, fields)
    spec: dict[str, object] = {"source_values": True, "title": view.title}
    if len(formats) == 1 and len(view.group_by) <= 1:
        key, fmt = next(iter(formats.items()))
        if not view.group_by:
            spec.update(
                widget="single_number",
                label=view.title,
                format=widget_format(fmt, "single_number"),
            )
            if view.compare_previous:
                prev = rows[0].get("previous") if rows else None
                if fmt == "percent":
                    delta_template = "+0.0 pts"
                elif prev == 0:
                    delta_template = "+$0" if fmt == "currency" else "+0"
                else:
                    delta_template = "+0.0%"
                spec["comparison"] = {
                    "baseline_key": "previous",
                    "direction": "up",
                    "label": "Previous period",
                    "delta": delta_template,
                }
        elif fields.kinds[view.group_by[0]] == "date":
            spec.update(
                widget="time_trend",
                x_key=view.group_by[0],
                y_format=widget_format(fmt, "time_trend"),
            )
        elif len(rows) <= SHAPE_RANKED_MAX_ROWS:
            spec.update(
                widget="ranked_breakdown",
                label_key=view.group_by[0],
                value_format=widget_format(fmt, "ranked_breakdown"),
            )
        if "widget" in spec:
            chart = project_emitted_widget({**spec, "value_key": key}, rows)
            if chart is not None:
                if (
                    spec.get("widget") == "single_number"
                    and view.compare_previous
                    and "comparison" not in chart
                ):
                    # Retain the comparison binding when the initial baseline is
                    # missing so later refreshes with a non-null baseline compare.
                    chart["comparison"] = {
                        "baseline_key": "previous",
                        "direction": "up",
                        "label": "Previous period",
                        "delta": "",
                    }
                return chart
    # SQL aliases may be shortened (ratio_2), or include a literal "_per_"
    # in a source name. Use the declared operands to label a division.
    ratios = {
        key: f"{measure.numerator} / {measure.denominator}"
        for key, measure in zip(formats, view.measures, strict=True)
        if measure.op == "ratio"
    }

    def heading(key: str) -> str:
        name = ratios.get(key, key).replace("_", " ")
        return name[:1].upper() + name[1:]

    columns = [
        {
            "key": key,
            "label": heading(key),
            "type": "number" if key in formats else "string",
            **(
                {"format": widget_format(formats[key], "tabular")}
                if key in formats
                else {}
            ),
        }
        for key in [*view.group_by, *formats]
    ]
    table = project_emitted_widget(
        {**spec, "widget": "tabular", "columns": columns}, rows
    )
    if table is None:
        raise AnalysisError("No rows to display. Check the date range and filters.")
    return table


def _placements(
    widgets: list[dict[str, object]], layout: list[LayoutRow] | None
) -> list[tuple[int, dict[str, int]]]:
    families = [str(w["widget"]) for w in widgets]
    tiles = [
        SimpleNamespace(widget_type=family, index=i)
        for i, family in enumerate(families)
    ]
    if layout is None:
        order = layout_order(families)
        slots = compute_plan_layout([tiles[i] for i in order], [])
    else:
        order = [tile.index for row in layout for tile in row.tiles]
        if sorted(order) != list(range(len(widgets))):
            raise AnalysisError(
                "Include each zero-based view index exactly once in layout."
            )
        resolved = resolve_plan_layout(tiles, [], [row.model_dump() for row in layout])
        if resolved.source != "planner":
            raise AnalysisError(
                "Allow each widget its minimum width and at most 12 per row."
            )
        slots = [resolved.slots[i] for i in order]
    heights = [height_from_widget_spec(families[i], widgets[i]) for i in order]
    return list(zip(order, apply_row_heights(slots, heights), strict=True))


async def save_draft(
    session: AsyncSession,
    principal: McpPrincipal,
    args: CreateReport,
    source: Source,
    fields: Fields,
    results: list[tuple[Recipe, Result]],
) -> dict[str, object]:
    workspace = principal.workspace_id
    report_id = args.report_id(principal)
    period = results[0][0].period_default
    controls: dict[str, object] = {"version": 1}
    if period:
        controls["period"] = period
    fixed = {item.column for item in args.filters}
    categories = dict.fromkeys(
        name
        for view in args.views
        for name in view.group_by
        if fields.kinds[name] == "category" and name not in fixed
    )
    if categories:
        controls["filters"] = [
            {"column": c, "kind": "multi_select"} for c in categories
        ]
    # A concurrent retry can win after both calls have run their previews.
    # Only the winner may place Pins, and no path updates an existing Report.
    inserted = await session.scalar(
        insert(dashboards_table)
        .values(
            id=report_id,
            workspace_id=workspace,
            dataset_id=args.dataset_id,
            visibility="private",
            created_by=principal.user_id,
            title=args.title,
            controls=controls,
        )
        .on_conflict_do_nothing(index_elements=["id"])
        .returning(dashboards_table.c.id)
    )
    if inserted is None:
        prior = await existing_draft(session, principal, args)
        if prior is None:
            raise McpAccessDenied()
        return prior

    widgets = [
        _widget(view, fields, rows)
        for view, (_, rows) in zip(args.views, results, strict=True)
    ]
    for i, slot in _placements(widgets, args.layout):
        view = args.views[i]
        recipe, rows = results[i]
        widget = widgets[i]
        layout = LayoutHint(x=slot["x"], y=slot["y"], w=slot["w"], h=slot["h"])
        pin = await persist_pin_in_session(
            session,
            workspace,
            report_id,
            PinDraft(
                dataset_id=args.dataset_id,
                conversation_id=None,
                turn_id=None,
                title=view.title,
                original_question=args.title,
                sql=recipe.sql,
                widget_spec=widget,
                prose=None,
                created_by=principal.user_id,
                widget_catalog_version=CATALOG_VERSION,
                skill_version="mcp-report/v1",
                origin="generated",
                semantic_layer_version=source.schema_version,
                period_default=period,
            ),
            result_rows=rows,
            layout_hint=layout,
        )
        pin.last_refreshed_at = datetime.now(UTC)
    return _receipt(report_id, args.dataset_id, args.title, created=True)
