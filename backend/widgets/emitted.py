"""Project an agent-emitted widget family onto a SQL result.

EtchBI is a formatter around the model, not a second analyst. Keep the family
the model named; fill only unambiguous bindings; coerce catalog-illegal format
tokens. Return None when that family cannot be built without guessing a column
— the caller then falls back to a result-shaped table.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal

from backend.shared.errors import EtchBIError, WidgetSpecError
from backend.widgets.bindings import validate_authored_bindings
from backend.widgets.declared_format import widget_format
from backend.widgets.format_resolver import (
    fill_missing_formats,
    resolve_pivot_column_format,
)
from backend.widgets.projection import project
from backend.widgets.registry import WidgetRegistry
from backend.widgets.specs import (
    PivotTableColumnSpec,
    SingleNumberWidgetSpec,
    TabularColumnSpec,
    TimeTrendWidgetSpec,
)

_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")
_TIME_NAME = re.compile(
    r"(?:^|_)(date|day|week|month|year|time|timestamp)(?:_|$)|_at$|_ts$",
    re.IGNORECASE,
)
_KPI_FORMATS = frozenset({"number", "currency", "percent", "points"})
_CHART_FORMATS = frozenset({"number", "currency", "percent", "compact", "points"})
_TABULAR_FORMATS = frozenset({"number", "currency", "percent", "compact"})
_NUMERIC_TYPE_ALIASES = frozenset(
    {"integer", "int", "float", "double", "decimal", "numeric", "percent"}
)
_DATA_FAMILIES = frozenset(
    {"single_number", "time_trend", "ranked_breakdown", "tabular", "pivot_table"}
)
_registry = WidgetRegistry()


def project_emitted_widget(
    spec: dict[str, object] | None,
    rows: list[dict[str, object]],
    *,
    comparison_rows: list[dict[str, object]] | None = None,
) -> dict[str, object] | None:
    """Keep the model's family if it can be built from ``rows``.

    Returns None when there are no rows, the spec names no family, bindings are
    ambiguous or wrong, or the catalog still cannot parse the result. Callers
    must not guess a measure column in that case — they table-fallback.
    """
    if not rows or not isinstance(spec, dict):
        return None
    family = _family(spec.get("widget"))
    if family is None:
        return None

    working = dict(spec)
    working["widget"] = family
    working.setdefault("version", 1)
    working = _coerce_formats(working, rows)
    working = _fill_unambiguous_bindings(working, rows)
    working = fill_missing_formats(working, rows)
    filled = _fill_required_text(working, rows)
    if filled is None:
        return None
    working = _drop_unknown_catalog_fields(filled)

    try:
        parsed = _registry.parse(working)
    except (WidgetSpecError, EtchBIError, ValueError, TypeError):
        return None

    findings = validate_authored_bindings(parsed, [list(rows[0].keys())])
    if findings:
        if (
            comparison_rows
            and isinstance(parsed, SingleNumberWidgetSpec | TimeTrendWidgetSpec)
            and parsed.comparison is not None
            and parsed.comparison.baseline_key is not None
        ):
            cmp_key = parsed.comparison.baseline_key
            cmp_cols = set(comparison_rows[0].keys())
            has_cmp_key = cmp_key in cmp_cols
            if isinstance(parsed, TimeTrendWidgetSpec):
                has_cmp_key = has_cmp_key and (
                    parsed.x_key is None or parsed.x_key in cmp_cols
                )
            if has_cmp_key:
                spec_without_cmp = parsed.model_copy(update={"comparison": None})
                base_findings = validate_authored_bindings(
                    spec_without_cmp, [list(rows[0].keys())]
                )
                if base_findings:
                    return None
            else:
                return None
        else:
            return None

    # A missing comparison is not a comparison. Dumping the Pydantic default
    # ``None`` stored ``"comparison": null`` and made a replaceable KPI look
    # like a vs/yoy widget.
    # File recipes distinguish explicit null measures from absent fields.
    source_values = working.get("source_values") is True
    dumped = parsed.model_dump(
        mode="json", exclude_none=not source_values, exclude_unset=source_values
    )
    if family in _DATA_FAMILIES:
        try:
            return project(dumped, rows, comparison_rows=comparison_rows)
        except (EtchBIError, WidgetSpecError, ValueError, TypeError, KeyError):
            return None
    return dumped


def _family(widget: object) -> str | None:
    if not isinstance(widget, str) or not widget:
        return None
    return widget.split("@", maxsplit=1)[0]


def _coerce_formats(
    spec: dict[str, object], rows: list[dict[str, object]]
) -> dict[str, object]:
    family = _family(spec.get("widget"))
    working = dict(spec)
    if family == "single_number":
        fmt = spec.get("format")
        if isinstance(fmt, str) and fmt not in _KPI_FORMATS:
            working["format"] = _kpi_format_for_ratio(spec, rows)

    columns = spec.get("columns")
    if family == "tabular" and isinstance(columns, list):
        rewritten: list[object] = []
        changed = False
        for column in columns:
            if not isinstance(column, dict):
                rewritten.append(column)
                continue
            coerced, col_changed = _coerce_tabular_column(column, rows)
            rewritten.append(coerced)
            if col_changed:
                changed = True
        if changed:
            working["columns"] = rewritten

    if family == "pivot_table" and isinstance(columns, list):
        rewritten_pivot: list[object] = []
        pivot_changed = False
        for column in columns:
            if not isinstance(column, dict):
                rewritten_pivot.append(column)
                continue
            coerced, col_changed = _coerce_pivot_column(column, rows)
            rewritten_pivot.append(coerced)
            if col_changed:
                pivot_changed = True
        if pivot_changed:
            working["columns"] = rewritten_pivot

    if family in {"time_trend", "ranked_breakdown"}:
        field = "y_format" if family == "time_trend" else "value_format"
        fmt = spec.get(field)
        if isinstance(fmt, str) and fmt not in _CHART_FORMATS:
            working.pop(field, None)

    return fill_missing_formats(working, rows)


def _kpi_format_for_ratio(
    spec: dict[str, object], rows: list[dict[str, object]]
) -> str:
    key = spec.get("value_key")
    if not isinstance(key, str):
        numeric = _numeric_columns(rows)
        key = numeric[0] if len(numeric) == 1 else None
    if not isinstance(key, str):
        return "number"
    values = [row.get(key) for row in rows]
    resolved = resolve_pivot_column_format(column_key=key, values=values)
    if resolved == "percent":
        return "percent"
    if resolved == "currency":
        return "currency"
    if _rate_in_unit_interval(values):
        return "percent"
    nearest = widget_format("ratio", "single_number")
    return nearest if nearest in _KPI_FORMATS else "number"


def _coerce_tabular_column(
    column: dict[str, object], rows: list[dict[str, object]]
) -> tuple[dict[str, object], bool]:
    rewritten = dict(column)
    changed = False
    key = rewritten.get("key")
    values = [row.get(key) for row in rows] if isinstance(key, str) else []
    col_type = rewritten.get("type")
    if not isinstance(col_type, str) or not col_type.strip():
        rewritten["type"] = "number" if _values_are_numeric(values) else "string"
        changed = True
    elif isinstance(col_type, str):
        folded = col_type.casefold()
        if folded not in {"string", "number"}:
            if folded in _NUMERIC_TYPE_ALIASES:
                rewritten["type"] = "number"
                if folded == "percent" and not _filled_key(rewritten.get("format")):
                    rewritten["format"] = "percent"
            else:
                rewritten["type"] = "string"
            changed = True
    fmt = rewritten.get("format")
    if fmt == "ratio":
        nearest = widget_format("ratio", "tabular") or "number"
        if _rate_in_unit_interval(values):
            nearest = "percent"
        rewritten["format"] = nearest
        changed = True
    elif isinstance(fmt, str) and fmt not in _TABULAR_FORMATS:
        rewritten["format"] = "number"
        changed = True
    elif fmt == "percent" and values and not _rate_in_unit_interval(values):
        rewritten["format"] = "number"
        changed = True
    return rewritten, changed


def _coerce_pivot_column(
    column: dict[str, object], rows: list[dict[str, object]]
) -> tuple[dict[str, object], bool]:
    rewritten = dict(column)
    changed = False
    key = rewritten.get("key")
    values = [row.get(key) for row in rows] if isinstance(key, str) else []
    fmt = rewritten.get("format")
    allowed = {"string", "integer", "number", "percent", "ratio", "currency"}
    if not isinstance(fmt, str) or fmt not in allowed:
        rewritten["format"] = resolve_pivot_column_format(
            column_key=str(key) if isinstance(key, str) else "",
            values=values,
        )
        changed = True
    elif fmt == "ratio":
        rewritten["format"] = "percent" if _rate_in_unit_interval(values) else "number"
        changed = True
    if not _filled_key(rewritten.get("label")) and isinstance(key, str):
        rewritten["label"] = _humanize(key)
        changed = True
    return rewritten, changed


def _drop_unknown_catalog_fields(spec: dict[str, object]) -> dict[str, object]:
    family = _family(spec.get("widget"))
    version = spec.get("version", 1)
    if family is None or type(version) is not int:
        return spec
    try:
        spec_class = _registry.lookup(family, version)
    except WidgetSpecError:
        return spec
    allowed = set(spec_class.model_fields)
    out = {key: value for key, value in spec.items() if key in allowed}
    columns = out.get("columns")
    if not isinstance(columns, list):
        return out
    column_fields = (
        set(TabularColumnSpec.model_fields)
        if family == "tabular"
        else set(PivotTableColumnSpec.model_fields)
        if family == "pivot_table"
        else None
    )
    if column_fields is None:
        return out
    rewritten: list[object] = []
    for column in columns:
        if isinstance(column, dict):
            rewritten.append(
                {key: value for key, value in column.items() if key in column_fields}
            )
        else:
            rewritten.append(column)
    out["columns"] = rewritten
    return out


def _rate_in_unit_interval(values: list[object]) -> bool:
    numeric: list[float] = []
    for value in values:
        if value is None or isinstance(value, bool):
            continue
        try:
            numeric.append(float(value))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            continue
    if not numeric:
        return False
    # A column of 0/1 flags is a count, not a rate. Mixed values inside
    # [-1, 1] that are not all endpoints are the conversion-rate case.
    if all(value in {0.0, 1.0, -1.0} for value in numeric):
        return False
    return all(-1.0 <= value <= 1.0 for value in numeric)


def _fill_unambiguous_bindings(
    spec: dict[str, object], rows: list[dict[str, object]]
) -> dict[str, object]:
    family = _family(spec.get("widget"))
    temporal = _temporal_columns(rows)
    numeric = [key for key in _numeric_columns(rows) if key not in temporal]
    labels = [key for key in rows[0] if key not in numeric and key not in temporal]

    out = dict(spec)
    if family == "single_number":
        if not _filled_key(out.get("value_key")) and len(numeric) == 1:
            out["value_key"] = numeric[0]
        return out

    if family == "time_trend":
        if not _filled_key(out.get("x_key")) and len(temporal) == 1:
            out["x_key"] = temporal[0]
        value_key = _unambiguous_measure_key(out, numeric)
        series = out.get("series")
        filled_series = _bind_series_value_key(series, value_key)
        if filled_series is not None:
            out["series"] = filled_series
        elif value_key is not None:
            out["series"] = {
                "name": _humanize(value_key),
                "points": [],
                "value_key": value_key,
            }
        return out

    if family == "ranked_breakdown":
        if not _filled_key(out.get("label_key")) and len(labels) == 1:
            out["label_key"] = labels[0]
        if not _filled_key(out.get("value_key")) and len(numeric) == 1:
            out["value_key"] = numeric[0]
        return out

    if family == "pivot_table":
        if not _filled_key(out.get("group_key")) and len(labels) == 1:
            out["group_key"] = labels[0]
        return out

    return out


def _unambiguous_measure_key(spec: dict[str, object], numeric: list[str]) -> str | None:
    existing = spec.get("value_key")
    if _filled_key(existing):
        return str(existing)
    series_key = _first_series_value_key(spec)
    if series_key is not None:
        return series_key
    if len(numeric) == 1:
        return numeric[0]
    return None


def _bind_series_value_key(series: object, value_key: str | None) -> object | None:
    if value_key is None:
        return series
    if isinstance(series, dict):
        if _filled_key(series.get("value_key")):
            return series
        return {**series, "value_key": value_key}
    if isinstance(series, list) and len(series) == 1 and isinstance(series[0], dict):
        item = series[0]
        if _filled_key(item.get("value_key")):
            return series
        return [{**item, "value_key": value_key}]
    return series


def _fill_required_text(
    spec: dict[str, object], rows: list[dict[str, object]]
) -> dict[str, object] | None:
    family = _family(spec.get("widget"))
    if family == "single_number":
        return _ensure_kpi_text(spec)
    if family == "time_trend":
        return _ensure_trend_shape(spec, rows)
    if family == "ranked_breakdown":
        return _ensure_ranked_shape(spec, rows)
    if family == "tabular":
        return _ensure_tabular_shape(spec, rows)
    if family == "pivot_table":
        return _ensure_pivot_shape(spec, rows)
    return spec


def _ensure_kpi_text(spec: dict[str, object]) -> dict[str, object]:
    value_key = spec.get("value_key")
    label_source = value_key if isinstance(value_key, str) else "value"
    out = dict(spec)
    if not _filled_key(out.get("eyebrow")):
        out["eyebrow"] = "Metric"
    if not _filled_key(out.get("label")):
        out["label"] = _humanize(label_source)
    if not _filled_key(out.get("value")):
        out["value"] = "0"
    return out


def _ensure_trend_shape(
    spec: dict[str, object], rows: list[dict[str, object]]
) -> dict[str, object] | None:
    out = dict(spec)
    x_key = out.get("x_key")
    value_key = out.get("value_key") or _first_series_value_key(out)
    if not isinstance(x_key, str) or not isinstance(value_key, str):
        return None

    if not _filled_key(out.get("eyebrow")):
        out["eyebrow"] = "Trend"
    if not _filled_key(out.get("title")):
        out["title"] = _humanize(value_key)
    if not _filled_key(out.get("x_label")):
        out["x_label"] = _humanize(x_key)
    if not _filled_key(out.get("y_label")):
        out["y_label"] = _humanize(value_key)

    if not _series_has_points(out.get("series")):
        points = _chart_values(
            rows, x_key, value_key, "x", "y", keep_gaps=out.get("source_values") is True
        )
        if not points:
            return None
        out["series"] = {
            "name": _humanize(value_key),
            "points": points,
            "value_key": value_key,
        }
        out["x_key"] = x_key
    return out


def _ensure_ranked_shape(
    spec: dict[str, object], rows: list[dict[str, object]]
) -> dict[str, object] | None:
    out = dict(spec)
    label_key = out.get("label_key")
    value_key = out.get("value_key")
    items = out.get("items")
    has_items = isinstance(items, list) and bool(items)
    if not has_items:
        if not isinstance(label_key, str) or not isinstance(value_key, str):
            return None
        built = _chart_values(
            rows,
            label_key,
            value_key,
            "label",
            "value",
            keep_gaps=out.get("source_values") is True,
        )
        if not built:
            return None
        out["items"] = built
    if not _filled_key(out.get("eyebrow")):
        out["eyebrow"] = "Ranking"
    if not _filled_key(out.get("title")):
        title_source = value_key if isinstance(value_key, str) else "Breakdown"
        out["title"] = _humanize(title_source)
    if not _filled_key(out.get("x_label")) and isinstance(value_key, str):
        out["x_label"] = _humanize(value_key)
    return out


def _ensure_tabular_shape(
    spec: dict[str, object], rows: list[dict[str, object]]
) -> dict[str, object] | None:
    if not rows:
        return None
    out = dict(spec)
    columns = out.get("columns")
    if not isinstance(columns, list) or not columns:
        numeric = set(_numeric_columns(rows))
        keys = list(rows[0])
        grouping_key = next(
            (key for key in ("breakdown", "group_dim") if key in keys),
            None,
        )
        if grouping_key is not None:
            keys = [grouping_key, *[key for key in keys if key != grouping_key]]
        group_label = out.get("group_label")
        columns = [
            {
                "key": key,
                "label": (
                    str(group_label)
                    if key == grouping_key
                    and isinstance(group_label, str)
                    and group_label.strip()
                    else _humanize(str(key))
                ),
                "type": "number" if key in numeric else "string",
            }
            for key in keys
        ]
        out["columns"] = columns
    keys = [
        str(column["key"])
        for column in columns
        if isinstance(column, dict) and isinstance(column.get("key"), str)
    ]
    if not keys:
        return None
    existing_rows = out.get("rows")
    if not isinstance(existing_rows, list) or not existing_rows:
        out["rows"] = [_catalog_row(row, keys) for row in rows]
    if not _filled_key(out.get("eyebrow")):
        out["eyebrow"] = "Table"
    if not _filled_key(out.get("title")):
        out["title"] = "Table"
    return out


def _ensure_pivot_shape(
    spec: dict[str, object], rows: list[dict[str, object]]
) -> dict[str, object] | None:
    if not rows:
        return None
    out = dict(spec)
    group_key = out.get("group_key")
    if not isinstance(group_key, str) or group_key not in rows[0]:
        labels = [
            key
            for key in rows[0]
            if key != "row_role" and key not in _numeric_columns(rows)
        ]
        if len(labels) != 1:
            return None
        group_key = labels[0]
        out["group_key"] = group_key
    measure_keys = [key for key in rows[0] if key not in {group_key, "row_role"}]
    if not measure_keys:
        return None
    columns = out.get("columns")
    if not isinstance(columns, list) or not columns:
        columns = [
            {
                "key": key,
                "label": _humanize(str(key)),
                "format": resolve_pivot_column_format(
                    column_key=key,
                    values=[row.get(key) for row in rows],
                ),
            }
            for key in measure_keys
        ]
        out["columns"] = columns
    column_keys = [
        str(column["key"])
        for column in columns
        if isinstance(column, dict) and isinstance(column.get("key"), str)
    ]
    if not column_keys:
        return None
    existing_rows = out.get("rows")
    if not isinstance(existing_rows, list) or not existing_rows:
        painted_rows: list[dict[str, object]] = []
        for row in rows:
            role = row.get("row_role")
            row_role = role if role in {"detail", "subtotal", "total"} else "detail"
            group_value = row.get(group_key)
            painted_rows.append(
                {
                    "row_role": row_role,
                    "group": (
                        None
                        if row_role == "total" or group_value is None
                        else str(group_value)
                    ),
                    "cells": _catalog_row(row, column_keys),
                }
            )
        out["rows"] = painted_rows
    if not _filled_key(out.get("eyebrow")):
        out["eyebrow"] = "Pivot"
    if not _filled_key(out.get("title")):
        out["title"] = _humanize(str(group_key))
    if not _filled_key(out.get("group_label")):
        out["group_label"] = _humanize(str(group_key))
    return out


def _values_are_numeric(values: list[object]) -> bool:
    seen = False
    for value in values:
        if value is None:
            continue
        if _chart_number(value) is None:
            return False
        seen = True
    return seen


def _catalog_row(row: dict[str, object], keys: list[str]) -> dict[str, object]:
    painted: dict[str, object] = {}
    for key in keys:
        value = row.get(key)
        number = _chart_number(value)
        if number is not None:
            painted[key] = number
        elif value is None:
            painted[key] = None
        else:
            painted[key] = str(value)
    return painted


def _chart_values(
    rows: list[dict[str, object]],
    dimension: str,
    measure: str,
    label_slot: str,
    value_slot: str,
    *,
    keep_gaps: bool,
) -> list[dict[str, object]]:
    values: list[dict[str, object]] = []
    for row in rows:
        label = row.get(dimension)
        value = _chart_number(row.get(measure))
        if not keep_gaps and (value is None or label is None):
            continue
        values.append({label_slot: str(label), value_slot: value})
    return values


def _series_has_points(series: object) -> bool:
    if isinstance(series, dict):
        points = series.get("points")
        return isinstance(points, list) and bool(points)
    if isinstance(series, list) and series:
        first = series[0]
        if isinstance(first, dict):
            points = first.get("points")
            return isinstance(points, list) and bool(points)
    return False


def _first_series_value_key(spec: dict[str, object]) -> str | None:
    series = spec.get("series")
    if isinstance(series, dict):
        key = series.get("value_key")
        return key if isinstance(key, str) and key else None
    if isinstance(series, list) and series:
        first = series[0]
        if isinstance(first, dict):
            key = first.get("value_key")
            return key if isinstance(key, str) and key else None
    return None


def _numeric_columns(rows: list[dict[str, object]]) -> list[str]:
    first = rows[0]
    return [
        key
        for key in first
        if resolve_pivot_column_format(
            column_key=key, values=[row.get(key) for row in rows]
        )
        != "string"
    ]


def _temporal_columns(rows: list[dict[str, object]]) -> list[str]:
    first = rows[0]
    found: list[str] = []
    for key in first:
        if _TIME_NAME.search(key):
            found.append(key)
            continue
        values = [row.get(key) for row in rows if row.get(key) is not None]
        if values and all(_looks_like_time_value(value) for value in values[:20]):
            found.append(key)
    return found


def _looks_like_time_value(value: object) -> bool:
    if isinstance(value, (date, datetime)):
        return True
    if isinstance(value, str) and _ISO_DATE.match(value.strip()):
        return True
    return False


def _chart_number(value: object) -> int | float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value
    if isinstance(value, Decimal):
        if not value.is_finite():
            return None
        return float(value)
    return None


def _filled_key(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _humanize(key: str) -> str:
    return key.replace("_", " ").title()
