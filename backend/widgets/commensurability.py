"""When two measures cannot share one axis.

A dashboard tile titled "Top sites by FTDs" shipped as a three-series bar chart:
Clicks (341), Signups (12), FTDs (1), grouped per site on one linear scale. Bar
length is a fraction of the largest value on the axis, so the clicks bar filled
its track and the two measures the title was actually about were slivers — and
because the renderer floors a bar at 2% of the track so that a non-zero value is
never invisible, FTDs and Signups drew the *same* sliver. The tile was
technically correct, structurally valid, and unreadable.

Nothing in the widget contract objected, because the contract only asks whether
the series are *consistent* — same names, same order, same bound column on every
item. Consistency is not comparability. Two measures share an axis honestly only
when they are within reach of each other on it; a funnel's stages differ by
orders of magnitude by definition, which is exactly why a funnel is a table and
not a bar chart.

This module is the deterministic form of that rule. It reads the projected
widget — the values a reader would actually see — rather than the SQL or the
contract, because the question "can this be read" is a question about the
rendered artifact. It answers only that question; the decision of what to do
instead belongs to the build path.

The rule deliberately says nothing about spread *within* one series. A ranked
breakdown whose top site has 10,000 and whose last has 5 is working as intended:
that contrast is the answer. It is only when two different measures are keyed to
one maximum that the smaller one stops being legible.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

__all__ = [
    "READABLE_MAGNITUDE_RATIO",
    "SharedAxisVerdict",
    "column_magnitudes",
    "dwarfed_series",
    "series_magnitudes",
    "trend_scaled_to_peaks",
    "unreadable_shared_axis",
]

# A shared axis is keyed to the largest value on it, so a series whose own
# largest value is under a tenth of that maximum can never occupy more than a
# tenth of the track. One order of magnitude is the threshold because it is the
# point at which a reader stops being able to compare two bars and starts having
# to read their labels instead — at which point the table was the better widget.
READABLE_MAGNITUDE_RATIO = Decimal(10)


@dataclass(frozen=True)
class SharedAxisVerdict:
    """Which series dominates a shared axis, and which ones it makes unreadable.

    ``ratio`` is how many times larger the dominant series is than the smallest
    dwarfed one, and is ``None`` when a dwarfed series is flat zero — that series
    is unreadable as a bar (there is nothing to draw) without there being a
    finite ratio to quote about it.
    """

    dominant: str
    dwarfed: tuple[str, ...]
    ratio: Decimal | None


def _magnitude(value: object) -> Decimal | None:
    """The absolute size of one plotted value, or ``None`` if it is not numeric."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, Decimal):
        return abs(value) if value.is_finite() else None
    if isinstance(value, (int, float)):
        try:
            candidate = Decimal(str(value))
        except InvalidOperation:
            return None
        return abs(candidate) if candidate.is_finite() else None
    return None


def _largest(values: Sequence[object]) -> Decimal:
    """The largest magnitude among ``values``; zero when none of them is numeric."""
    magnitudes = [
        magnitude
        for magnitude in (_magnitude(value) for value in values)
        if magnitude is not None
    ]
    return max(magnitudes) if magnitudes else Decimal(0)


def _breakdown_magnitudes(spec: Mapping[str, object]) -> dict[str, Decimal] | None:
    items = spec.get("items")
    if not isinstance(items, Sequence) or isinstance(items, (str, bytes)):
        return None
    plotted: dict[str, list[object]] = {}
    for item in items:
        if not isinstance(item, Mapping):
            continue
        series = item.get("series")
        if not isinstance(series, Sequence) or isinstance(series, (str, bytes)):
            continue
        for entry in series:
            if not isinstance(entry, Mapping):
                continue
            name = entry.get("name")
            if isinstance(name, str):
                plotted.setdefault(name, []).append(entry.get("value"))
    return {name: _largest(values) for name, values in plotted.items()}


