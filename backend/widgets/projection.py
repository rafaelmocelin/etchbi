"""The one way a widget reads itself out of a result: by key, or not at all.

A widget spec is a projection over a SQL result (ADR 0009). Until now every
stage that re-projected one — the dashboard build's paint, pin persistence, the
cold-path refresh, a dashboard filter change, a comparison period — had to work
out for itself *which column* fed each rendered value, because three of the five
data widgets recorded their numbers with no column address. Each stage guessed
differently: by normalized name, by "the only numeric column", by position. So
the same tile could paint one column at build time and a different one after a
filter change, and nothing in the system could tell that had happened.

The keys removed the question. `single_number` names `value_key`, `time_trend`
names `x_key` and a `value_key` per series, `ranked_breakdown` names `label_key`
and its value keys, `tabular` and `pivot_table` have always addressed their
columns through `columns[].key`. This module is the single reader of those keys,
and it is deliberately the *only* place in the codebase that decides which
column feeds a value.

Two rules give it its shape:

**It reads strictly.** A key that names a column the result does not have is a
typed failure that says which key and which columns exist. It is never a licence
to look for a plausible substitute — a wrong column is worse than a refusal,
because a refusal is visible and a wrong column is a tile confidently showing
the wrong number.

**Extra and reordered columns are fine.** The spec addresses what it needs; the
result may carry more. Only a genuinely absent column fails, which is drift and
belongs to the drift detector.

Pure: no I/O, no database, no model calls.
"""

from __future__ import annotations

import math
import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import cast

from backend.shared.errors import (
    PinDataShapeMismatchError,
    PinResultEmptyError,
    UnboundWidgetError,
    WidgetSpecError,
)
from backend.shared.text import category_label, plural
from backend.widgets.commensurability import trend_scaled_to_peaks
from backend.widgets.format_resolver import (
    fill_missing_chart_formats,
    fill_missing_formats,
    fill_missing_table_formats,
)
from backend.widgets.measure_format import (
    coerce_plain_number,
    display_is_compact,
    format_compact_measure,
    format_measure,
    format_numeric,
    infer_format_from_display,
    parse_measure,
)
from backend.widgets.pivot import (
    PIVOT_MAX_LINES,
    pivot_long_rows,
    top_lines_sentence,
    without_top_lines_sentence,
)
from backend.widgets.registry import WidgetRegistry
from backend.widgets.specs import (
    BaseWidgetSpec,
    PivotTableWidgetSpec,
    ProseWidgetSpec,
    RankedBreakdownItemSpec,
    RankedBreakdownWidgetSpec,
    SectionHeadingWidgetSpec,
    SingleNumberCardSpec,
    SingleNumberWidgetSpec,
    TabularWidgetSpec,
    TimeTrendWidgetSpec,
    strip_forbidden_widget_fields,
)

type Row = dict[str, object]

# ADR 0003's pivot vocabulary: a ROLLUP/GROUPING SETS result marks each row as
# detail, subtotal or total.
ROW_ROLE_KEY = "row_role"
AGGREGATE_ROW_ROLES = frozenset({"subtotal", "total"})
_PIVOT_ROW_ROLE_VALUES = frozenset({"detail", *AGGREGATE_ROW_ROLES})


def row_role_is_pivot_scaffolding(rows: list[Row]) -> bool:
    """Whether `row_role` here is ADR 0003's marker or a column of real data.

    Decided from the values, deliberately not from the widget spec. The first
    version of this asked the spec — a table that declared `row_role` among its
    own columns was assumed to be showing it on purpose — which read as
    conservative and was in fact the bug preserving itself. A pivot never
    reaches the flat-table projection, so the only spec that ever declares
    `row_role` as a table column is a *degraded* pivot: exactly the tile the
    rule exists to clean up, exempting itself because the failed build had
    written the scaffolding into the spec.

    The values are the honest signal. A customer relation may have its own
    `row_role` column holding "admin"/"editor", and dropping those rows would
    delete data; the pivot marker is recognisable because every row carries the
    key and every non-null value comes from the pivot vocabulary.
    """
    seen: set[str] = set()
    for row in rows:
        if ROW_ROLE_KEY not in row:
            return False
        value = row[ROW_ROLE_KEY]
        if value is None:
            continue
        seen.add(str(value).strip().lower())
    return bool(seen) and seen <= _PIVOT_ROW_ROLE_VALUES


def detail_rows_only(rows: list[Row]) -> list[Row]:
    """Drop pivot scaffolding a flat widget never asked to show.

    A pivot legitimately renders `row_role` and its aggregate rows, because it
    has the grouping structure to hang them off. A flat table does not: left in,
    the aggregates read as detail rows with a missing dimension — checkpoint 4
    shipped a funnel table whose subtotal rows showed `—` for the site — and a
    reader summing the column gets double.

    Applied here rather than only where the fallback table is built, because the
    build and every later refresh have to agree. Dropping the rows at build time
    alone would mean the first refresh silently put them back, and `build ==
    reload` would stop holding after exactly one refresh.

    Nothing is dropped when the result is nothing but aggregates: the rule is
    "do not present the mechanism as data", not "prefer a blank tile".
    """
    if not row_role_is_pivot_scaffolding(rows):
        return rows
    detail = [row for row in rows if row.get(ROW_ROLE_KEY) not in AGGREGATE_ROW_ROLES]
    return detail or rows


_registry = WidgetRegistry()

_PIVOT_ROW_ROLES = ("detail", "subtotal", "total")


