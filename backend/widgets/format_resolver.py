"""Deterministic measure-format resolution (PRD #240, slice #242).

A pure, I/O-free deep module that maps a numeric column (its key + sample
values, plus any agent-declared format) to a presentation format. It exists so a
missing or wrong format never surfaces a raw float on a tile — a conversion rate
must render as ``0.32%``, not ``0.00322580645161290323`` (see the **Measure
format** glossary entry in CONTEXT.md).

Contract:

* An agent-declared format always wins (the agent's column overlay / named-metric
  ``format`` is authoritative; the resolver only fills gaps).
* A 0–1 rate-named column resolves to ``percent``.
* A ratio-named column (C2D, ``a_per_b``, ``x/y``) resolves to ``ratio`` —
  decimals, never a raw long float, and never forced into a misleading percent
  (a ratio can exceed 1).
* A currency-named or declared-currency column resolves to ``currency``.
* All-integer measures resolve to ``integer`` (grouped thousands).
* Any other numeric column resolves to ``number`` (bounded decimals).
* A column with no numeric values resolves to ``string``.

The output tokens are the ``pivot_table`` column formats; ``tabular_type`` gives
the coarse ``string``/``number`` the flat-table spec carries.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Literal

from backend.widgets.measure_format import parse_measure

PivotColumnFormat = Literal[
    "string", "integer", "number", "percent", "ratio", "currency"
]
TabularColumnType = Literal["string", "number"]

# Valid agent-declared pivot formats — anything else is ignored (gap-filled).
_VALID_PIVOT_FORMATS: frozenset[str] = frozenset(
    {"string", "integer", "number", "percent", "ratio", "currency"}
)

# Name patterns that denote a 0–1 rate that should render as a percentage.
_RATE_NAME = re.compile(
    r"(?:^|_)(rate|pct|percent|percentage|share|cvr|ctr|conv|conversion)(?:_|$)"
    r"|_rate$|_pct$|rate_|percent_",
    re.IGNORECASE,
)

# Name patterns that denote a ratio (may exceed 1) — render with decimals.
_RATIO_NAME = re.compile(
    r"(?:^|_)(ratio|c2d|s2d|per|avg|average|mean|index)(?:_|$)|_per_|_ratio$|/",
    re.IGNORECASE,
)

# Name patterns that denote money. Declared currency also wins (it used to be
# dropped because it was not in the allowed pivot-format set).
_CURRENCY_NAME = re.compile(
    r"(?:^|_)(revenue|spend|cost|price|usd|ggr|ngr|sales|payout|dollar|currency|amount)(?:_|$)",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class ResolvedFormat:
    pivot_format: PivotColumnFormat
    tabular_type: TabularColumnType


def _as_decimal(value: object) -> Decimal | None:
    """Native number or a measure string (``30560``, ``30,560``, ``$12.50``).

    Postgres 0/0 rates arrive as Decimal NaN / sNaN. ``float(sNaN)`` and
    ``to_integral_value()`` raise ``InvalidOperation``. Skip non-finite
    values so a proposed pivot still paints.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        if not value.is_finite():
            return None
        return value
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        try:
            return Decimal(str(value))
        except (InvalidOperation, OverflowError, ValueError):
            return None
    if isinstance(value, str):
        return parse_measure(value)
    return None


def _numeric_values(values: list[object]) -> list[float]:
    out: list[float] = []
    for value in values:
        parsed = _as_decimal(value)
        if parsed is not None:
            try:
                out.append(float(parsed))
            except (InvalidOperation, OverflowError, ValueError):
                continue
    return out


def _is_native_number(value: object) -> bool:
    return isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)


def _all_integral(values: list[object]) -> bool:
    saw = False
    for value in values:
        if value is None or isinstance(value, bool):
            continue
        parsed = _as_decimal(value)
        if parsed is None:
            # Non-finite native numbers (sNaN / NaN / Infinity) are skipped so
            # a 0/0 rate cell does not fail the whole column.
            if _is_native_number(value):
                continue
            return False
        if parsed != parsed.to_integral_value():
            return False
        saw = True
    return saw


def _has_any_numeric(values: list[object]) -> bool:
    """True when the column is a measure, including numeric strings.

    A column of ``"30560"`` used to resolve as ``string`` because JSON /
    pin-refresh stringify the warehouse int. That typed the column as text
    and the renderer skipped grouping.

    Native numeric samples (including non-finite Decimal/float from a 0/0
    rate) still count so a proposed pivot paints.
    """
    saw_measure = False
    saw_non_measure = False
    saw_native = False
    for value in values:
        if value is None or isinstance(value, bool):
            continue
        if _is_native_number(value):
            saw_native = True
            continue
        if _as_decimal(value) is None:
            saw_non_measure = True
        else:
            saw_measure = True
    if saw_native:
        return True
    if saw_non_measure:
        return False
    return saw_measure


def looks_like_rate(column_key: str) -> bool:
    return bool(_RATE_NAME.search(column_key))