def _trend_magnitudes(spec: Mapping[str, object]) -> dict[str, Decimal] | None:
    series = spec.get("series")
    # A lone series is the single-series form, which has nothing to be
    # incommensurable with; a comparison ghost is the same measure in an earlier
    # window, so it belongs on the axis whatever its size.
    if not isinstance(series, Sequence) or isinstance(series, (str, bytes)):
        return None
    plotted: dict[str, list[object]] = {}
    for entry in series:
        if not isinstance(entry, Mapping):
            continue
        name = entry.get("name")
        points = entry.get("points")
        if not isinstance(name, str):
            continue
        if not isinstance(points, Sequence) or isinstance(points, (str, bytes)):
            continue
        plotted[name] = [
            point.get("y") for point in points if isinstance(point, Mapping)
        ]
    return {name: _largest(values) for name, values in plotted.items()}


def series_magnitudes(spec: Mapping[str, object]) -> dict[str, Decimal] | None:
    """Largest plotted magnitude per series, in the order the spec declares them.

    Returns ``None`` for any widget that does not put several series on one
    shared axis — a KPI, a table, a single-series chart — so callers can treat
    "not applicable" and "readable" as the different answers they are.
    """
    widget = spec.get("widget")
    if widget == "ranked_breakdown":
        return _breakdown_magnitudes(spec)
    if widget == "time_trend":
        return _trend_magnitudes(spec)
    return None


def column_magnitudes(
    rows: Sequence[Mapping[str, object]],
    keys: Sequence[str],
) -> dict[str, Decimal]:
    """Largest magnitude per result column, for measures not yet in a spec.

    The swap path decides whether to *offer* a multi-series chart before any spec
    exists, so it needs the same arithmetic one step earlier.
    """
    return {
        key: _largest([row.get(key) for row in rows if isinstance(row, Mapping)])
        for key in keys
    }


def dwarfed_series(magnitudes: Mapping[str, Decimal]) -> SharedAxisVerdict | None:
    """The verdict for a set of named magnitudes sharing one axis.

    ``None`` means they can share it. ``None`` is also the answer when every
    magnitude is zero: an empty axis is a data story, not a presentation failure,
    and a table of zeros says no more than the chart does.
    """
    if len(magnitudes) < 2:
        return None

    dominant_name, dominant = max(magnitudes.items(), key=lambda pair: pair[1])
    if dominant <= 0:
        return None

    dwarfed = tuple(
        name
        for name, magnitude in magnitudes.items()
        if name != dominant_name and magnitude * READABLE_MAGNITUDE_RATIO < dominant
    )
    if not dwarfed:
        return None

    smallest = min(magnitudes[name] for name in dwarfed)
    return SharedAxisVerdict(
        dominant=dominant_name,
        dwarfed=dwarfed,
        ratio=(dominant / smallest) if smallest > 0 else None,
    )


def trend_scaled_to_peaks(spec: Mapping[str, object]) -> dict[str, object]:
    """A trend's spec with its axis-scaling mode set from the values it holds.

    Whether several lines can share a scale is a fact about the numbers, not an
    authoring choice, so it is re-derived wherever the spec is rebuilt from rows
    rather than frozen at build time. A refresh that turns a comparable trend
    into an incommensurable one would otherwise reproduce the original defect on
    a tile that had already shipped correctly — the same way a build-time
    "Last 30 days" caption used to outlive its window.

    Any spec that is not a multi-series trend is returned unchanged, and the key
    is *removed* rather than set to ``absolute`` when the lines can share an
    axis: the absent field already means that, and every pin written before the
    field existed says nothing.
    """
    result = dict(spec)
    if str(result.get("widget", "")).split("@", maxsplit=1)[0] != "time_trend":
        return result
    series = result.get("series")
    is_multi = (
        isinstance(series, Sequence)
        and not isinstance(series, (str, bytes))
        and len(series) > 1
    )
    if is_multi and unreadable_shared_axis(result) is not None:
        result["series_scaling"] = "indexed_to_peak"
    else:
        result.pop("series_scaling", None)
    return result


def unreadable_shared_axis(spec: Mapping[str, object]) -> SharedAxisVerdict | None:
    """The verdict on a rendered multi-series chart, or ``None`` when it reads fine.

    ``None`` also covers every widget that does not share an axis at all, so this
    is safe to call on any spec.
    """
    magnitudes = series_magnitudes(spec)
    if magnitudes is None:
        return None
    return dwarfed_series(magnitudes)