def project(
    spec: dict[str, object] | BaseWidgetSpec,
    rows: list[Row],
    *,
    comparison_rows: list[Row] | None = None,
) -> dict[str, object]:
    """Rebuild `spec` from `rows`, reading every value by its declared key.

    A binding key names a *column*. Which result that column is read from is
    normally the same one — the agent asked for both periods at once, so the
    baseline sits beside the value. When the baseline was a second query
    instead, its rows come in as `comparison_rows` and the `baseline_key` is
    read from those. The two results routinely use the *same* column name
    (`SELECT count(*) AS ftds` over two months), so they cannot be flattened
    into one row: the primary would simply overwrite the baseline and every
    delta would silently become zero.

    Returns a fresh, validated spec dict. Raises `PinResultEmptyError` when a
    data-bearing widget got no rows, `UnboundWidgetError` when the spec declares
    no bindings to read, and `PinDataShapeMismatchError` when a declared key
    names a column the result does not have.
    """
    parsed = spec if isinstance(spec, BaseWidgetSpec) else parse_widget_spec(spec)

    if isinstance(parsed, ProseWidgetSpec | SectionHeadingWidgetSpec):
        # No result values, so nothing to re-read. Returned as authored.
        return cast(dict[str, object], parsed.model_dump(exclude_unset=True))

    if not rows:
        raise PinResultEmptyError("The saved query returned no rows.")

    raw = cast(dict[str, object], parsed.model_dump(exclude_unset=True))
    filled = fill_missing_formats(raw, rows)
    if filled is not raw:
        parsed = parse_widget_spec(filled)

    if isinstance(parsed, SingleNumberWidgetSpec):
        candidate = _project_single_number(parsed, rows, comparison_rows)
    elif isinstance(parsed, TimeTrendWidgetSpec):
        candidate = _project_time_trend(parsed, rows, comparison_rows)
    elif isinstance(parsed, RankedBreakdownWidgetSpec):
        candidate = _project_ranked_breakdown(parsed, rows)
    elif isinstance(parsed, TabularWidgetSpec):
        candidate = _project_tabular(parsed, rows)
    elif isinstance(parsed, PivotTableWidgetSpec):
        candidate = _project_pivot_table(parsed, rows)
    else:
        raise PinDataShapeMismatchError("Unsupported widget spec.")

    try:
        dumped = cast(
            dict[str, object],
            _registry.parse(candidate).model_dump(exclude_unset=True),
        )
    except WidgetSpecError as exc:
        raise PinDataShapeMismatchError(str(exc)) from exc
    return _omit_null_comparison(dumped)


def _omit_null_comparison(spec: dict[str, object]) -> dict[str, object]:
    """A missing comparison is not a vs/yoy widget, nor a null caption a caption.

    Pydantic defaults ``comparison`` to None. Dumping that stored
    ``"comparison": null`` and made a replaceable KPI look painted with a
    period delta. Pivot ``group: None`` on total rows is a real value and
    must not be swept by a global ``exclude_none``. A ``caption`` that is None
    or blank is dropped the same way: it is optional text, never a value.
    """
    omitted = dict(spec)
    if omitted.get("comparison") is None:
        omitted.pop("comparison", None)
    caption = omitted.get("caption")
    if "caption" in omitted and not (isinstance(caption, str) and caption.strip()):
        omitted.pop("caption")
    note = omitted.get("note")
    if "note" in omitted and not (isinstance(note, str) and note.strip()):
        omitted.pop("note")
    return omitted


def parse_widget_spec(spec: dict[str, object]) -> BaseWidgetSpec:
    """Validate a stored spec into its typed form, as a projection failure.

    A caller deciding what a spec *can* do — whether it has a comparison view,
    say — needs the typed spec without any rows to read, and it must fail the
    same way a bad projection does rather than raising a second error taxonomy.
    """
    try:
        return _registry.parse(strip_forbidden_widget_fields(spec))
    except WidgetSpecError as exc:
        raise PinDataShapeMismatchError(str(exc)) from exc


# --------------------------------------------------------------------------
# Per-widget readers. Each one only ever looks up a declared key.
# --------------------------------------------------------------------------


def _project_single_number(
    spec: SingleNumberWidgetSpec,
    rows: list[Row],
    comparison_rows: list[Row] | None = None,
) -> dict[str, object]:
    value_key = _required_binding(spec, "value_key", spec.value_key)
    row = _addressed_row(
        spec,
        rows,
        spec.row_value,
        "value",
        measure_key=value_key,
        displayed=spec.value,
    )
    raw = _read(row, value_key, spec.widget)

    candidate = spec.model_dump(exclude_unset=True)
    candidate["value"] = (
        "Missing"
        if spec.source_values and raw is None
        else _render_measure(raw, spec.format, spec.value)
    )

    if spec.comparison is not None:
        baseline_key = _required_binding(
            spec, "comparison.baseline_key", spec.comparison.baseline_key
        )
        baseline_row = _baseline_row(spec, rows, comparison_rows, primary_row=row)
        baseline = _read(baseline_row, baseline_key, spec.widget)
        primary = _to_decimal(raw)
        baseline_number = _to_decimal(baseline)
        if primary is None:
            raise PinDataShapeMismatchError(
                "A KPI comparison needs two numbers: "
                f"{value_key!r} and {baseline_key!r} did not both resolve to one."
            )
        if baseline_number is None:
            # The headline number is on the result; the prior period is not.
            # That is a missing pill, not a missing KPI. Raising here is what
            # turned CPA/Clicks/FTDs into one-row tables after the date chip
            # injected the current window over an in-query prior FILTER.
            candidate.pop("comparison", None)
            return cast(dict[str, object], candidate)
        comparison = cast(dict[str, object], candidate["comparison"])
        comparison["delta"] = _render_delta(
            primary, baseline_number, spec.comparison.delta, spec.format
        )
        comparison["direction"] = "down" if primary < baseline_number else "up"
        comparison["baseline"] = _baseline_value(baseline_number)
    if spec.cards:
        # The strip: each later card reads its own columns from the same row.
        candidate["cards"] = [
            _project_card(spec, card, dumped, row)
            for card, dumped in zip(spec.cards, candidate["cards"], strict=True)
        ]
    return cast(dict[str, object], candidate)


