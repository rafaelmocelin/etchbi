"""Whether a visual was drawn the way the model asked (AV-4).

``widget_from_result`` is faithful: a chart request is drawn as requested, or a
table says why. This module is the measuring side of that promise. It looks at
the model's request and the spec that came out and says which of three things
happened, so a silent substitution is a number rather than a hope.

Pure: no I/O, no database, no model calls.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

from backend.widgets.specs import widget_family

type Drawn = Literal["as_requested", "stated", "silent", "no_request"]

#: The chart types a request can name, and the widget family each is drawn as.
REQUESTED_FAMILY: dict[str, str] = {
    "number": "single_number",
    "line": "time_trend",
    "bar": "ranked_breakdown",
    "table": "tabular",
}


def column_name(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def column_names(value: object) -> list[str]:
    """A column list, tolerating one bare name where a list was meant."""
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    names: list[str] = []
    for item in value:
        name = column_name(item)
        if name is not None and name not in names:
            names.append(name)
    return names


def compare_names(value: object, count: int) -> list[str | None]:
    """The comparison column for each of ``count`` measures, aligned with ``y``.

    ``compare`` is one column (the first measure's comparison, as it always
    was) or a list with one entry per measure; ``""`` or ``null`` means that
    measure has none.
    """
    entries = value if isinstance(value, list) else [value]
    names = [column_name(entry) for entry in entries]
    return [*names, *([None] * count)][:count]


def label_names(value: object, count: int) -> list[str | None]:
    """The name the model gave each of ``count`` measures, aligned with ``y``.

    ``labels`` is a list with one entry per measure (a bare string names the
    first); ``""`` or ``null`` keeps that measure's column name. The text is
    kept as written.
    """
    entries = value if isinstance(value, list) else [value]
    names = [column_name(entry) for entry in entries]
    return [*names, *([None] * count)][:count]


def requested_kind(chart: object) -> str | None:
    """The chart type the model asked for, or ``None`` when it asked for none.

    A request is usable when it names a known type and, for anything but a
    table, at least one result column. A bare type with no columns says nothing
    about what to draw, so the chart is picked from the result's shape instead.
    """
    if not isinstance(chart, Mapping):
        return None
    kind = chart.get("type")
    if not isinstance(kind, str) or kind not in REQUESTED_FAMILY:
        return None
    if kind == "table":
        return kind
    named = (
        column_name(chart.get("x")),
        column_name(chart.get("series")),
        column_name(chart.get("detail")),
        *column_names(chart.get("compare")),
        *column_names(chart.get("y")),
    )
    return kind if any(name is not None for name in named) else None


def drawn_as_requested(chart: object, spec: Mapping[str, Any] | None) -> Drawn:
    """Classify one visual: ``as_requested``, ``stated``, ``silent`` or ``no_request``.

    * ``no_request``: the model named no usable chart, so there was nothing to
      be faithful to.
    * ``as_requested``: the spec is the family that was asked for. A part that
      could not be drawn (an empty comparison, series past the cap) is dropped
      and stated in the caption, and still counts here.
    * ``stated``: a different family, with a caption saying why.
    * ``silent``: a different family, or no spec at all, and no explanation.
    """
    kind = requested_kind(chart)
    if kind is None:
        return "no_request"
    if not isinstance(spec, Mapping) or not spec.get("widget"):
        return "silent"
    if widget_family(dict(spec)) == REQUESTED_FAMILY[kind]:
        return "as_requested"
    caption = spec.get("caption")
    if isinstance(caption, str) and caption.strip():
        return "stated"
    return "silent"
