"""Build a private, versioned Report from a bounded set of data-only choices."""

from __future__ import annotations

import asyncio
import uuid
from datetime import date, datetime, timedelta

import asyncpg  # type: ignore[import-untyped]
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from backend.imports import FILE_REPORT_VERSION
from backend.models.schema import Dashboard, Dataset, dashboards_table, pins_table
from backend.query.identifiers import quote_identifier, quoted_relation
from backend.query.period_slots import (
    FixedPeriod,
    PeriodWindow,
    fill_slots,
    resolve_window,
)
from backend.query.safety import validate_select_only
from backend.reports.persist import LayoutHint, persist_pin_in_session
from backend.reports.result_cache import (
    MAX_CACHED_ROWS,
    PinRefreshResultTooLargeError,
    bounded_rows,
    detail_limit,
)
from backend.storage.pins import PinDraft
from backend.widgets.emitted import project_emitted_widget
from backend.widgets.registry import CATALOG_VERSION

from .files import FileProblem, ImportTable
from .loader import Snapshot
from .portable import Aggregate, View, check_view
from .tables import driver

_OPERATIONS = {"sum": "SUM", "avg": "AVG", "min": "MIN", "max": "MAX"}


def quick_views(
    table: ImportTable,
    aggregate: Aggregate,
    x: str | None,
    y: str | None,
    denominator: str | None = None,
) -> list[View]:
    # Leave room for all selected headings in the 240-character title.
    max_heading = 74 if aggregate == "ratio" else 108
    labels = {
        c.name: c.source_name
        if c.source_name and len(c.source_name) <= max_heading
        else c.name.replace("_", " ")
        for c in table.columns
    }
    label = {
        "sum": "Total",
        "avg": "Average",
        "min": "Minimum",
        "max": "Maximum",
        "count": "Row count",
        "ratio": "Rate",
    }[aggregate]
    if aggregate == "ratio" and y and denominator:
        if y == denominator:
            raise FileProblem(
                "Choose different columns for the numerator and denominator."
            )
        label = f"{labels.get(y, y)} / {labels.get(denominator, denominator)}"
    elif aggregate != "count" and y:
        label += " " + labels.get(y, y)
    number = View(
        title=label,
        type="number",
        aggregate=aggregate,
        y=y,
        denominator=denominator,
        format="percent" if aggregate == "ratio" else "number",
    )
    check_view(number, table.columns)
    views = [number]
    if x:
        if x in (y, denominator):
            raise FileProblem("Choose a different column to group the measure.")
        kind = next((c.data_type for c in table.columns if c.name == x), None)
        grouped = View(
            title=f"{label} by {labels.get(x, x)}",
            type="line" if kind in ("date", "timestamp") else "bar",
            x=x,
            y=y,
            aggregate=aggregate,
            denominator=denominator,
            format=number.format,
        )
        check_view(grouped, table.columns)
        views.append(grouped)
    return [*views, View(type="table", title="Detail")]


def _window(table: ImportTable) -> tuple[str, FixedPeriod | None]:
    dates = [
        i for i, c in enumerate(table.columns) if c.data_type in {"timestamp", "date"}
    ]
    if len(dates) != 1:
        return "", None
    index = dates[0]
    days: list[date] = []
    for row in table.rows:
        value = row[index]
        if not isinstance(value, date):
            return "", None  # The original Report must also include undated rows.
        days.append(value.date() if isinstance(value, datetime) else value)
    try:
        period = FixedPeriod(start=min(days), end=max(days) + timedelta(days=1))
        resolve_window(period, period.end)
    except (OverflowError, ValueError):
        return "", None
    column = quote_identifier(table.columns[index].name)
    return (
        f" WHERE {column} >= {{{{period_start}}}} AND {column} < {{{{period_end}}}}",
        period,
    )