def _project_card(
    spec: SingleNumberWidgetSpec,
    card: SingleNumberCardSpec,
    dumped: dict[str, object],
    row: Row,
) -> dict[str, object]:
    """One strip card, filled exactly as the headline card is."""
    raw = _read(row, card.value_key, spec.widget)
    entry = dict(dumped)
    entry["value"] = _render_measure(raw, card.format, card.value)
    if card.comparison is None:
        return entry
    baseline_key = card.comparison.baseline_key
    primary = _to_decimal(raw)
    baseline_number = _to_decimal(_read(row, baseline_key, spec.widget))
    if primary is None:
        raise PinDataShapeMismatchError(
            "A KPI comparison needs two numbers: "
            f"{card.value_key!r} and {baseline_key!r} did not both resolve to one."
        )
    if baseline_number is None:
        entry.pop("comparison", None)
        return entry
    comparison = dict(cast(dict[str, object], entry["comparison"]))
    comparison["delta"] = _render_delta(
        primary, baseline_number, card.comparison.delta, card.format
    )
    comparison["direction"] = "down" if primary < baseline_number else "up"
    comparison["baseline"] = _baseline_value(baseline_number)
    entry["comparison"] = comparison
    return entry


def _baseline_value(number: Decimal) -> int | float:
    """The compared value as a JSON number: whole values stay whole."""
    if number == number.to_integral_value():
        return int(number)
    return float(number)


def kpi_numeric(
    spec: SingleNumberWidgetSpec,
    rows: list[Row],
    *,
    row_value: str | None,
) -> Decimal:
    """The KPI's own number, read by its declared column and row address.

    Public because a runtime comparison needs the *number*, and the projected
    spec only carries the *rendering*. The dashboard's compare-to control used
    to recover its operands by `float()`-ing the display string, which is why a
    correct `0.41%` could not be compared at all while a broken `0` compared
    fine. A binding is resolved here or nowhere.

    `row_value` is the address to read: a KPI over a grouped result passes its
    own `spec.row_value`, and a baseline drawn from a second query passes `None`
    — that result is a different period, so the primary's row label is not in it
    and the single row it returned is the answer (the same rule `_baseline_row`
    already applies).
    """
    value_key = _required_binding(spec, "value_key", spec.value_key)
    row = _addressed_row(
        spec,
        rows,
        row_value,
        "value",
        measure_key=value_key,
        displayed=spec.value,
    )
    raw = _read(row, value_key, spec.widget)
    number = _to_decimal(raw)
    if number is None:
        raise PinDataShapeMismatchError(
            f"This KPI's {value_key!r} did not resolve to a number, so there is "
            "nothing to compare."
        )
    return number


def _baseline_row(
    spec: SingleNumberWidgetSpec,
    rows: list[Row],
    comparison_rows: list[Row] | None,
    *,
    primary_row: Row,
) -> Row:
    """The row the baseline is read from.

    Three shapes, all of them real: beside the value in the same row, in a
    *different row* of the same grouped result, or in a second query's result.
    """
    assert spec.comparison is not None
    if comparison_rows is not None:
        if not comparison_rows:
            # A baseline period with no data is a missing *pill*, not an empty
            # tile: the value still has its rows, so this degrades the
            # comparison rather than reporting the whole pin as empty.
            raise PinDataShapeMismatchError(
                "The comparison query returned no rows, so there is no baseline "
                "to compare against."
            )
        return _addressed_row(spec, comparison_rows, None, "comparison baseline")
    if spec.comparison.baseline_row_value is not None:
        return _addressed_row(
            spec, rows, spec.comparison.baseline_row_value, "comparison baseline"
        )
    # Side-by-side: current and prior are two columns on the row that is
    # already the shown number. A 2-row LIMIT 2 of the same measure is the
    # other period sitting in the other row — not a missing row_key.
    if (
        spec.comparison.baseline_key is not None
        and spec.comparison.baseline_key != spec.value_key
    ):
        return primary_row
    if len(rows) == 2:
        other = next((row for row in rows if row is not primary_row), None)
        if other is not None:
            return other
    return _addressed_row(
        spec, rows, spec.comparison.baseline_row_value, "comparison baseline"
    )


def _addressed_row(
    spec: SingleNumberWidgetSpec,
    rows: list[Row],
    row_value: str | None,
    slot: str,
    *,
    measure_key: str | None = None,
    displayed: str | None = None,
) -> Row:
    """The one row a KPI's `slot` reads, by its declared address.

    A KPI is one number, so exactly one row has to be identifiable. A declared
    address always decides, even against a single row — a lone April row is not
    the May the spec asked for, and accepting it would put April's number under
    a tile that says May. Only an *unaddressed* KPI may take the only row there
    is. Taking row 0 of a wider result is how "May: 87" comes back as April's
    94; matching the number already on screen is not that guess.
    """
    if not rows:
        raise PinResultEmptyError("The saved query returned no rows.")
    if spec.row_key is None or row_value is None:
        if len(rows) == 1:
            return rows[0]
        matched = _unique_displayed_row(
            spec, rows, measure_key=measure_key, displayed=displayed
        )
        if matched is not None:
            return matched
        raise PinDataShapeMismatchError(
            f"This KPI's {slot} comes from a result with {len(rows)} rows and the "
            "spec does not say which one. It needs row_key plus the row value "
            "identifying the row it reads."
        )
    matches = [
        row
        for row in rows
        if _display(_read(row, spec.row_key, spec.widget)) == row_value
    ]
    if not matches:
        available = ", ".join(
            dict.fromkeys(_display(row.get(spec.row_key)) for row in rows)
        )
        raise PinDataShapeMismatchError(
            f"This KPI's {slot} reads the row where {spec.row_key!r} is "
            f"{row_value!r}, which the result no longer has. It returned: "
            f"{available}."
        )
    if len(matches) > 1:
        raise PinDataShapeMismatchError(
            f"This KPI's {slot} reads the row where {spec.row_key!r} is "
            f"{row_value!r}, but the result has {len(matches)} such rows."
        )
    return matches[0]


