from __future__ import annotations

from collections.abc import Iterable, Mapping
from decimal import Decimal
from typing import cast

from backend.pin_refresh.widget_data_mapper import remap_widget
from backend.shared.errors import PinDataShapeMismatchError, WidgetSpecError
from backend.widgets.commensurability import column_magnitudes, dwarfed_series
from backend.widgets.registry import WidgetRegistry
from backend.widgets.specs import (
    BaseWidgetSpec,
    PivotTableWidgetSpec,
    RankedBreakdownWidgetSpec,
    TabularWidgetSpec,
)

type Row = dict[str, object]

_REGISTRY = WidgetRegistry()
_WIDGET_ORDER = (
    "prose",
    "single_number",
    "time_trend",
    "ranked_breakdown",
    "tabular",
    "pivot_table",
)


def swap_options(
    source_widget: str,
    pin_result_columns: list[str],
) -> list[dict[str, object | None]]:
    source_version = 1
    compatible_targets = set(_REGISTRY.compatible_specs(source_widget, source_version))

    options: list[dict[str, object | None]] = []
    for widget in _WIDGET_ORDER:
        if widget == source_widget:
            options.append(
                {"widget": widget, "compatible": False, "reason": "Current widget"}
            )
            continue

        target_key = (widget, 1)
        if target_key not in compatible_targets:
            options.append(
                {
                    "widget": widget,
                    "compatible": False,
                    "reason": "Not compatible with this widget",
                }
            )
            continue

        if widget == "time_trend" and not _has_date_like_column(pin_result_columns):
            options.append(
                {
                    "widget": widget,
                    "compatible": False,
                    "reason": "No date column in this pin",
                }
            )
            continue

        options.append({"widget": widget, "compatible": True, "reason": None})

    return options


def synthesize_swap_spec(
    target_widget: str,
    source_spec: Mapping[str, object],
    rows: list[Row],
) -> dict[str, object]:
    parsed_source = _REGISTRY.parse(dict(source_spec))
    source_key = (parsed_source.widget, parsed_source.version)
    target_key = (target_widget, 1)
    if target_key not in set(_REGISTRY.compatible_specs(*source_key)):
        msg = (
            f"{parsed_source.widget}@{parsed_source.version} "
            f"is not compatible with {target_widget}@1"
        )
        raise WidgetSpecError(msg)

    skeleton, remap_rows = _build_skeleton(target_widget, parsed_source, rows)
    try:
        remapped = remap_widget(skeleton, remap_rows)
    except PinDataShapeMismatchError as exc:
        raise WidgetSpecError(str(exc)) from exc
    return cast(
        dict[str, object],
        _REGISTRY.parse(remapped).model_dump(exclude_unset=True),
    )


def _build_skeleton(
    target_widget: str,
    source_spec: BaseWidgetSpec,
    rows: list[Row],
) -> tuple[dict[str, object], list[Row]]:
    if target_widget == "tabular":
        if isinstance(source_spec, PivotTableWidgetSpec):
            return _build_tabular_skeleton_from_pivot(source_spec)
        return _build_tabular_skeleton(source_spec, rows), rows
    if target_widget == "ranked_breakdown":
        return _build_ranked_breakdown_skeleton(source_spec, rows)
    if target_widget == "time_trend":
        return _build_time_trend_skeleton(source_spec, rows)
    if target_widget == "pivot_table":
        return _build_pivot_table_skeleton(source_spec, rows)

    msg = f"Unsupported swap target: {target_widget}@1"
    raise WidgetSpecError(msg)


def _build_tabular_skeleton(
    source_spec: BaseWidgetSpec,
    rows: list[Row],
) -> dict[str, object]:
    first_row = _require_rows(rows)[0]
    columns = [
        {
            "key": key,
            "label": _column_label(key),
            "type": _infer_column_type(values),
        }
        for key, values in _iter_column_values(rows)
    ]
    return {
        "widget": "tabular",
        "version": 1,
        "eyebrow": _eyebrow_for(source_spec),
        "title": _title_for(source_spec),
        "columns": columns,
        "rows": [dict(first_row)],
    }