def _recipe(
    view: View, table: ImportTable, source: str
) -> tuple[str, dict[str, object]]:
    check_view(view, table.columns)
    chart: dict[str, object] = {"source_values": True, "title": view.title}
    if view.type == "table":
        chart["widget"] = "tabular"
        chart["columns"] = [
            {
                "key": col.name,
                "label": col.source_name or col.name.replace("_", " ").capitalize(),
                "type": "number"
                if col.data_type in {"bigint", "numeric"}
                else "string",
            }
            for col in table.columns
        ]
        limit = detail_limit(len(table.columns))
        chart["note"] = (
            f"Up to {limit} matching rows in file order, within a 1 MB preview."
        )
        return f"SELECT * FROM {source} ORDER BY ctid LIMIT {limit}", chart

    measure, alias = "COUNT(*)", "value"
    if view.aggregate == "ratio":
        assert view.y and view.denominator
        # Imported measures are bigint or numeric. Both sums are numeric,
        # so integer inputs keep the fractional part after filtering.
        measure = (
            f"SUM({quote_identifier(view.y)}) / "
            f"NULLIF(SUM({quote_identifier(view.denominator)}), 0)"
        )
        alias = "ratio" if view.x != "ratio" else "value"
    elif view.aggregate != "count" and view.y:
        measure = f"{_OPERATIONS[view.aggregate]}({quote_identifier(view.y)})"
        alias = view.y if view.x != view.y else "value"
    if alias == view.x:
        alias = "result"
    chart["value_key"] = alias
    projected = f"{measure} AS {quote_identifier(alias)}"
    if view.type == "number":
        chart.update(widget="single_number", label=view.title, format=view.format)
        return f"SELECT {projected} FROM {source}", chart
    assert view.x is not None
    if view.type == "line":
        chart.update(widget="time_trend", x_key=view.x, y_format=view.format)
    else:
        chart.update(
            widget="ranked_breakdown", label_key=view.x, value_format=view.format
        )
    projection = f"{quote_identifier(view.x)}, {projected}"
    order = "1" if view.type == "line" else "2 DESC NULLS LAST, 1"
    return (
        f"SELECT {projection} FROM {source} GROUP BY 1 ORDER BY {order}",
        chart,
    )


def _check_detail_rows(table: ImportTable) -> None:
    """Any single row could be first in a filtered preview, even beyond row 200."""
    names = [col.name for col in table.columns]
    try:
        for row in table.rows:
            bounded_rows([dict(zip(names, row, strict=True))])
    except PinRefreshResultTooLargeError:
        raise FileProblem(
            "A detail row exceeds 1 MB. Use fewer columns or omit the detail view."
        ) from None


async def _preview(
    db: asyncpg.Connection, view: View, sql: str, window: PeriodWindow | None
) -> list[dict[str, object]]:
    """Only run server-generated SQL. Never put a truncating limit on saved charts."""
    query = fill_slots(sql, window) if window else sql
    if view.type in {"line", "bar"}:
        query += f" LIMIT {MAX_CACHED_ROWS + 1}"
    validate_select_only(query)
    rows = [dict(r) for r in await db.fetch(query, timeout=10)]
    if len(rows) > MAX_CACHED_ROWS:
        raise FileProblem("Group the chart by a column with 1,000 or fewer values.")
    try:
        return bounded_rows(rows, detail_preview=view.type == "table")
    except PinRefreshResultTooLargeError:
        raise FileProblem(
            "Preview exceeds 1 MB. Choose fewer columns or shorter values."
        ) from None


async def check_replacement_views(
    session: AsyncSession,
    dataset: Dataset,
    table: ImportTable,
    source: dict[str, object],
    active_ids: list[uuid.UUID],
) -> None:
    """Check active generated views against the new rows before committing.

    Only reconstruct charts still following the whole file. The saved SQL is
    compared as text, never run using the installation's database role.
    """
    if not active_ids:
        return
    p = pins_table.c
    pins = (
        await session.execute(
            sa.select(p.sql, p.widget_spec["widget"].astext, p.period_default).where(
                p.workspace_id == dataset.workspace_id,
                p.dataset_id == dataset.id,
                p.id.in_(active_ids),
                p.skill_version == FILE_REPORT_VERSION,
            )
        )
    ).all()
    if any(family == "tabular" for _, family, _ in pins):
        await asyncio.to_thread(_check_detail_rows, table)

    charts = source.get("charts")
    if not pins or not isinstance(charts, list):
        return
    where, period = _window(table) if source.get("whole_file_report") else ("", None)
    expected = period.model_dump(mode="json") if period else None
    current = {sql for sql, _, saved_period in pins if saved_period == expected}
    db = await driver(session)
    relation = quoted_relation(dataset.schema_name, dataset.table_name) + where
    window = resolve_window(period, period.end) if period else None
    for choice in charts:
        view = View.model_validate({"title": "File chart", **choice})
        sql, _ = _recipe(view, table, relation)
        if sql in current:
            await _preview(db, view, sql, window)
            current.remove(sql)