def _unique_displayed_row(
    spec: SingleNumberWidgetSpec,
    rows: list[Row],
    *,
    measure_key: str | None,
    displayed: str | None,
) -> Row | None:
    """The one row whose measure still renders as the number on screen.

    Not row 0. Two rows that render the same, or none that do, stay unaddressed.
    """
    if measure_key is None or displayed is None:
        return None
    matches: list[Row] = []
    for row in rows:
        if measure_key not in row:
            continue
        if _render_measure(row[measure_key], spec.format, displayed) == displayed:
            matches.append(row)
    if len(matches) != 1:
        return None
    return matches[0]


_DELTA_NUMBER = re.compile(
    r"(?P<measure>"
    r"(?P<sign>[+\-\u2212\u2013\u2014])?\s*"
    r"(?P<currency>[$\u20ac\u00a3])?"
    r"(?P<digits>\d[\d,]*(?:\.(?P<decimals>\d+))?)"
    r"(?P<suffix>[KkMmBb])?"
    r"(?:\s*(?P<percent>%))?"
    r")"
    r"(?P<points>\s*(?:points|pts?|[pP]{2})\b)?"
)


def _render_delta(
    primary: Decimal, baseline: Decimal, displayed: str, fmt: str | None
) -> str:
    """Recompute the pill the way the frozen one was written.

    The pill is a *derived* number, so replaying the frozen string would show
    last month's movement forever. What the string is good for is saying how the
    agent chose to *write* the movement. Each authored measure is parsed in full
    (including a K/M/B scale) and re-rendered through the shared formatter; only
    separators between measures are retained. That is what lets "–7 (–7.4%)"
    come back as "+26 (+27.7%)" instead of collapsing to one of its two halves.

    Each number is read one of two ways, and the KPI's own unit decides which: a
    percent-formatted KPI (a conversion rate) differs from its baseline by
    *percentage points* (`pts` / `pp` / `points`). A `%` on a count KPI is a
    *relative* change. A `%` sitting next to a points unit — the live
    ``+0.10 pts (+35.7%)`` pill — is also relative: treating it as a second
    copy of the point gap rewrote 35.7% as 0.10% and Keep refused a number
    the reader had already seen. A lone `%` on a percent KPI stays points,
    which is how ``+0.08%`` was authored before `pp`.
    """
    change = primary - baseline
    relative: Decimal | None = None
    if baseline != 0:
        relative = change / baseline
    template_has_points = any(
        match.group("points") for match in _DELTA_NUMBER.finditer(displayed)
    )

    def render(match: re.Match[str]) -> str:
        percent = match.group("percent") is not None
        points = match.group("points")
        parsed_authored = parse_measure(
            match.group("measure"), "percent" if percent else None
        )
        if parsed_authored is None:
            return match.group(0)

        decimals = len(match.group("decimals") or "")
        as_relative = percent and (fmt != "percent" or template_has_points)
        if points:
            magnitude = change * 100
            body = f"{_rounded(abs(magnitude), decimals):,.{decimals}f}{points}"
        elif as_relative:
            if relative is None:
                raise PinDataShapeMismatchError(
                    "This KPI shows a percentage change against a baseline of "
                    "zero, which has no defined value."
                )
            magnitude = relative * 100
            rounded = _rounded(abs(magnitude), decimals) / 100
            body = format_numeric(rounded, "percent")
        elif percent:
            # The KPI is already a percentage, so the gap is in points and the
            # stored value is a fraction.
            magnitude = change * 100
            rounded = _rounded(abs(magnitude), decimals) / 100
            body = format_numeric(rounded, "percent")
        else:
            magnitude = change
            if match.group("suffix"):
                body = format_numeric(abs(magnitude), "compact")
                if match.group("currency"):
                    body = f"{match.group('currency')}{body}"
            elif match.group("currency"):
                body = format_numeric(_rounded(abs(magnitude), decimals), "currency")
                currency = match.group("currency")
                if currency != "$":
                    body = f"{currency}{body.removeprefix('$')}"
            else:
                body = format_numeric(_rounded(abs(magnitude), decimals), None)

        sign = match.group("sign")
        if sign is None:
            # Direction carries the sign for the pill as a whole; a number only
            # repeats it when the agent wrote it that way.
            return body
        if magnitude >= 0:
            return f"+{body}"
        # An unchanged pill has to re-render *identically*, and agents write
        # their minus as an en dash as often as a hyphen, so the glyph is
        # reproduced rather than normalised.
        return f"{sign if sign != '+' else '-'}{body}"

    rendered, substitutions = _DELTA_NUMBER.subn(render, displayed)
    if substitutions == 0:
        # A pill with no number in it ("flat", "no change") is a label, not a
        # measurement, and is left exactly as authored.
        return displayed
    return rendered