def _build_tabular_skeleton_from_pivot(
    source_spec: PivotTableWidgetSpec,
) -> tuple[dict[str, object], list[Row]]:
    """Flatten a pivot table into a plain table.

    Only detail rows are kept: subtotal and grand-total rows are SQL
    aggregates whose meaning depends on the grouped layout — interleaved in a
    flat table they read as ordinary data rows and corrupt scanning/sorting.
    The group value becomes a leading string column instead, so no grouping
    information is lost.
    """
    detail_rows = [row for row in source_spec.rows if row.row_role == "detail"]
    if not detail_rows:
        raise WidgetSpecError(
            "Pivot table swap requires at least one detail row."
        )

    columns: list[dict[str, object]] = [
        {
            "key": source_spec.group_key,
            "label": source_spec.group_label,
            "type": "string",
        }
    ]
    columns.extend(
        {
            "key": column.key,
            "label": column.label,
            "type": "string" if column.format == "string" else "number",
        }
        for column in source_spec.columns
    )

    flattened_rows: list[Row] = []
    for row in detail_rows:
        flattened: Row = {source_spec.group_key: row.group}
        for column in source_spec.columns:
            flattened[column.key] = row.cells.get(column.key)
        flattened_rows.append(flattened)

    skeleton = {
        "widget": "tabular",
        "version": 1,
        "eyebrow": source_spec.eyebrow,
        "title": source_spec.title,
        "columns": columns,
        "rows": [dict(flattened_rows[0])],
    }
    return skeleton, flattened_rows


def _build_pivot_table_skeleton(
    source_spec: BaseWidgetSpec,
    rows: list[Row],
) -> tuple[dict[str, object], list[Row]]:
    """Lift a flat table into the degenerate single-group pivot.

    Every row becomes a detail row under one synthetic group. No subtotal or
    grand-total rows are synthesized: pivot aggregation lives in SQL
    (ADR 0003), and the swap path must never compute totals itself.
    """
    if not isinstance(source_spec, TabularWidgetSpec):
        msg = f"Unsupported pivot table swap source: {source_spec.widget}@1"
        raise WidgetSpecError(msg)
    _require_rows(rows)

    column_keys = [column.key for column in source_spec.columns]
    group_key = "group"
    while group_key in column_keys or group_key == "row_role":
        group_key = f"_{group_key}"

    remap_rows: list[Row] = []
    for row in rows:
        if any(key not in row for key in column_keys):
            raise WidgetSpecError("Swap rows are missing required result columns.")
        remap_row: Row = {"row_role": "detail", group_key: "All rows"}
        for key in column_keys:
            remap_row[key] = row[key]
        remap_rows.append(remap_row)

    seed = remap_rows[0]
    skeleton = {
        "widget": "pivot_table",
        "version": 1,
        "eyebrow": source_spec.eyebrow,
        "title": source_spec.title,
        "group_label": "Group",
        "group_key": group_key,
        "columns": [
            {
                "key": column.key,
                "label": column.label,
                "format": "number" if column.type == "number" else "string",
            }
            for column in source_spec.columns
        ],
        "rows": [
            {
                "row_role": "detail",
                "group": "All rows",
                "cells": {key: seed[key] for key in column_keys},
            }
        ],
    }
    return skeleton, remap_rows