def looks_like_ratio(column_key: str) -> bool:
    return bool(_RATIO_NAME.search(column_key))


def looks_like_currency(column_key: str) -> bool:
    return bool(_CURRENCY_NAME.search(column_key))


def resolve_pivot_column_format(
    *,
    column_key: str,
    values: list[object],
    declared_format: str | None = None,
) -> PivotColumnFormat:
    """Resolve the ``pivot_table`` column format for one column.

    ``declared_format`` (from the agent's column overlay / named-metric format)
    takes precedence whenever it is a valid pivot format.
    """
    if declared_format in _VALID_PIVOT_FORMATS:
        return declared_format  # type: ignore[return-value]

    if not _has_any_numeric(values):
        # No numeric sample — but if the first non-null is a string, keep string;
        # an all-null column also degrades to string (nothing to format).
        return "string"

    numeric = _numeric_values(values)
    # A 0–1 rate- or ratio-named column → percent (the headline raw-float case).
    #
    # The values decide, not the name. `c2d_rate` matches both vocabularies —
    # "c2d" reads as a ratio, "_rate" as a rate — and the ratio name used to win,
    # so a conversion rate rendered as `0.0033` while the dashboard review
    # separately raised `measure_format_mismatch` for exactly that. The same
    # happens for a column named only `c2d`: C2D in this product is FTDs/clicks,
    # a 0–1 rate, and a chart over it was shipping `0.0036` because the catalog
    # had no axis-format slot and the resolver answered `ratio`. The guard the
    # ratio rule exists for ("a ratio can exceed 1") is checked here against the
    # data: a column whose every value sits inside 0–1 is not that ratio.
    if (
        (looks_like_rate(column_key) or looks_like_ratio(column_key))
        and numeric
        and all(-1.0 <= v <= 1.0 for v in numeric)
        and not _all_integral(values)
    ):
        return "percent"

    # A ratio-named column (may exceed 1) → bounded decimals, never raw.
    if looks_like_ratio(column_key) and not _all_integral(values):
        return "ratio"

    if looks_like_currency(column_key):
        return "currency"

    if _all_integral(values):
        return "integer"

    return "number"


def resolve_format(
    *,
    column_key: str,
    values: list[object],
    declared_format: str | None = None,
) -> ResolvedFormat:
    """Resolve both the pivot format and the coarse tabular type for a column."""
    pivot_format = resolve_pivot_column_format(
        column_key=column_key,
        values=values,
        declared_format=declared_format,
    )
    tabular_type: TabularColumnType = "string" if pivot_format == "string" else "number"
    return ResolvedFormat(pivot_format=pivot_format, tabular_type=tabular_type)


# Tokens a trend's `y_format` / a breakdown's `value_format` share with a table
# cell. Filling `number` would not change what the renderer prints (plainNumber
# is the default), so the gap-fill only writes the two tokens that *would*
# otherwise lie: a 0–1 rate as a raw float, and money as a bare count.
_CHART_AXIS_FORMATS: frozenset[str] = frozenset({"percent", "currency"})
_TABLE_GAP_FORMATS = _CHART_AXIS_FORMATS
_KPI_GAP_FORMATS = _CHART_AXIS_FORMATS
# Unit / compact tokens already declare how to read the number. `number` does
# not — it is the grouped-number default and may be upgraded to percent or
# currency when the resolver is confident.
_UNIT_FORMATS_BLOCK_FILL: frozenset[str] = frozenset(
    {"percent", "currency", "compact", "points"}
)


def _format_blocks_fill(value: object) -> bool:
    """True when a unit or compact token is set and must not be filled over."""
    return isinstance(value, str) and value in _UNIT_FORMATS_BLOCK_FILL


def _column_values(rows: list[dict[str, object]], key: str) -> list[object]:
    """SQL rows or already-reshaped pivot rows (``cells``)."""
    values: list[object] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        cells = row.get("cells")
        if isinstance(cells, dict) and key in cells:
            values.append(cells[key])
        elif key in row:
            values.append(row[key])
    return values


def chart_axis_format(*, column_key: str, values: list[object]) -> str | None:
    """The axis format this column should carry, or None to leave the spec alone."""
    resolved = resolve_pivot_column_format(column_key=column_key, values=values)
    return resolved if resolved in _CHART_AXIS_FORMATS else None


def fill_missing_chart_formats(
    spec: dict[str, object],
    rows: list[dict[str, object]],
) -> dict[str, object]:
    """Write `y_format` / `value_format` when every bound series agrees.

    Unit tokens (`percent`, `currency`, `compact`) win. ``number`` and an
    omitted format may be upgraded to percent or currency when the resolver
    is confident. Mixed-unit charts (a rate beside a count) cannot share one
    axis format, so they stay undeclared rather than claiming percent for
    clicks. A count-only chart is also left undeclared: the renderer already
    groups thousands.
    """
    widget = str(spec.get("widget", "")).split("@", maxsplit=1)[0]
    field = _chart_format_field(widget)
    if field is None or spec.get("source_values") is True:
        return spec
    if _format_blocks_fill(spec.get(field)):
        return spec
    keys = _chart_measure_keys(spec)
    if not keys or not rows:
        return spec
    resolved: list[str] = []
    for key in keys:
        axis = chart_axis_format(
            column_key=key,
            values=_column_values(rows, key),
        )
        if axis is None:
            return spec
        resolved.append(axis)
    if len(set(resolved)) != 1:
        return spec
    return {**spec, field: resolved[0]}