def _rounded(value: Decimal, decimals: int) -> Decimal:
    """Round a derived delta to the precision the authored pill selected."""
    return value.quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP)


def _project_time_trend(
    spec: TimeTrendWidgetSpec,
    rows: list[Row],
    comparison_rows: list[Row] | None = None,
) -> dict[str, object]:
    if spec.pivot is not None:
        return _project_pivoted_time_trend(spec, rows)
    x_key = _required_binding(spec, "x_key", spec.x_key)
    is_list = isinstance(spec.series, list)
    series_list = spec.series if isinstance(spec.series, list) else [spec.series]

    value_keys: list[str] = []
    for index, series in enumerate(series_list):
        slot = f"series[{index}].value_key" if is_list else "series.value_key"
        value_keys.append(_required_binding(spec, slot, series.value_key))

    # Authored x ("May 28") is the display the agent chose. `_display` of a
    # date column is ISO (`2026-05-28`); rewriting the axis to that spelling
    # is a presentation edit, not a new reading, and Keep then refused it.
    authored_x: list[tuple[str, object]] = [
        (point.x, point.y) for point in series_list[0].points
    ]
    used_x: set[int] = set()
    match_x_by_value = not spec.source_values and len(authored_x) == len(rows)
    points_by_series: list[list[dict[str, object]]] = [[] for _ in series_list]
    for row in rows:
        raw_x = _axis_text(_read(row, x_key, spec.widget), spec.source_values)
        if len(series_list) > 1:
            raw_y_values = [_read(row, vk, spec.widget) for vk in value_keys]
            if all(v is None for v in raw_y_values):
                continue
            # A series with no value on this row keeps the row's x with a null
            # y: two periods' columns are each empty on the other's weeks, and
            # the renderer lines each series up from its own points.
            y_values = [
                None
                if v is None
                else _require_numeric(
                    v,
                    f"Time-trend series values must be numeric: {value_keys[i]!r}.",
                )
                for i, v in enumerate(raw_y_values)
            ]
            x_value = _authored_display(
                raw_x,
                y_values[0],
                authored_x,
                used_x,
                allow_value_match=match_x_by_value,
            )
            for index, y in enumerate(y_values):
                points_by_series[index].append({"x": x_value, "y": y})
        else:
            raw_y = _read(row, value_keys[0], spec.widget)
            if raw_y is None:
                if spec.source_values:
                    points_by_series[0].append({"x": raw_x, "y": None})
                continue
            first_y = _require_numeric(
                raw_y,
                f"Time-trend series values must be numeric: {value_keys[0]!r}.",
            )
            x_value = _authored_display(
                raw_x, first_y, authored_x, used_x, allow_value_match=match_x_by_value
            )
            points_by_series[0].append({"x": x_value, "y": first_y})

    for index, points in enumerate(points_by_series):
        if not (spec.source_values and points) and all(
            point["y"] is None for point in points
        ):
            slot = f"series[{index}]" if is_list else "series"
            raise PinResultEmptyError(
                f"Time-trend {slot} has no valid points for value key "
                f"{value_keys[index]!r}."
            )

    candidate = spec.model_dump(exclude_unset=True)
    if isinstance(candidate["series"], list):
        for index, series_entry in enumerate(
            cast(list[dict[str, object]], candidate["series"])
        ):
            series_entry["points"] = points_by_series[index]
    else:
        cast(dict[str, object], candidate["series"])["points"] = points_by_series[0]

    if spec.comparison is not None:
        baseline_key = _required_binding(
            spec, "comparison.baseline_key", spec.comparison.baseline_key
        )
        comparison = cast(dict[str, object], candidate["comparison"])
        # A ghost series read from its own query keeps that query's x values,
        # so a shorter or offset baseline period stays honest rather than being
        # stretched over the primary's axis.
        baseline_rows = rows if comparison_rows is None else comparison_rows
        authored_cmp: list[tuple[str, object]] = [
            (point.x, point.y) for point in spec.comparison.points
        ]
        used_cmp: set[int] = set()
        match_cmp_by_value = len(authored_cmp) == len(baseline_rows)
        cmp_points: list[dict[str, object]] = []
        for row in baseline_rows:
            raw_x = _axis_text(_read(row, x_key, spec.widget), spec.source_values)
            raw_y = _read(row, baseline_key, spec.widget)
            if raw_y is None:
                continue
            y = _require_numeric(
                raw_y,
                f"Time-trend comparison values must be numeric: {baseline_key!r}.",
            )
            cmp_points.append(
                {
                    "x": _authored_display(
                        raw_x,
                        y,
                        authored_cmp,
                        used_cmp,
                        allow_value_match=match_cmp_by_value,
                    ),
                    "y": y,
                }
            )
        if not cmp_points:
            raise PinResultEmptyError(
                f"Time-trend comparison has no valid points for baseline key "
                f"{baseline_key!r}."
            )
        comparison["points"] = cmp_points
    # Whether these lines can share one scale is a property of the values just
    # projected, so it is decided here rather than carried over from whatever the
    # spec was built against. Every stage that rebuilds a pin — refresh, a filter
    # change, a compare — then reaches the same verdict the build did.
    candidate = fill_missing_chart_formats(cast(dict[str, object], candidate), rows)
    return trend_scaled_to_peaks(candidate)