def _build_ranked_breakdown_skeleton(
    source_spec: BaseWidgetSpec,
    rows: list[Row],
) -> tuple[dict[str, object], list[Row]]:
    first_row = _require_rows(rows)[0]
    row_keys = list(first_row.keys())
    if len(row_keys) < 2:
        raise WidgetSpecError(
            "Ranked breakdown swap requires label and numeric columns."
        )

    label_key = row_keys[0]
    value_key: str | None = None
    x_label = "Value"
    if isinstance(source_spec, TabularWidgetSpec):
        label_column = next(
            (column for column in source_spec.columns if column.type == "string"),
            None,
        )
        if label_column is not None:
            label_key = label_column.key
            label_index = source_spec.columns.index(label_column)
        else:
            label_index = 0
        numeric_column = next(
            (
                column
                for index, column in enumerate(source_spec.columns)
                if index > label_index and column.type == "number"
            ),
            None,
        ) or next(
            (column for column in source_spec.columns if column.type == "number"),
            None,
        )
        if numeric_column is not None:
            value_key = numeric_column.key
            x_label = numeric_column.label

    # Collect numeric columns for potential multi-series. When the source is a
    # tabular with a known label column, only consider numeric columns *after*
    # the label — a leading rank/ID column is not a metric.
    if isinstance(source_spec, TabularWidgetSpec):
        all_numeric_keys = [
            column.key
            for index, column in enumerate(source_spec.columns)
            if column.type == "number" and index > label_index
        ][:5]
    else:
        all_numeric_keys = [
            key
            for key, value in first_row.items()
            if key != label_key and _is_numeric(value)
        ][:5]

    if value_key is None or value_key == label_key:
        value_key = next(
            (
                key
                for key, value in first_row.items()
                if key != label_key and _is_numeric(value)
            ),
            None,
        )
    if value_key is None:
        raise WidgetSpecError(
            "Ranked breakdown swap requires label and numeric columns."
        )

    # Multi-series: 2+ numeric columns (excluding label), but only when they can
    # actually share one axis. A user swapping a funnel table to a breakdown
    # still gets a breakdown — of the leading measure alone, which is readable —
    # rather than a chart whose other bars sit on the minimum-width floor.
    if len(all_numeric_keys) >= 2 and (
        dwarfed_series(column_magnitudes(rows, all_numeric_keys)) is None
    ):
        projected_rows = _project_rows(rows, (label_key, *all_numeric_keys))
        projected_first = projected_rows[0]
        series: list[dict[str, object]] = []
        for key in all_numeric_keys:
            series.append(
                {
                    "name": _column_label(key),
                    "value_key": key,
                    "value": _normalize_numeric(projected_first[key]),
                }
            )
        series_title = ", ".join(_column_label(key) for key in all_numeric_keys)
        title_prefix = _title_for(source_spec)
        title = (
            title_prefix
            if title_prefix != source_spec.widget.replace("_", " ").title()
            else series_title
        )
        return {
            "widget": "ranked_breakdown",
            "version": 1,
            "eyebrow": _eyebrow_for(source_spec),
            "title": title,
            "x_label": " / ".join(_column_label(key) for key in all_numeric_keys),
            "label_key": label_key,
            "items": [
                {
                    "label": str(projected_first[label_key]),
                    "series": series,
                }
            ],
        }, projected_rows

    projected_rows = _project_rows(rows, (label_key, value_key))
    projected_first = projected_rows[0]
    seed_value = projected_first[value_key]
    if not _is_numeric(seed_value):
        raise WidgetSpecError(
            "Ranked breakdown swap requires label and numeric columns."
        )
    return {
        "widget": "ranked_breakdown",
        "version": 1,
        "eyebrow": _eyebrow_for(source_spec),
        "title": _title_for(source_spec),
        "x_label": x_label,
        "label_key": label_key,
        "value_key": value_key,
        "items": [
            {
                "label": str(projected_first[label_key]),
                "value": _normalize_numeric(seed_value),
            }
        ],
    }, projected_rows