async def create_report(
    session: AsyncSession,
    dataset: Dataset,
    actor: uuid.UUID,
    snapshot: Snapshot,
    views: list[View],
    name: str,
    now: datetime,
) -> Dashboard:
    """Only server-constructed SELECTs can execute in this provisioning transaction."""
    if any(view.type == "table" for view in views):
        await asyncio.to_thread(_check_detail_rows, snapshot.table)
    report = snapshot.report
    where, period = _window(snapshot.table)
    period_json = period.model_dump(mode="json") if period else None
    window = resolve_window(period, period.end) if period else None
    controls: dict[str, object] = {"version": 1}
    if period_json:
        controls["period"] = period_json
    # The Period already constrains the one complete date column in every
    # generated query. A population filter on it would always be skipped.
    period_columns = {
        c.name
        for c in snapshot.table.columns
        if period and c.data_type in {"date", "timestamp"}
    }
    filters = list(
        dict.fromkeys(
            v.x for v in views if v.type == "bar" and v.x and v.x not in period_columns
        )
    )
    if filters:
        controls["filters"] = [{"column": x, "kind": "multi_select"} for x in filters]
    dashboard = Dashboard(
        id=uuid.uuid4(),
        workspace_id=dataset.workspace_id,
        dataset_id=dataset.id,
        visibility="private",
        title=report.title if report else name,
        created_by=actor,
        controls=controls,
    )
    session.add(dashboard)
    await session.flush()
    db = await driver(session)
    source = quoted_relation(dataset.schema_name, dataset.table_name) + where
    numbers = sum(view.type == "number" for view in views)
    for index, view in enumerate(views):
        sql, chart = _recipe(view, snapshot.table, source)
        rows = await _preview(db, view, sql, window)
        widget = project_emitted_widget(chart, rows)
        if widget is None:
            raise FileProblem("This view has no rows. Check the selected data.")
        lines = [report.summary if report and index == 0 else None, view.reading]
        reading = "\n\n".join(text for text in lines if text)
        if report and (reading or (index == 0 and report.source)):
            attribution = f"Snapshot of {report.as_of}"
            if index == 0 and report.source:
                attribution += f" · {report.source}"
            reading = "\n\n".join(part for part in (attribution, reading) if part)
        hint = None
        if view.type == "number":
            hint = LayoutHint(w=12 // min(numbers, 3), h=6)
        if view.type in {"bar", "line"}:
            hint = LayoutHint(w=12, h=10)
        pin = await persist_pin_in_session(
            session,
            dataset.workspace_id,
            dashboard.id,
            PinDraft(
                dataset_id=dataset.id,
                conversation_id=None,
                turn_id=None,
                title=view.title,
                original_question=dashboard.title,
                sql=sql,
                widget_spec=widget,
                prose=reading or None,
                created_by=actor,
                widget_catalog_version=CATALOG_VERSION,
                skill_version=FILE_REPORT_VERSION,
                origin="generated",
                semantic_layer_version=dataset.schema_version,
                period_default=period_json,
                reading_label={
                    "written_at": now.isoformat(),
                    "filters": [],
                    **({"file_snapshot": True} if reading else {}),
                    **(window.as_dict() if window else {}),
                },
            ),
            result_rows=rows,
            layout_hint=hint,
        )
        pin.last_refreshed_at = now
    return dashboard


async def advance_report_period(
    session: AsyncSession,
    dataset: Dataset,
    marker: dict[str, object],
    table: ImportTable,
) -> dict[str, object] | None:
    """Carry the whole-file default forward until the author picks a period.

    Only the original generated draft follows its file. Publications keep their
    frozen period and readings retain the dates they were written against.
    """
    previous = marker["period"]
    p, d = pins_table.c, dashboards_table.c
    # Replacement already holds all Dataset Pins in publication order.
    report = await session.scalar(
        sa.select(Dashboard)
        .where(
            d.workspace_id == dataset.workspace_id,
            d.dataset_id == dataset.id,
            d.id == uuid.UUID(str(marker["id"])),
        )
        .with_for_update()
    )
    if report is None or not report.controls:
        return None
    selected = report.controls.get("period")
    if not isinstance(selected, dict):
        return None

    follows_file = selected == previous
    if follows_file:
        _, whole = _window(table)
        if whole is None:
            raise FileProblem(
                "This Report needs a date in every row. "
                "Check the dates or import a new Dataset."
            )
        selected = whole.model_dump(mode="json")
        if selected != previous:
            report.controls = {**report.controls, "period": selected}
            report.version += 1
    if selected != previous:
        await session.execute(
            sa.update(pins_table)
            .where(
                p.workspace_id == dataset.workspace_id,
                p.dataset_id == dataset.id,
                p.skill_version == FILE_REPORT_VERSION,
                p.period_default == previous,
            )
            .values(period_default=selected)
        )
    return {"id": str(report.id), "period": selected} if follows_file else None
