"""Draw an Answer's chart from the rows of the query the model stands behind.

ADR 0024: the model writes the Answer, EtchBI formats it. The model never
authors a widget spec. It names a **chart request** (``number``, ``line``,
``bar`` or ``table`` plus the result columns to use) and EtchBI builds the spec,
with binding keys, and passes it through ``project()`` so every value is read
from the rows. The same keys let Keep refresh the widget later with no model
call.

Four rules shape the module (AV-4, the faithful builder):

* **A request is drawn as requested.** With a request the result is the
  requested kind, or a table that says why. The shape pick never replaces a
  chart the model asked for.
* **What cannot be drawn is dropped and stated.** An empty comparison, series
  past the cap, a comparison beside several lines: the chart is drawn without
  that part and its ``caption`` says so. A request that cannot be drawn at all
  becomes a table with a caption giving the reason.
* **The shape pick runs only when the model named no chart.**
* **A chart problem never removes the Answer.** Any failure falls back to a
  table of the whole result, then to no widget. Nothing here sends the model
  back or rejects its text.

Captions are presentation text EtchBI writes about what it *drew*, never about
what the data means: EtchBI renders, the model decides.

Pure: no I/O, no database, no model calls.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from backend.widgets.emitted import project_emitted_widget
from backend.widgets.format_resolver import resolve_pivot_column_format
from backend.widgets.pivot import (
    PIVOT_MAX_LINES,
    has_repeated_pairs,
    pivot_long_rows,
    top_lines_sentence,
)
from backend.widgets.requested import (
    column_name,
    column_names,
    compare_names,
    label_names,
    requested_kind,
)

logger = logging.getLogger(__name__)

type Row = dict[str, object]
type Spec = dict[str, object]

#: A ranked breakdown past this many rows stops being a readable chart, so a
#: result picked by shape (no request) becomes a table instead. An explicit
#: ``bar`` request is honoured at any size.
SHAPE_RANKED_MAX_ROWS = 25
#: The catalog's series cap for a trend (and the cap on grouped bars).
MAX_SERIES = 5

_ISO_DATE_PREFIX_LENGTH = 10
#: Compare columns whose name says nothing about the period they hold.
_GENERIC_COMPARE_NAMES = frozenset(
    {"compare", "comparison", "baseline", "previous", "prior", "reference"}
)

#: How a request may say its numbers read (``y_format``, ``detail_format``).
REQUEST_FORMATS = frozenset({"number", "currency", "percent", "points"})

_KIND_LABELS = {"number": "single number", "line": "line chart", "bar": "bar chart"}


def widget_from_result(
    rows: Sequence[Mapping[str, object]] | None,
    chart: Mapping[str, Any] | None = None,
    title: str | None = None,
) -> Spec | None:
    """The widget spec for ``rows``, or ``None`` when there is nothing to draw.

    ``chart`` is the model's optional request::

        {"type": "number" | "line" | "bar" | "table",
         "x": "column", "y": ["column", ...],
         "compare": "column" | ["column" | "", ...],
         "compare_label": "July", "detail": "column",
         "labels": ["First-time deposits"],
         "y_format": "percent", "detail_format": "points",
         "detail_sign": true, "note": "Share of 13,152 signups"}

    ``compare`` is one column (the first measure's comparison) or a list with
    one entry per ``y`` (``""`` for a measure with none): a strip of cards
    compares each card its request names. ``compare_label`` is text, not a
    column: what the comparison is, in a word or two. It names every
    comparison on the cards and in the line's legend; with none, the
    comparison column names it. ``labels`` is a list aligned with ``y`` naming
    each measure as the reader should see it (``""`` or ``null`` keeps the
    column's name): it sets a card's label, a line's series name and a bar's
    measure name, as written. ``note`` is the model's own short sentence
    under the chart (what the numbers are, when the title cannot say it); it is
    carried onto the spec as written, never checked or rewritten. ``detail``
    (bar only) names a column shown after each bar's value, such as its change
    or its count.
    ``y_format`` and ``detail_format`` (``number``, ``currency``, ``percent`` or
    ``points``) say how those numbers read and override what the result's
    columns suggest. ``detail_sign`` (true) says the detail is a change, so its
    positive values read with a "+" too.

    ``title`` is the model's short headline, used as the KPI label or the
    chart/table title. No rows (no SQL, or a result that matched nothing) means
    no widget: the Answer's text carries it.

    With a usable request the result is that chart (a part that cannot be
    drawn is dropped and stated in the spec's ``caption``) or a table whose
    caption says why. Only when the model named no chart is one picked from the
    result's shape.
    """
    result = [dict(row) for row in rows or [] if isinstance(row, Mapping)]
    if not result:
        return None
    clean_title = title.strip() if isinstance(title, str) and title.strip() else None

    note = _request_note(chart)
    kind = requested_kind(chart)
    if kind is not None and isinstance(chart, Mapping):
        return _with_note(_requested(result, kind, chart, clean_title), note)

    attempts: list[Callable[[], Spec | None]] = [
        lambda: _shape_pick(result, clean_title),
        lambda: _tabular(result, clean_title),
    ]
    for attempt in attempts:
        spec = _guarded(attempt)
        if spec is not None:
            return _with_note(spec, note)
    return None


def _request_note(chart: object) -> str | None:
    """The model's note as it wrote it (surrounding whitespace aside)."""
    return column_name(chart.get("note")) if isinstance(chart, Mapping) else None


def _with_note(spec: Spec | None, note: str | None) -> Spec | None:
    """The spec carrying the model's ``note``; the text is never altered."""
    if spec is None or note is None:
        return spec
    return {**spec, "note": note}


def _guarded(build: Callable[[], Spec | None]) -> Spec | None:
    try:
        return build()
    except Exception:  # noqa: BLE001 - a chart problem must never lose the Answer
        logger.warning("Chart build failed; trying the next choice", exc_info=True)
        return None


# ---------------------------------------------------------------------------
# The model's request
# ---------------------------------------------------------------------------


class _TableInstead(Exception):  # noqa: N818 - control flow, not an error
    """The request cannot be drawn as asked; ``reason`` says why in plain words."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _requested(
    rows: list[Row], kind: str, chart: Mapping[str, Any], title: str | None
) -> Spec | None:
    """Draw the request, or a table whose caption says why it was not drawn."""
    if kind == "table":
        # A table always shows the whole result; the columns it names add
        # nothing, so they are not required to exist.
        return _guarded(lambda: _tabular(rows, title))
    reason: str
    try:
        built = _build_requested(rows, kind, chart, title)
        if built is not None:
            return built
        reason = (
            f"This result couldn't be drawn as a {_KIND_LABELS[kind]}, "
            "so it is shown as a table."
        )
    except _TableInstead as instead:
        reason = instead.reason
    except Exception:  # noqa: BLE001 - a chart problem must never lose the Answer
        logger.warning("Requested chart failed; showing a table", exc_info=True)
        reason = (
            f"This result couldn't be drawn as a {_KIND_LABELS[kind]}, "
            "so it is shown as a table."
        )
    table = _guarded(lambda: _tabular(rows, title))
    return _with_caption(table, [reason])


def _build_requested(
    rows: list[Row], kind: str, chart: Mapping[str, Any], title: str | None
) -> Spec | None:
    x = column_name(chart.get("x"))
    ys = column_names(chart.get("y"))
    series = column_name(chart.get("series"))
    compares = compare_names(chart.get("compare"), len(ys))
    compare_label = column_name(chart.get("compare_label"))
    labels = label_names(chart.get("labels"), len(ys))
    detail = column_name(chart.get("detail")) if kind == "bar" else None
    y_format = _requested_format(chart.get("y_format"))
    detail_format = _requested_format(chart.get("detail_format"))
    detail_sign = chart.get("detail_sign") is True
    available = set(rows[0])
    gaps: list[str] = []

    # Only the columns this kind reads are required: a number has no x axis.
    required = (
        [*ys] if kind == "number" else [name for name in (x, series, *ys) if name]
    )
    missing = list(dict.fromkeys(name for name in required if name not in available))
    if missing:
        raise _TableInstead(
            f"The chart names {_join_names(missing)}, which this result does not have."
        )
    if kind != "number" and x is None:
        raise _TableInstead(
            "The chart doesn't say which column goes on its x axis, "
            "so this is shown as a table."
        )
    if not ys:
        raise _TableInstead(
            "The chart doesn't say which column to draw, so this is shown as a table."
        )

    for index, compare in enumerate(compares):
        if compare is None:
            continue
        if compare in ys or compare == x:
            compares[index] = None  # the same column again is no comparison
        elif compare not in available:
            gaps.append(f"The comparison column {compare} is not in this result.")
            compares[index] = None

    if detail is not None:
        if detail in ys or detail == x:
            detail = None  # the same column again shows nothing new
        elif detail not in available:
            gaps.append(f"The detail column {detail} is not in this result.")
            detail = None

    if kind == "number":
        if len(ys) > MAX_SERIES:
            gaps.append(f"Showing the first {MAX_SERIES} of {len(ys)} cards.")
            ys = ys[:MAX_SERIES]
        spec = _build_number(
            rows, ys, title, compares, compare_label, gaps, y_format, labels
        )
    else:
        # A line or a bar chart compares its one measure with one column.
        compare = next((name for name in compares if name is not None), None)
        assert x is not None
        if kind == "line" and series is not None and len(ys) == 1:
            # Long-format rows (one row per group and period): one line per group.
            return _pivoted_line(rows, x, series, ys[0], title, y_format, compare, gaps)
        if series is not None and len(ys) <= 1:
            # A group column (long-format rows) cannot be bound to one widget
            # key per series, so one bar chart cannot draw it.
            raise _TableInstead(
                "This result has one row per group and period, which this chart "
                "can't draw, so it is shown as a table."
            )
        if len(ys) > MAX_SERIES:
            noun = "lines" if kind == "line" else "measures"
            gaps.append(f"Showing the first {MAX_SERIES} of {len(ys)} {noun}.")
            ys = ys[:MAX_SERIES]
        if kind == "line" and not _all_distinct(rows, x):
            # A line runs along ordered labels (dates, or "Days 1-7"), but each
            # label can appear once: a repeated one is two points in one place.
            raise _TableInstead(
                f"{_humanize(x)} has repeated values, so a line can't run "
                "along it; this is shown as a table."
            )
        spec = _build_series(
            rows,
            kind,
            x,
            ys,
            title,
            compare,
            compare_label,
            detail,
            gaps,
            y_format,
            detail_format,
            detail_sign,
            labels,
        )
    return _with_caption(spec, gaps)


def _pivoted_line(
    rows: list[Row],
    x: str,
    group: str,
    value: str,
    title: str | None,
    y_format: str | None,
    compare: str | None,
    gaps: list[str],
) -> Spec | None:
    """One line per group value, from long-format rows.

    Repeated x values are expected here (that is the long format), but each
    (x, group) pair may appear once. The lines are the largest groups by total;
    the rest are counted in the caption.
    """
    if has_repeated_pairs(rows, x, group):
        raise _TableInstead(
            f"{_humanize(x)} and {_humanize(group).lower()} repeat together, so "
            "one line per group can't be drawn; this is shown as a table."
        )
    if compare is not None:
        gaps.append("The comparison is not drawn beside several lines.")
    _, names, total = pivot_long_rows(rows, x, group, value, PIVOT_MAX_LINES)
    if total > PIVOT_MAX_LINES:
        gaps.append(top_lines_sentence(PIVOT_MAX_LINES, total))
    spec = _pivoted_time_trend(rows, x, group, value, title, y_format, names)
    return _with_caption(spec, gaps)


def _pivoted_time_trend(
    rows: list[Row],
    x_key: str,
    group_key: str,
    value_key: str,
    title: str | None,
    y_format: str | None,
    names: list[str],
) -> Spec | None:
    """A trend whose lines are re-derived from long rows on every projection."""
    # One placeholder point per line satisfies the catalog; projection reads the
    # real points from the rows, grouped by the pivot.
    placeholder_x = str(rows[0].get(x_key))
    series: list[Spec] = [
        {"name": name, "value_key": name, "points": [{"x": placeholder_x, "y": 0}]}
        for name in names
    ]
    spec: Spec = {
        "widget": "time_trend",
        "version": 1,
        "eyebrow": "Trend",
        "title": title or _default_title([value_key], x_key),
        "x_label": _humanize(x_key),
        "y_label": _humanize(value_key),
        "x_key": x_key,
        "series": series[0] if len(series) == 1 else series,
        "pivot": {"group_key": group_key, "value_key": value_key},
        "y_format": y_format or _format_token(rows, value_key),
    }
    return project_emitted_widget(spec, rows)


def _requested_format(value: object) -> str | None:
    """The unit the model said its numbers read in, when it said one we know."""
    token = value.strip().lower() if isinstance(value, str) else None
    return token if token in REQUEST_FORMATS else None


def _build_number(
    rows: list[Row],
    value_keys: list[str],
    title: str | None,
    compares: Sequence[str | None],
    compare_label: str | None,
    gaps: list[str],
    y_format: str | None = None,
    labels: Sequence[str | None] = (),
) -> Spec | None:
    """A number card, or a strip of them when several measures are named.

    The first measure is the headline card; the rest are drawn beside it from
    the same row. ``compares`` is aligned with the measures: each card is
    compared with the column its request names, if any.
    """
    if len(rows) != 1:
        raise _TableInstead(
            f"This result has {len(rows)} rows, so it is shown as a table "
            "instead of a single number."
        )
    row = rows[0]
    usable: list[str | None] = []
    for index, key in enumerate(value_keys):
        compare = compares[index] if index < len(compares) else None
        if compare is not None and not _is_number(row.get(compare)):
            name = compare_label or _comparison_name(compare)
            gaps.append(
                f"No {name} value to compare with."
                if index == 0
                else f"No {name} value to compare {_humanize(key)} with."
            )
            compare = None
        elif compare is not None and _is_zero(row.get(compare)):
            # Against a zero baseline there is no change to show, so the pill is
            # left out of that card.
            name = compare_label or _comparison_name(compare)
            gaps.append(f"{name} is zero, so no change is shown.")
            compare = None
        usable.append(compare)

    def build(with_compares: Sequence[str | None]) -> Spec | None:
        return _single_number(
            rows,
            value_keys[0],
            title,
            with_compares[0],
            compare_label,
            more=value_keys[1:],
            fmt=y_format,
            more_compares=with_compares[1:],
            labels=labels,
        )

    if not any(usable):
        return build(usable)
    spec = build(usable)
    if spec is None:
        gaps.append("The comparison couldn't be drawn.")
        return build([None] * len(value_keys))
    cards = spec.get("cards")
    card_specs = cards if isinstance(cards, list) else []
    for index, compare in enumerate(usable):
        if compare is None:
            continue
        if index == 0:
            drawn = "comparison" in spec
        else:
            card = card_specs[index - 1] if index - 1 < len(card_specs) else None
            drawn = isinstance(card, Mapping) and "comparison" in card
        if not drawn:
            name = compare_label or _comparison_name(compare)
            gaps.append(f"The comparison with {name} couldn't be drawn.")
    return spec


def _build_series(
    rows: list[Row],
    kind: str,
    x: str,
    ys: list[str],
    title: str | None,
    compare: str | None,
    compare_label: str | None,
    detail: str | None,
    gaps: list[str],
    y_format: str | None = None,
    detail_format: str | None = None,
    detail_sign: bool = False,
    labels: Sequence[str | None] = (),
) -> Spec | None:
    """A trend or a bar chart, with the comparison slot filled when it can be."""
    name = compare_label or (_comparison_name(compare) if compare else "")
    if detail is not None:
        if len(ys) != 1:
            gaps.append("The detail is not drawn beside several measures.")
            detail = None
        elif not _is_numeric_column(rows, detail) and not any(
            isinstance(text := row.get(detail), str) and text.strip() for row in rows
        ):
            gaps.append(f"No {detail} values to show beside the bars.")
            detail = None

    def build(with_compare: str | None) -> Spec | None:
        if kind == "line":
            return _time_trend(
                rows, x, ys, title, with_compare, name, y_format, labels
            )
        return _ranked_breakdown(
            rows,
            x,
            ys,
            title,
            with_compare,
            name,
            detail,
            y_format,
            detail_format,
            detail_sign,
            labels,
        )

    if compare is None:
        return build(None)
    if len(ys) != 1:
        noun = "lines" if kind == "line" else "measures"
        gaps.append(f"The comparison is not drawn beside several {noun}.")
        return build(None)
    if not _is_numeric_column(rows, compare):
        gaps.append(f"No {name} values to compare with.")
        return build(None)
    spec = build(compare)
    if spec is None:
        gaps.append(f"The comparison with {name} couldn't be drawn.")
        return build(None)
    if "comparison" not in spec:
        gaps.append(f"No {name} values to compare with.")
    return spec


def _with_caption(spec: Spec | None, gaps: list[str]) -> Spec | None:
    """The spec with what was not drawn written into its ``caption``."""
    if spec is None or not gaps:
        return spec
    return {**spec, "caption": " ".join(gaps)}


def _join_names(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _comparison_name(compare: str) -> str:
    """What the reference is called: its column, or "Previous period"."""
    if compare.strip().lower() in _GENERIC_COMPARE_NAMES:
        return "Previous period"
    return _humanize(compare)


def _is_number(value: object) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, Decimal):
        return value.is_finite()
    if isinstance(value, float):
        return value == value and value not in (float("inf"), float("-inf"))
    return isinstance(value, int)


def _is_zero(value: object) -> bool:
    return _is_number(value) and value == 0


# ---------------------------------------------------------------------------
# The shape pick
# ---------------------------------------------------------------------------


def _shape_pick(rows: list[Row], title: str | None) -> Spec | None:
    """Choose the chart from the result's shape. ``None`` means a table."""
    numeric = [key for key in rows[0] if _is_numeric_column(rows, key)]
    if len(rows) == 1:
        if len(numeric) == 1:
            return _single_number(rows, numeric[0], title, None)
        return None

    temporal = [
        key for key in rows[0] if key not in numeric and _is_temporal_column(rows, key)
    ]
    others = [key for key in rows[0] if key not in numeric and key not in temporal]
    if temporal and numeric and not others and len(numeric) <= MAX_SERIES:
        x = temporal[0]
        if _all_distinct(rows, x):
            return _time_trend(rows, x, numeric, title)
        return None
    if (
        len(others) == 1
        and not temporal
        and len(numeric) == 1
        and len(rows) <= SHAPE_RANKED_MAX_ROWS
    ):
        return _ranked_breakdown(rows, others[0], numeric, title)
    return None


def _is_numeric_column(rows: list[Row], key: str) -> bool:
    values = [row.get(key) for row in rows if row.get(key) is not None]
    return bool(values) and all(
        isinstance(value, int | float | Decimal) and not isinstance(value, bool)
        for value in values
    )


def _is_temporal_column(rows: list[Row], key: str) -> bool:
    values = [row.get(key) for row in rows if row.get(key) is not None]
    return bool(values) and all(_is_temporal_value(value) for value in values)


def _is_temporal_value(value: object) -> bool:
    if isinstance(value, date | datetime):
        return True
    if not isinstance(value, str) or len(value.strip()) < _ISO_DATE_PREFIX_LENGTH:
        return False
    head = value.strip()[:_ISO_DATE_PREFIX_LENGTH]
    try:
        date.fromisoformat(head)
    except ValueError:
        return False
    return True


def _all_distinct(rows: list[Row], key: str) -> bool:
    seen = [str(row.get(key)) for row in rows]
    return len(set(seen)) == len(seen)


# ---------------------------------------------------------------------------
# Builders. Each writes a spec with binding keys and projects it over the rows.
# ---------------------------------------------------------------------------


def _single_number(
    rows: list[Row],
    value_key: str,
    title: str | None,
    compare: str | None,
    compare_name: str | None = None,
    *,
    more: Sequence[str] = (),
    fmt: str | None = None,
    more_compares: Sequence[str | None] = (),
    labels: Sequence[str | None] = (),
) -> Spec | None:
    spec: Spec = {
        "widget": "single_number",
        "version": 1,
        "eyebrow": "Metric",
        # In a strip every card is named by its own measure, so the headline
        # card is too: a view title over the first card alone would read as
        # that card's name.
        "label": (
            _named(labels, 0, value_key)
            if more
            else (title or _named(labels, 0, value_key))
        ),
        "value_key": value_key,
        "format": _format_token(rows, value_key, fmt),
    }
    if more:
        cards: list[Spec] = []
        for index, key in enumerate(more):
            card: Spec = {
                "label": _named(labels, index + 1, key),
                "value": "0",
                "value_key": key,
                "format": _format_token(rows, key, fmt),
            }
            card_compare = more_compares[index] if index < len(more_compares) else None
            if card_compare is not None:
                card["comparison"] = {
                    "direction": "up",
                    "delta": _delta_template(rows, key, fmt),
                    "label": compare_name or _comparison_name(card_compare),
                    "baseline_key": card_compare,
                }
            cards.append(card)
        spec["cards"] = cards
    if compare is not None:
        spec["comparison"] = {
            "direction": "up",
            "delta": _delta_template(rows, value_key, fmt),
            "label": compare_name or _comparison_name(compare),
            "baseline_key": compare,
        }
    return project_emitted_widget(spec, rows)


def _delta_template(rows: list[Row], value_key: str, fmt: str | None = None) -> str:
    """The shape of the delta pill; ``project()`` rewrites the number in it.

    A rate moves in percentage points, anything else in percent of the previous
    value. The template carries only the writing style, never a figure.
    """
    unit = _format_token(rows, value_key, fmt)
    return "+0.0 pts" if unit in {"percent", "points"} else "+0.0%"


def _format_token(rows: list[Row], key: str, requested: str | None = None) -> str:
    """What the number is, for the catalog's ``number|currency|percent|points`` slot.

    The catalog wants the unit declared rather than sniffed from a rendered
    string. What the model said (``requested``) decides; it knows whether a
    0.078 is a share, a relative change or a difference of two rates, and the
    data alone cannot tell. Without it, a 0-1 rate reads as ``percent`` and
    money as ``currency`` (the same resolver every other widget path uses);
    everything else is a plain number.
    """
    if requested is not None:
        return requested
    resolved = resolve_pivot_column_format(
        column_key=key, values=[row.get(key) for row in rows]
    )
    return resolved if resolved in {"percent", "currency"} else "number"


def _time_trend(
    rows: list[Row],
    x_key: str,
    value_keys: list[str],
    title: str | None,
    compare: str | None = None,
    compare_name: str | None = None,
    y_format: str | None = None,
    labels: Sequence[str | None] = (),
) -> Spec | None:
    # One placeholder point per series satisfies the catalog's minimum; every
    # real point is read from the rows by ``project()``.
    placeholder_x = str(rows[0].get(x_key))
    series: list[Spec] = [
        {
            "name": _named(labels, index, key),
            "value_key": key,
            "points": [{"x": placeholder_x, "y": 0}],
        }
        for index, key in enumerate(value_keys)
    ]
    spec: Spec = {
        "widget": "time_trend",
        "version": 1,
        "eyebrow": "Trend",
        "title": title or _default_title(value_keys, x_key),
        "x_label": _humanize(x_key),
        "y_label": (
            _named(labels, 0, value_keys[0]) if len(value_keys) == 1 else "Value"
        ),
        "x_key": x_key,
        "series": series[0] if len(series) == 1 else series,
    }
    if y_format is not None:
        spec["y_format"] = y_format
    if len(value_keys) == 1:
        spec.setdefault("y_format", _format_token(rows, value_keys[0]))
        if compare is not None:
            # The reference line has its own slot, bound to its own column, so
            # a refresh keeps it and an empty one cannot break the series.
            spec["comparison"] = {
                "name": compare_name or _comparison_name(compare),
                "points": [{"x": placeholder_x, "y": 0}],
                "baseline_key": compare,
            }
    return project_emitted_widget(spec, rows)


def _ranked_breakdown(
    rows: list[Row],
    label_key: str,
    value_keys: list[str],
    title: str | None,
    compare: str | None = None,
    compare_name: str | None = None,
    detail: str | None = None,
    y_format: str | None = None,
    detail_format: str | None = None,
    detail_sign: bool = False,
    labels: Sequence[str | None] = (),
) -> Spec | None:
    placeholder_label = str(rows[0].get(label_key))
    spec: Spec = {
        "widget": "ranked_breakdown",
        "version": 1,
        "eyebrow": "Ranking",
        "title": title or _default_title(value_keys, label_key),
        "x_label": (
            _named(labels, 0, value_keys[0]) if len(value_keys) == 1 else "Value"
        ),
        "label_key": label_key,
    }
    if len(value_keys) == 1:
        spec["value_key"] = value_keys[0]
        spec["value_format"] = _format_token(rows, value_keys[0], y_format)
        spec["items"] = [{"label": placeholder_label, "value": 0}]
        if detail is not None:
            # Each item reads its number or text from the same detail column.
            spec["detail_key"] = detail
            if _is_numeric_column(rows, detail):
                spec["detail_format"] = _format_token(rows, detail, detail_format)
                if detail_sign:
                    spec["detail_signed"] = True
        if compare is not None:
            # Each item carries its own `baseline`, read from this column.
            spec["comparison"] = {
                "name": compare_name or _comparison_name(compare),
                "baseline_key": compare,
            }
    else:
        if y_format is not None:
            spec["value_format"] = y_format
        spec["items"] = [
            {
                "label": placeholder_label,
                "series": [
                    {"name": _named(labels, index, key), "value": 0, "value_key": key}
                    for index, key in enumerate(value_keys)
                ],
            }
        ]
    return project_emitted_widget(spec, rows)


def _tabular(rows: list[Row], title: str | None) -> Spec | None:
    seed: Spec = {"widget": "tabular", "version": 1}
    if title is not None:
        seed["title"] = title
    return project_emitted_widget(seed, rows)


def _named(labels: Sequence[str | None], index: int, key: str) -> str:
    """A measure as the reader sees it: the model's name for it, else its column's."""
    named = labels[index] if index < len(labels) else None
    return named if named is not None else _humanize(key)


def _humanize(key: str) -> str:
    return key.replace("_", " ").strip().title() or key


def _default_title(value_keys: list[str], by_key: str) -> str:
    """A plain description when the model gave no title: "Signups by squad".

    Sentence case, naming every plotted measure, so a two-series chart is not
    labelled by its first series alone.
    """
    measures = [_humanize(key).lower() for key in value_keys]
    named = (
        measures[0]
        if len(measures) == 1
        else (", ".join(measures[:-1]) + " and " + measures[-1])
    )
    text = f"{named} by {_humanize(by_key).lower()}"
    return text[:1].upper() + text[1:]