def _build_time_trend_skeleton(
    source_spec: BaseWidgetSpec,
    rows: list[Row],
) -> tuple[dict[str, object], list[Row]]:
    if len(rows) < 2:
        raise WidgetSpecError("Time trend swap requires at least two result rows.")

    first_row = rows[0]
    date_key = next((key for key in first_row if _is_date_like_name(key)), None)
    if date_key is None:
        raise WidgetSpecError("No date column in this pin")

    value_keys = [
        key
        for key, value in first_row.items()
        if key != date_key and _is_numeric(value)
    ][:5]
    if not value_keys:
        raise WidgetSpecError("Time trend swap requires a numeric value column.")

    projected_rows = _project_rows(rows, (date_key, *value_keys))
    series: list[dict[str, object]] = []
    for value_key in value_keys:
        points: list[dict[str, object]] = [
            {"x": str(row[date_key]), "y": _normalize_numeric(row[value_key])}
            for row in projected_rows[:2]
        ]
        series.append({"name": _column_label(value_key), "points": points})
    series_spec: dict[str, object] | list[dict[str, object]] = (
        series[0] if len(series) == 1 else series
    )
    y_label = (
        _column_label(value_keys[0])
        if len(value_keys) == 1
        else " / ".join(_column_label(key) for key in value_keys)
    )
    title_suffix = (
        _column_label(value_keys[0])
        if len(value_keys) == 1
        else ", ".join(_column_label(key) for key in value_keys)
    )
    title_prefix = _title_for(source_spec)
    title = (
        title_prefix
        if title_prefix != source_spec.widget.replace("_", " ").title()
        else title_suffix
    )

    if isinstance(series_spec, dict):
        series_spec["value_key"] = value_keys[0]
    else:
        for entry, value_key in zip(series_spec, value_keys, strict=True):
            entry["value_key"] = value_key

    # Columns orders of magnitude apart cannot share a scale, and a user asking
    # for a trend is asking about direction over time. Scaling each line to its
    # own peak is what keeps every one of them visible; refusing the swap or
    # silently dropping the small columns would answer a question nobody asked.
    scaled = isinstance(series_spec, list) and (
        dwarfed_series(
            {
                _column_label(key): magnitude
                for key, magnitude in column_magnitudes(rows, value_keys).items()
            }
        )
        is not None
    )

    spec: dict[str, object] = {
        "widget": "time_trend",
        "version": 1,
        "eyebrow": _eyebrow_for(source_spec),
        "title": title,
        "x_label": _column_label(date_key),
        "y_label": y_label,
        "x_key": date_key,
        "series": series_spec,
    }
    if scaled:
        spec["series_scaling"] = "indexed_to_peak"
    return spec, projected_rows


def _require_rows(rows: list[Row]) -> list[Row]:
    if not rows:
        raise WidgetSpecError("Swap synthesis requires at least one result row.")
    return rows


def _iter_column_values(
    rows: list[Row],
) -> Iterable[tuple[str, list[object]]]:
    first_row = _require_rows(rows)[0]
    for key in first_row:
        yield key, [row.get(key) for row in rows]


def _project_rows(rows: list[Row], keys: tuple[str, ...]) -> list[Row]:
    projected: list[Row] = []
    for row in rows:
        if any(key not in row for key in keys):
            raise WidgetSpecError("Swap rows are missing required result columns.")
        projected.append({key: row[key] for key in keys})
    return projected


def _infer_column_type(values: list[object]) -> str:
    for value in values:
        if value is None:
            continue
        if _is_numeric(value):
            return "number"
        return "string"
    return "string"


def _eyebrow_for(source_spec: BaseWidgetSpec) -> str:
    if isinstance(
        source_spec,
        RankedBreakdownWidgetSpec | TabularWidgetSpec | PivotTableWidgetSpec,
    ):
        return source_spec.eyebrow
    return "Table"


def _title_for(source_spec: BaseWidgetSpec) -> str:
    if isinstance(
        source_spec,
        RankedBreakdownWidgetSpec | TabularWidgetSpec | PivotTableWidgetSpec,
    ):
        return source_spec.title
    return f"{source_spec.widget.replace('_', ' ').title()} view"


def _column_label(key: str) -> str:
    return key.replace("_", " ").strip().title()


def _has_date_like_column(columns: list[str]) -> bool:
    return any(_is_date_like_name(column) for column in columns)


def _is_date_like_name(value: str) -> bool:
    normalized = value.lower()
    return any(
        token in normalized
        for token in ("date", "day", "week", "month", "year", "time", "_at", "_on")
    )


def _is_numeric(value: object) -> bool:
    return type(value) in {int, float} or isinstance(value, Decimal)


def _normalize_numeric(value: object) -> int | float:
    if type(value) is int:
        return value
    if type(value) is float:
        return value
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise WidgetSpecError("Numeric widget swaps require finite result values.")
        return int(value) if value == value.to_integral_value() else float(value)
    raise WidgetSpecError("Numeric widget swaps require numeric result values.")