def _project_pivoted_time_trend(
    spec: TimeTrendWidgetSpec, rows: list[Row]
) -> dict[str, object]:
    """One line per group value of long-format rows, re-derived from `rows`.

    The groups are read fresh every time: the top lines by total are pivoted
    into wide rows and projected exactly as a multi-series trend is, so a
    filter or period change that brings new groups draws those groups.
    """
    pivot = spec.pivot
    assert pivot is not None  # narrowed by the caller
    x_key = _required_binding(spec, "x_key", spec.x_key)
    for key in (x_key, pivot.group_key, pivot.value_key):
        if rows:
            _read(rows[0], key, spec.widget)

    wide_rows, names, total = pivot_long_rows(
        rows, x_key, pivot.group_key, pivot.value_key, PIVOT_MAX_LINES
    )
    if not names:
        raise PinResultEmptyError("The saved query returned no rows.")

    wide_x = _display(wide_rows[0][x_key])
    stored = spec.model_dump(exclude_unset=True)
    for field in ("pivot", "caption", "series", "comparison"):
        stored.pop(field, None)
    stored["series"] = [
        {"name": name, "value_key": name, "points": [{"x": wide_x, "y": 0}]}
        for name in names
    ]
    if len(names) == 1:
        # One line is already at its own scale; a declared scaling has nothing to do.
        stored["series"] = stored["series"][0]
        stored.pop("series_scaling", None)
    lines = TimeTrendWidgetSpec.model_validate(stored)
    projected = _project_time_trend(lines, wide_rows, None)

    projected["pivot"] = {"group_key": pivot.group_key, "value_key": pivot.value_key}
    caption = without_top_lines_sentence(spec.caption)
    if total > PIVOT_MAX_LINES:
        sentence = top_lines_sentence(PIVOT_MAX_LINES, total)
        caption = f"{caption} {sentence}".strip()
    if caption:
        projected["caption"] = caption
    else:
        projected.pop("caption", None)
    return projected


def _project_ranked_breakdown(
    spec: RankedBreakdownWidgetSpec, rows: list[Row]
) -> dict[str, object]:
    label_key = _required_binding(spec, "label_key", spec.label_key)
    first_series = next(
        (item.series for item in spec.items if item.series is not None), None
    )
    candidate = spec.model_dump(exclude_unset=True)
    authored: list[tuple[str, object]] = [
        (item.label, _item_match_value(item)) for item in spec.items
    ]
    used: set[int] = set()
    match_by_value = not spec.source_values and len(authored) == len(rows)

    if first_series is not None:
        value_keys = [
            _required_binding(spec, f"series[{index}].value_key", series.value_key)
            for index, series in enumerate(first_series)
        ]
        items: list[dict[str, object]] = []
        for row in rows:
            raw_label = _axis_text(
                _read(row, label_key, spec.widget), spec.source_values
            )
            series_values: list[dict[str, object]] = []
            first_value: int | float | None = None
            for index, value_key in enumerate(value_keys):
                value = _require_numeric(
                    _read(row, value_key, spec.widget),
                    f"Ranked-breakdown series values must be numeric: {value_key!r}.",
                )
                if index == 0:
                    first_value = value
                series_values.append(
                    {
                        "name": first_series[index].name,
                        "value": value,
                        "value_key": value_key,
                    }
                )
            assert first_value is not None
            items.append(
                {
                    "label": _authored_display(
                        raw_label,
                        first_value,
                        authored,
                        used,
                        allow_value_match=match_by_value,
                    ),
                    "series": series_values,
                }
            )
        candidate["items"] = items
        return fill_missing_chart_formats(cast(dict[str, object], candidate), rows)

    value_key = _required_binding(spec, "value_key", spec.value_key)
    baseline_key = (
        _required_binding(spec, "comparison.baseline_key", spec.comparison.baseline_key)
        if spec.comparison is not None
        else None
    )
    numeric_detail = spec.detail_format is not None or any(
        item.detail is not None for item in spec.items
    )
    items = []
    for row in rows:
        raw_value = _read(row, value_key, spec.widget)
        raw_label = _axis_text(_read(row, label_key, spec.widget), spec.source_values)
        if raw_value is None and spec.source_values:
            items.append({"label": raw_label, "value": None})
            continue
        value = _require_numeric(
            raw_value, f"Ranked-breakdown values must be numeric: {value_key!r}."
        )
        reused = _reuse_authored(
            raw_label, value, authored, used, allow_value_match=match_by_value
        )
        item: dict[str, object] = {
            "label": reused[1] if reused is not None else raw_label,
            "value": value,
        }
        if reused is not None:
            authored_item = spec.items[reused[0]]
            if authored_item.delta is not None and _same_projected_number(
                authored_item.value, value
            ):
                item["delta"] = authored_item.delta.model_dump()
        if baseline_key is not None:
            baseline = _optional_baseline(_read(row, baseline_key, spec.widget))
            if baseline is not None:
                item["baseline"] = baseline
        if spec.detail_key is not None:
            raw = _read(row, spec.detail_key, spec.widget)
            # Authored text keeps its own punctuation, units and leading zeros.
            # A stored decimal from a numeric column can also arrive as a string.
            if isinstance(raw, str) and not numeric_detail:
                if raw.strip():
                    item["detail_text"] = raw
            elif (detail := _optional_baseline(raw)) is not None:
                item["detail"] = detail
        items.append(item)
    candidate["items"] = items
    if numeric_detail and not any("detail" in item for item in items):
        # Clear empty numeric decoration as before. Keep a text column bound
        # through a period with no labels so it can appear again on refresh.
        candidate.pop("detail_key", None)
        candidate.pop("detail_format", None)
        candidate.pop("detail_signed", None)
    if baseline_key is not None and not any("baseline" in item for item in items):
        # A bar without its reference is still the requested bar: with no
        # baseline on any row there is nothing to compare with, and the build
        # states the gap. Raising here would turn a refresh into a blank tile.
        candidate.pop("comparison", None)
    # `total` stays as authored. Summing the displayed rows invented a
    # different number — `30 total FTDs` became `16` when only the top five
    # bars were on screen.
    return fill_missing_chart_formats(cast(dict[str, object], candidate), rows)