def _chart_format_field(widget: str) -> str | None:
    if widget == "time_trend":
        return "y_format"
    if widget == "ranked_breakdown":
        return "value_format"
    return None


def _chart_measure_keys(spec: dict[str, object]) -> list[str]:
    widget = str(spec.get("widget", "")).split("@", maxsplit=1)[0]
    keys: list[str] = []
    if widget == "time_trend":
        series = spec.get("series")
        entries: list[object]
        if isinstance(series, list):
            entries = series
        elif isinstance(series, dict):
            entries = [series]
        else:
            entries = []
        for entry in entries:
            if isinstance(entry, dict) and isinstance(entry.get("value_key"), str):
                keys.append(str(entry["value_key"]))
    elif widget == "ranked_breakdown":
        value_key = spec.get("value_key")
        if isinstance(value_key, str) and value_key:
            keys.append(value_key)
        items = spec.get("items")
        if isinstance(items, list):
            for item in items:
                if not isinstance(item, dict):
                    continue
                nested = item.get("series")
                if not isinstance(nested, list):
                    continue
                for entry in nested:
                    if isinstance(entry, dict) and isinstance(
                        entry.get("value_key"), str
                    ):
                        keys.append(str(entry["value_key"]))
                break
    seen: set[str] = set()
    unique: list[str] = []
    for key in keys:
        if key not in seen:
            seen.add(key)
            unique.append(key)
    return unique


def fill_missing_kpi_format(
    spec: dict[str, object],
    rows: list[dict[str, object]],
) -> dict[str, object]:
    """Write a KPI's `format` when the agent omitted it or declared ``number``.

    Unit tokens (`percent`, `currency`) win. ``number`` may be upgraded to
    percent or currency when the resolver is confident. Stamps the token
    only — rewriting the display string is `project()`'s job so a stored
    `0.0036` becomes `0.36%` on any path that re-reads the rows.
    """
    widget = str(spec.get("widget", "")).split("@", maxsplit=1)[0]
    if widget != "single_number" or spec.get("source_values") is True:
        return spec
    if _format_blocks_fill(spec.get("format")):
        return spec
    value_key = spec.get("value_key")
    if not isinstance(value_key, str) or not value_key:
        return spec
    values = _column_values(rows, value_key)
    if not values:
        return spec
    resolved = resolve_pivot_column_format(column_key=value_key, values=values)
    if resolved not in _KPI_GAP_FORMATS:
        return spec
    return {**spec, "format": resolved}


def fill_missing_table_formats(
    spec: dict[str, object],
    rows: list[dict[str, object]],
) -> dict[str, object]:
    """Write a table or pivot column's `format` when omitted or ``number``.

    Same rule as a chart axis: unit tokens (`percent`, `currency`, `compact`)
    win; ``number`` may be upgraded to percent or currency. Only those two
    tokens are filled — a count already renders as a grouped number when
    ``format`` is null.
    """
    widget = str(spec.get("widget", "")).split("@", maxsplit=1)[0]
    if widget not in {"tabular", "pivot_table"} or spec.get("source_values") is True:
        return spec
    columns = spec.get("columns")
    if not isinstance(columns, list) or not rows:
        return spec
    rewritten: list[object] = []
    changed = False
    for column in columns:
        if not isinstance(column, dict):
            rewritten.append(column)
            continue
        if _format_blocks_fill(column.get("format")):
            rewritten.append(column)
            continue
        key = column.get("key")
        if not isinstance(key, str) or not key:
            rewritten.append(column)
            continue
        resolved = resolve_pivot_column_format(
            column_key=key,
            values=_column_values(rows, key),
        )
        if resolved not in _TABLE_GAP_FORMATS:
            rewritten.append(column)
            continue
        rewritten.append({**column, "format": resolved})
        changed = True
    if not changed:
        return spec
    return {**spec, "columns": rewritten}


def fill_missing_formats(
    spec: dict[str, object],
    rows: list[dict[str, object]],
) -> dict[str, object]:
    """Fill omitted percent/currency formats on every data-bearing family.

    Chat, pin refresh, tile persist, and dashboard hydration all go through
    this so a 0–1 rate cannot print as ``0.0134`` on a KPI, chart, table, or
    pivot depending on which surface painted it. Unit tokens (`percent`,
    `currency`, `compact`) win; ``number`` may be upgraded to percent or
    currency. Mixed-unit charts stay undeclared.
    """
    return fill_missing_table_formats(
        fill_missing_chart_formats(fill_missing_kpi_format(spec, rows), rows),
        rows,
    )
