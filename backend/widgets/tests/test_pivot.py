"""Long-format rows drawn as one line per group, re-derived on every projection."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from typing import Any

from backend.reports.edit import chart_suggestion_from_spec
from backend.widgets.from_result import widget_from_result
from backend.widgets.pivot import (
    has_repeated_pairs,
    pivot_long_rows,
)
from backend.widgets.projection import project
from backend.widgets.registry import WidgetRegistry

Rows = list[dict[str, object]]


def _series_list(spec: Mapping[str, object]) -> list[dict[str, Any]]:
    """The series of a multi-group spec; a pivot spec's `series` is a list."""
    series = spec["series"]
    assert isinstance(series, list)
    return series


def _rows(values: dict[str, list[int]]) -> Rows:
    return [
        {"day": date(2026, 3, index + 1), "region": region, "ftd": value}
        for region, series in values.items()
        for index, value in enumerate(series)
    ]


def test_pivot_keeps_the_largest_groups_and_counts_all_of_them() -> None:
    rows: Rows = [
        {"day": "d1", "region": "A", "ftd": 5},
        {"day": "d1", "region": "B", "ftd": 1},
        {"day": "d2", "region": "A", "ftd": 6},
        {"day": "d2", "region": None, "ftd": 10},
    ]

    wide, names, total = pivot_long_rows(rows, "day", "region", "ftd", limit=2)

    assert names == ["A", "(none)"]
    assert total == 3
    assert wide == [
        {"day": "d1", "A": 5, "(none)": None},
        {"day": "d2", "A": 6, "(none)": 10},
    ]


def test_pivot_breaks_ties_by_group_text() -> None:
    rows: Rows = [
        {"day": "d1", "region": "Zed", "ftd": 3},
        {"day": "d1", "region": "Alpha", "ftd": 3},
    ]

    _, names, _ = pivot_long_rows(rows, "day", "region", "ftd", limit=5)

    assert names == ["Alpha", "Zed"]


def test_pivot_reads_decimal_and_text_values_and_ignores_missing_ones() -> None:
    rows: Rows = [
        {"day": "d1", "region": "A", "ftd": Decimal("2.5")},
        {"day": "d2", "region": "A", "ftd": None},
        {"day": "d1", "region": "B", "ftd": "7"},
    ]

    wide, names, _ = pivot_long_rows(rows, "day", "region", "ftd", limit=5)

    assert names == ["B", "A"]
    assert wide == [
        {"day": "d1", "B": "7", "A": Decimal("2.5")},
        {"day": "d2", "B": None, "A": None},
    ]


def test_a_repeated_pair_is_detected_but_a_repeated_x_alone_is_not() -> None:
    assert not has_repeated_pairs(
        [{"d": 1, "g": "A"}, {"d": 1, "g": "B"}, {"d": 2, "g": "A"}], "d", "g"
    )
    assert has_repeated_pairs([{"d": 1, "g": "A"}, {"d": 1, "g": "A"}], "d", "g")


def test_reprojecting_a_pivoted_trend_draws_the_groups_in_the_new_rows() -> None:
    """The key case: a filter or period change brings different groups."""
    first_rows = _rows({"Europe": [5, 6, 7], "Asia": [1, 2, 3]})
    spec = widget_from_result(
        first_rows,
        {"type": "line", "x": "day", "y": ["ftd"], "series": "region"},
        None,
    )
    assert spec is not None
    assert [series["name"] for series in _series_list(spec)] == ["Europe", "Asia"]

    later_rows = _rows({"Africa": [9, 9, 9], "Oceania": [4, 4, 4]})
    refreshed = project(spec, later_rows)

    assert refreshed["pivot"] == {"group_key": "region", "value_key": "ftd"}
    assert [series["name"] for series in _series_list(refreshed)] == [
        "Africa",
        "Oceania",
    ]
    assert [point["y"] for point in _series_list(refreshed)[0]["points"]] == [9, 9, 9]
    assert "caption" not in refreshed


def test_reprojection_drops_an_earlier_top_lines_caption_and_restates_it() -> None:
    values = {f"R{index}": [index + 1] for index in range(7)}
    spec = widget_from_result(
        _rows(values),
        {"type": "line", "x": "day", "y": ["ftd"], "series": "region"},
        None,
    )
    assert spec is not None
    assert spec["caption"] == "Showing the top 5 of 7 lines."

    refreshed = project(spec, _rows({"Only": [1]}))

    only = refreshed["series"]
    assert isinstance(only, dict)
    assert only["name"] == "Only"
    assert "caption" not in refreshed


def test_pivoted_spec_round_trips_through_the_chart_suggestion() -> None:
    rows = _rows({"Europe": [5, 6], "Asia": [1, 2]})
    spec = widget_from_result(
        rows,
        {"type": "line", "x": "day", "y": ["ftd"], "series": "region"},
        None,
    )
    assert spec is not None

    suggestion = chart_suggestion_from_spec(spec)

    assert suggestion is not None
    assert suggestion["type"] == "line"
    assert suggestion["x"] == "day"
    assert suggestion["y"] == ["ftd"]
    assert suggestion["series"] == "region"
    redrawn = widget_from_result(rows, suggestion, None)
    assert redrawn is not None
    assert redrawn["pivot"] == {"group_key": "region", "value_key": "ftd"}
    assert WidgetRegistry().parse(redrawn) is not None