def _optional_baseline(value: object) -> int | float | None:
    """A comparison value, or ``None`` when the row has none to draw."""
    if value is None:
        return None
    try:
        return _require_numeric(value, "A baseline must be numeric.")
    except PinDataShapeMismatchError:
        return None


def _project_tabular(spec: TabularWidgetSpec, rows: list[Row]) -> dict[str, object]:
    # The spec's columns are a projection over the result, not a mirror of it
    # (ADR 0007 / 0009): synthesis drops hidden helper columns and reorders by
    # the tile's required aliases, so the result legitimately carries extras in
    # a different order. Select by key, tolerate the rest, fail only on absence.
    scaffolding = not spec.source_values and row_role_is_pivot_scaffolding(rows)
    if not spec.source_values:
        rows = detail_rows_only(rows)
    # A degraded pivot persisted `row_role` as one of its own columns, so the
    # rows alone are not enough — dropping the aggregate rows while keeping the
    # column leaves a header the reader has to ignore. Both go, and only for a
    # result whose values prove the column is the pivot's marker.
    columns = [
        column
        for column in spec.columns
        if not (scaffolding and column.key == ROW_ROLE_KEY)
    ] or list(spec.columns)
    normalized_rows: list[dict[str, object]] = []
    for row in rows:
        missing = [column.key for column in columns if column.key not in row]
        if missing:
            raise PinDataShapeMismatchError(
                f"Tabular result is missing expected {plural('column', len(missing))}: "
                + ", ".join(missing)
                + "."
            )
        normalized_row: dict[str, object] = {}
        for column in columns:
            value = row[column.key]
            if value is None:
                normalized_row[column.key] = None
            elif column.type == "number":
                normalized_row[column.key] = _require_numeric(
                    value, f"Tabular number columns must be numeric: {column.key!r}."
                )
            elif spec.source_values:
                normalized_row[column.key] = _source_text(value)
            else:
                # A string-typed measure column is still a measure. Rendering
                # the warehouse int through str() painted "128303".
                plain = coerce_plain_number(value)
                normalized_row[column.key] = plain if plain is not None else str(value)
        normalized_rows.append(normalized_row)

    candidate = spec.model_dump(exclude_unset=True)
    candidate["rows"] = normalized_rows
    if spec.source_values:
        return cast(dict[str, object], candidate)
    kept = {column.key for column in columns}
    candidate["columns"] = _retype_numeric_string_columns(
        [
            column
            for column in candidate["columns"]
            if not isinstance(column, dict) or column.get("key") in kept
        ],
        normalized_rows,
    )
    return fill_missing_table_formats(
        cast(dict[str, object], candidate), normalized_rows
    )


def _project_pivot_table(
    spec: PivotTableWidgetSpec, rows: list[Row]
) -> dict[str, object]:
    """Rebuild pivot rows from flat result rows.

    Pivot aggregation lives in SQL (ADR 0003): each row already carries
    `row_role`, the group column and every spec column. This only reshapes.
    """
    column_keys = [column.key for column in spec.columns]
    remapped_rows: list[dict[str, object]] = []
    for row in rows:
        required_keys = ("row_role", spec.group_key, *column_keys)
        if any(key not in row for key in required_keys):
            raise PinDataShapeMismatchError(
                "Pivot-table rows must include row_role, the group column, "
                "and every frozen column key."
            )
        row_role = row["row_role"]
        if row_role not in _PIVOT_ROW_ROLES:
            raise PinDataShapeMismatchError(
                "Pivot-table row_role must be detail, subtotal, or total."
            )

        group: str | None
        if row_role == "total":
            group = None
        else:
            group_value = row[spec.group_key]
            if group_value is None:
                raise PinDataShapeMismatchError(
                    "Pivot-table detail and subtotal rows require a group value."
                )
            group = str(group_value)

        cells: dict[str, object] = {}
        for column in spec.columns:
            value = row[column.key]
            if value is None:
                cells[column.key] = None
            elif column.format == "string":
                plain = coerce_plain_number(value)
                cells[column.key] = plain if plain is not None else str(value)
            else:
                cells[column.key] = _require_numeric(
                    value,
                    f"Pivot-table numeric columns must be numeric: {column.key!r}.",
                )
        remapped_rows.append({"row_role": row_role, "group": group, "cells": cells})

    candidate = spec.model_dump(exclude_unset=True)
    candidate["rows"] = remapped_rows
    return fill_missing_table_formats(cast(dict[str, object], candidate), rows)


# --------------------------------------------------------------------------
# Reading helpers. `_read` and `_required_binding` are the whole contract.
# --------------------------------------------------------------------------


def _item_match_value(item: RankedBreakdownItemSpec) -> object:
    if item.value is not None:
        return item.value
    if item.series:
        return item.series[0].value
    return None


def _authored_display(
    raw_label: str,
    value: object,
    authored: list[tuple[str, object]],
    used: set[int],
    *,
    allow_value_match: bool,
) -> str:
    """The agent's label/x when this row is one they already named, else raw."""
    reused = _reuse_authored(
        raw_label, value, authored, used, allow_value_match=allow_value_match
    )
    return reused[1] if reused is not None else raw_label


def _reuse_authored(
    raw_label: str,
    value: object,
    authored: list[tuple[str, object]],
    used: set[int],
    *,
    allow_value_match: bool,
) -> tuple[int, str] | None:
    """Match a result row to an unused authored item without guessing spelling.

    Exact display match first (the warehouse already used the agent's words).
    A unique numeric match is the same row under a different spelling —
    `North America` vs `north-america`, `May 28` vs `2026-05-28` — but only
    when the result has the same number of rows as the agent named. A two-point
    seed vs one filtered row coincidentally sharing `y=1` is not that: the
    axis must read the result's date, not `Seed 1`.
    """
    for index, (label, _) in enumerate(authored):
        if index in used:
            continue
        if label == raw_label:
            used.add(index)
            return index, label
    if not allow_value_match:
        return None
    matches = [
        index
        for index, (_, authored_value) in enumerate(authored)
        if index not in used and _same_projected_number(authored_value, value)
    ]
    if len(matches) != 1:
        return None
    index = matches[0]
    used.add(index)
    return index, authored[index][0]


def _same_projected_number(left: object, right: object) -> bool:
    if left == right:
        return True
    parsed_left = _to_decimal(left)
    parsed_right = _to_decimal(right)
    return parsed_left is not None and parsed_left == parsed_right


def _required_binding(spec: BaseWidgetSpec, slot: str, key: str | None) -> str:
    if key is None:
        declared = sorted(spec.binding_slots())
        raise UnboundWidgetError(
            f"This {spec.widget} does not say which result column {slot} reads, "
            "so it cannot be rebuilt from fresh rows. It needs: "
            + ", ".join(declared)
            + "."
        )
    return key


def _read(row: Row, key: str, widget: str) -> object:
    if key not in row:
        available = ", ".join(sorted(k for k in row if k != "row_role"))
        raise PinDataShapeMismatchError(
            f"This {widget} reads {key!r}, which the result does not have. "
            f"It returned: {available}."
        )
    return row[key]


def _render_measure(value: object, fmt: str | None, displayed: str | None) -> str:
    """Write a scalar the way the widget declared it should be written.

    `format` is the agent's declaration and outranks the frozen display string,
    which only exists as a fallback for widgets authored before v4 — after a
    refresh recomputes the number there is no string left to infer from.

    The declared format decides units (currency vs plain vs percent); it does
    not decide compactness. A refresh must reproduce the AUTHORED display's
    own choice of full-precision vs K/M/B compact notation — a KPI written as
    ``$4.94M`` has to refresh to ``$4.94M``, not silently expand to
    ``$4,942,150.43`` just because `format_measure`'s own default for
    "currency" is full precision. `displayed` is what decides which of the two
    this render reproduces.
    """
    if isinstance(value, date):
        if fmt is not None or (
            displayed is not None and _looks_numeric_display(displayed)
        ):
            raise PinDataShapeMismatchError(
                "Single-number value resolved to a date/time — the tile's SQL does "
                "not match its widget. The value column must be a number or label."
            )
        return _display(value)
    resolved = fmt if fmt is not None else infer_format_from_display(displayed or "")
    if displayed is not None and display_is_compact(displayed):
        as_decimal = _to_decimal(value)
        if as_decimal is not None:
            return format_compact_measure(as_decimal, resolved)
    return format_measure(value, resolved)


def _retype_numeric_string_columns(
    columns: list[object], rows: list[dict[str, object]]
) -> list[object]:
    """Promote a string column to number when every cell is a measure.

    Tiles frozen before result-shaped synthesis carry type=string even when the
    SQL is SUM(clicks). After projection the cells are numbers again; keeping
    the column typed as a measure is what right-aligns it and formats it.
    """
    promoted: list[object] = []
    for column in columns:
        if not isinstance(column, dict) or column.get("type") == "number":
            promoted.append(column)
            continue
        key = column.get("key")
        if not isinstance(key, str):
            promoted.append(column)
            continue
        non_null = [row.get(key) for row in rows if row.get(key) is not None]
        if non_null and all(
            isinstance(value, (int, float)) and not isinstance(value, bool)
            for value in non_null
        ):
            updated = dict(column)
            updated["type"] = "number"
            if updated.get("format") is None:
                updated["format"] = "number"
            promoted.append(updated)
        else:
            promoted.append(column)
    return promoted


def _source_text(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _axis_text(value: object, source_values: bool | None) -> str:
    if not source_values:
        return _display(value)
    return category_label(None if value is None else _source_text(value))


def _display(value: object) -> str:
    """How a result cell is written into a widget's label or axis slot."""
    if value is None:
        return ""
    if isinstance(value, Decimal):
        return str(value)
    return str(value)


def _looks_numeric_display(value: str) -> bool:
    stripped = value.strip().replace(",", "").replace("$", "").replace("%", "")
    if stripped[:1] in "+-\u2212\u2013\u2014":
        stripped = stripped[1:]
    return _to_decimal(stripped.strip()) is not None


def _to_decimal(value: object) -> Decimal | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value if value.is_finite() else None
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        try:
            candidate = Decimal(str(value))
        except (ArithmeticError, ValueError):
            return None
        return candidate if candidate.is_finite() else None
    if isinstance(value, str):
        return parse_measure(value)
    return None


def _require_numeric(value: object, message: str) -> int | float:
    if type(value) is int:
        return value
    if type(value) is float:
        if not math.isfinite(value):
            raise PinDataShapeMismatchError(message)
        return value
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise PinDataShapeMismatchError(message)
        if value == value.to_integral_value():
            return int(value)
        normalized = float(value)
        if not math.isfinite(normalized):
            raise PinDataShapeMismatchError(message)
        return normalized
    if isinstance(value, str):
        parsed = parse_measure(value)
        if parsed is not None:
            if parsed == parsed.to_integral_value():
                return int(parsed)
            normalized = float(parsed)
            if math.isfinite(normalized):
                return normalized
    raise PinDataShapeMismatchError(message)
