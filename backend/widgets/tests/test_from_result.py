"""The chart an Answer ships with is drawn from its rows, and never blocks it."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import patch

import pytest

from backend.widgets import from_result
from backend.widgets.from_result import widget_from_result
from backend.widgets.projection import project
from backend.widgets.registry import WidgetRegistry

Rows = list[dict[str, object]]


def _daily(count: int = 4) -> Rows:
    return [
        {"day": date(2026, 3, index + 1), "revenue": Decimal(100 + index)}
        for index in range(count)
    ]


def _by_region() -> Rows:
    return [
        {"region": "Europe", "revenue": 120},
        {"region": "Asia", "revenue": 80},
        {"region": "Africa", "revenue": 40},
    ]


def _valid(spec: dict[str, Any] | None) -> dict[str, Any]:
    assert spec is not None
    WidgetRegistry().parse(spec)
    return spec


# --- the suggestion is used -------------------------------------------------


def test_number_suggestion_draws_a_single_number_from_the_row() -> None:
    rows: Rows = [{"revenue": 2410000, "prior": 2100000}]

    spec = _valid(
        widget_from_result(rows, {"type": "number", "y": ["revenue"]}, "March revenue")
    )

    assert spec["widget"] == "single_number"
    assert spec["value_key"] == "revenue"
    assert spec["label"] == "March revenue"
    assert spec["value"] == "$2,410,000"
    assert "comparison" not in spec


def test_number_compare_reads_the_previous_value_from_the_same_row() -> None:
    rows: Rows = [{"revenue": 2410000, "prior": 2100000}]

    spec = _valid(
        widget_from_result(
            rows, {"type": "number", "y": ["revenue"], "compare": "prior"}, None
        )
    )

    assert spec["comparison"]["baseline_key"] == "prior"
    assert spec["comparison"]["direction"] == "up"
    assert "14.8%" in spec["comparison"]["delta"]


def test_number_compare_against_zero_keeps_the_number_without_a_pill() -> None:
    rows: Rows = [{"revenue": 10, "prior": 0}]

    spec = _valid(
        widget_from_result(
            rows, {"type": "number", "y": ["revenue"], "compare": "prior"}, None
        )
    )

    assert spec["widget"] == "single_number"
    assert spec["value_key"] == "revenue"
    assert "comparison" not in spec


def test_line_suggestion_draws_a_time_trend_with_binding_keys() -> None:
    spec = _valid(
        widget_from_result(
            _daily(), {"type": "line", "x": "day", "y": ["revenue"]}, "Revenue by day"
        )
    )

    assert spec["widget"] == "time_trend"
    assert spec["title"] == "Revenue by day"
    assert spec["x_key"] == "day"
    assert spec["series"]["value_key"] == "revenue"
    assert len(spec["series"]["points"]) == 4


def test_line_with_several_measures_draws_one_series_each() -> None:
    rows: Rows = [
        {"day": date(2026, 3, 1), "a": 1, "b": 10},
        {"day": date(2026, 3, 2), "a": 2, "b": 20},
    ]

    spec = _valid(
        widget_from_result(rows, {"type": "line", "x": "day", "y": ["a", "b"]}, None)
    )

    assert [series["value_key"] for series in spec["series"]] == ["a", "b"]


def test_line_compare_goes_into_the_trends_comparison_slot() -> None:
    # A previous period keyed by its own weeks: each column is empty on the
    # other period's rows. The comparison is the trend's own reference line,
    # not one more series, and it keeps its binding key for refresh.
    rows: Rows = [
        {"week": date(2026, 7, 1), "revenue": None, "prev_revenue": 800},
        {"week": date(2026, 7, 8), "revenue": None, "prev_revenue": 850},
        {"week": date(2026, 8, 1), "revenue": 1100, "prev_revenue": None},
        {"week": date(2026, 8, 8), "revenue": 1050, "prev_revenue": None},
    ]

    spec = _valid(
        widget_from_result(
            rows,
            {"type": "line", "x": "week", "y": ["revenue"], "compare": "prev_revenue"},
            None,
        )
    )

    assert spec["widget"] == "time_trend"
    assert spec["series"]["value_key"] == "revenue"
    assert [point["y"] for point in spec["series"]["points"]] == [1100, 1050]
    assert spec["comparison"]["baseline_key"] == "prev_revenue"
    assert spec["comparison"]["name"] == "Prev Revenue"
    assert [point["y"] for point in spec["comparison"]["points"]] == [800, 850]
    assert "caption" not in spec


def test_bar_suggestion_draws_a_ranked_breakdown() -> None:
    spec = _valid(
        widget_from_result(
            _by_region(), {"type": "bar", "x": "region", "y": ["revenue"]}, None
        )
    )

    assert spec["widget"] == "ranked_breakdown"
    assert spec["label_key"] == "region"
    assert spec["value_key"] == "revenue"
    assert [item["label"] for item in spec["items"]] == ["Europe", "Asia", "Africa"]


def test_bar_with_several_measures_draws_grouped_bars() -> None:
    rows: Rows = [
        {"region": "Europe", "current": 120, "previous": 100},
        {"region": "Asia", "current": 80, "previous": 90},
    ]

    spec = _valid(
        widget_from_result(
            rows, {"type": "bar", "x": "region", "y": ["current", "previous"]}, None
        )
    )

    first = spec["items"][0]
    assert [entry["value_key"] for entry in first["series"]] == ["current", "previous"]
    assert [entry["value"] for entry in first["series"]] == [120, 100]


def test_table_suggestion_shows_the_whole_result() -> None:
    spec = _valid(
        widget_from_result(
            _by_region(), {"type": "table", "x": "no_such_column"}, "By region"
        )
    )

    assert spec["widget"] == "tabular"
    assert spec["title"] == "By region"
    assert [column["key"] for column in spec["columns"]] == ["region", "revenue"]
    assert len(spec["rows"]) == 3


def test_a_bar_suggestion_is_honoured_beyond_the_shape_row_limit() -> None:
    rows: Rows = [{"label": f"item {index}", "total": index} for index in range(40)]

    spec = _valid(
        widget_from_result(rows, {"type": "bar", "x": "label", "y": ["total"]}, None)
    )

    assert spec["widget"] == "ranked_breakdown"
    assert len(spec["items"]) == 40


# --- an undrawable request is stated, never silently replaced ----------------


def test_unknown_column_in_the_request_is_a_table_that_says_so() -> None:
    spec = _valid(
        widget_from_result(
            _daily(), {"type": "line", "x": "day", "y": ["no_such_column"]}, None
        )
    )

    assert spec["widget"] == "tabular"
    assert spec["caption"] == (
        "The chart names no_such_column, which this result does not have."
    )


def test_unknown_chart_type_uses_the_shape_pick() -> None:
    spec = _valid(widget_from_result(_by_region(), {"type": "pie"}, None))

    assert spec["widget"] == "ranked_breakdown"
    assert "caption" not in spec


def test_a_bar_with_a_group_column_cannot_be_bound_so_a_table_says_why() -> None:
    rows: Rows = [
        {"day": date(2026, 3, 1), "region": "Europe", "revenue": 5},
        {"day": date(2026, 3, 1), "region": "Asia", "revenue": 7},
    ]

    spec = _valid(
        widget_from_result(
            rows,
            {"type": "bar", "x": "day", "y": ["revenue"], "series": "region"},
            None,
        )
    )

    assert spec["widget"] == "tabular"
    assert "one row per group and period" in spec["caption"]


def _long_by_region(regions: dict[str, list[int]]) -> Rows:
    """One row per (day, region), days 1..n, values from ``regions``."""
    rows: Rows = []
    for region, values in regions.items():
        for index, value in enumerate(values):
            rows.append(
                {"day": date(2026, 3, index + 1), "region": region, "ftd": value}
            )
    return rows


def test_long_rows_with_a_series_draw_one_line_per_group() -> None:
    rows = _long_by_region({"Europe": [5, 6, 7], "Asia": [1, 2, 3]})

    spec = _valid(
        widget_from_result(
            rows,
            {"type": "line", "x": "day", "y": ["ftd"], "series": "region"},
            None,
        )
    )

    assert spec["widget"] == "time_trend"
    assert spec["pivot"] == {"group_key": "region", "value_key": "ftd"}
    assert [series["name"] for series in spec["series"]] == ["Europe", "Asia"]
    europe = spec["series"][0]["points"]
    assert [point["y"] for point in europe] == [5, 6, 7]
    assert "caption" not in spec


def test_more_groups_than_five_draws_the_largest_five_and_says_so() -> None:
    regions = {
        "A": [1],
        "B": [2],
        "C": [3],
        "D": [4],
        "E": [5],
        "F": [6],
        "G": [7],
    }
    rows = _long_by_region(regions)

    spec = _valid(
        widget_from_result(
            rows,
            {"type": "line", "x": "day", "y": ["ftd"], "series": "region"},
            None,
        )
    )

    assert [series["name"] for series in spec["series"]] == ["G", "F", "E", "D", "C"]
    assert spec["caption"] == "Showing the top 5 of 7 lines."


def test_a_repeated_x_and_group_pair_is_a_table_with_a_reason() -> None:
    rows = _long_by_region({"Europe": [5, 6]})
    rows.append({"day": date(2026, 3, 1), "region": "Europe", "ftd": 9})

    spec = _valid(
        widget_from_result(
            rows,
            {"type": "line", "x": "day", "y": ["ftd"], "series": "region"},
            None,
        )
    )

    assert spec["widget"] == "tabular"
    assert "repeat together" in spec["caption"]


def test_a_comparison_beside_lines_per_group_is_dropped_and_stated() -> None:
    rows = _long_by_region({"Europe": [5, 6], "Asia": [1, 2]})
    for row in rows:
        row["prev"] = 4

    spec = _valid(
        widget_from_result(
            rows,
            {
                "type": "line",
                "x": "day",
                "y": ["ftd"],
                "series": "region",
                "compare": "prev",
            },
            None,
        )
    )

    assert spec["widget"] == "time_trend"
    assert "comparison" not in spec
    assert spec["caption"] == "The comparison is not drawn beside several lines."


def test_a_null_group_value_is_named_none() -> None:
    rows: Rows = [
        {"day": date(2026, 3, 1), "region": None, "ftd": 4},
        {"day": date(2026, 3, 1), "region": "Asia", "ftd": 2},
    ]

    spec = _valid(
        widget_from_result(
            rows,
            {"type": "line", "x": "day", "y": ["ftd"], "series": "region"},
            None,
        )
    )

    assert [series["name"] for series in spec["series"]] == ["(none)", "Asia"]


def test_number_request_over_several_rows_is_a_table_that_says_so() -> None:
    spec = _valid(
        widget_from_result(_by_region(), {"type": "number", "y": ["revenue"]}, None)
    )

    assert spec["widget"] == "tabular"
    assert spec["caption"] == (
        "This result has 3 rows, so it is shown as a table instead of a single number."
    )


def test_a_request_missing_its_x_axis_is_a_table_that_says_so() -> None:
    spec = _valid(
        widget_from_result(_by_region(), {"type": "bar", "y": ["revenue"]}, None)
    )

    assert spec["widget"] == "tabular"
    assert "x axis" in spec["caption"]


def test_a_request_naming_no_column_is_not_a_request() -> None:
    spec = _valid(widget_from_result(_daily(), {"type": "line"}, None))

    assert spec["widget"] == "time_trend"
    assert "caption" not in spec


def test_no_request_uses_the_shape_pick() -> None:
    spec = _valid(widget_from_result(_daily(), None, None))

    assert spec["widget"] == "time_trend"
    assert "caption" not in spec


def test_a_request_is_never_replaced_by_the_shape() -> None:
    # The shape of this result is a ranked breakdown; the model asked for a
    # table, and gets one.
    spec = _valid(widget_from_result(_by_region(), {"type": "table"}, None))

    assert spec["widget"] == "tabular"
    assert "caption" not in spec


def test_a_line_over_ordered_text_labels_is_a_line_in_the_result_order() -> None:
    rows: Rows = [
        {"period": "Days 1-7", "signups": 40},
        {"period": "Days 8-14", "signups": 55},
        {"period": "Days 15-30", "signups": 31},
    ]

    spec = _valid(
        widget_from_result(
            rows, {"type": "line", "x": "period", "y": ["signups"]}, "Signups"
        )
    )

    assert spec["widget"] == "time_trend"
    assert spec["x_key"] == "period"
    assert "caption" not in spec
    assert [p["x"] for p in spec["series"]["points"]] == [
        "Days 1-7",
        "Days 8-14",
        "Days 15-30",
    ]
    rebuilt: dict[str, Any] = project(spec, rows[::-1])
    assert [p["x"] for p in rebuilt["series"]["points"]] == [
        "Days 15-30",
        "Days 8-14",
        "Days 1-7",
    ]


def test_a_line_over_text_labels_compares_on_the_same_labels() -> None:
    rows: Rows = [
        {"period": "Days 1-7", "signups": 40, "prior": 35},
        {"period": "Days 8-14", "signups": 55, "prior": 50},
    ]

    spec = _valid(
        widget_from_result(
            rows,
            {"type": "line", "x": "period", "y": ["signups"], "compare": "prior"},
            None,
        )
    )

    assert spec["widget"] == "time_trend"
    assert [p["x"] for p in spec["comparison"]["points"]] == ["Days 1-7", "Days 8-14"]


def test_a_line_over_repeated_labels_is_a_table_that_says_so() -> None:
    rows: Rows = [
        {"region": "Europe", "revenue": 120},
        {"region": "Europe", "revenue": 80},
    ]

    spec = _valid(
        widget_from_result(
            rows, {"type": "line", "x": "region", "y": ["revenue"]}, None
        )
    )

    assert spec["widget"] == "tabular"
    assert spec["caption"] == (
        "Region has repeated values, so a line can't run along it; "
        "this is shown as a table."
    )


def test_a_line_over_repeated_dates_is_a_table_that_says_so() -> None:
    rows: Rows = [
        {"day": date(2026, 3, 1), "revenue": 5},
        {"day": date(2026, 3, 1), "revenue": 7},
    ]

    spec = _valid(
        widget_from_result(rows, {"type": "line", "x": "day", "y": ["revenue"]}, None)
    )

    assert spec["widget"] == "tabular"
    assert "repeated values" in spec["caption"]


def test_a_line_over_month_text_is_still_a_line() -> None:
    rows: Rows = [
        {"month": "2026-01", "orders": 5},
        {"month": "2026-02", "orders": 7},
    ]

    spec = _valid(
        widget_from_result(rows, {"type": "line", "x": "month", "y": ["orders"]}, None)
    )

    assert spec["widget"] == "time_trend"
    assert "caption" not in spec


def test_malformed_suggestion_is_ignored() -> None:
    spec = _valid(widget_from_result(_by_region(), {"type": "bar", "y": 7}, None))

    assert spec["widget"] == "ranked_breakdown"


def test_a_bare_column_name_where_a_list_was_meant_is_accepted() -> None:
    spec = _valid(
        widget_from_result(
            _by_region(), {"type": "bar", "x": "region", "y": "revenue"}, None
        )
    )

    assert spec["value_key"] == "revenue"


# --- the shape rules ---------------------------------------------------------


def test_one_row_with_one_number_is_a_single_number() -> None:
    spec = _valid(widget_from_result([{"orders": 42}], None, None))

    assert spec["widget"] == "single_number"
    assert spec["value_key"] == "orders"
    assert spec["value"] == "42"


def test_one_row_with_several_numbers_is_a_table() -> None:
    spec = _valid(widget_from_result([{"orders": 42, "revenue": 900}], None, None))

    assert spec["widget"] == "tabular"


def test_a_date_column_plus_a_number_is_a_trend() -> None:
    spec = _valid(widget_from_result(_daily(), None, None))

    assert spec["widget"] == "time_trend"
    assert spec["x_key"] == "day"


def test_iso_date_strings_count_as_dates() -> None:
    rows: Rows = [
        {"month": "2026-01-01", "orders": 5},
        {"month": "2026-02-01", "orders": 7},
    ]

    spec = _valid(widget_from_result(rows, None, None))

    assert spec["widget"] == "time_trend"


def test_a_date_with_a_group_column_is_not_drawn_as_one_line() -> None:
    rows: Rows = [
        {"day": date(2026, 3, 1), "region": "Europe", "revenue": 5},
        {"day": date(2026, 3, 1), "region": "Asia", "revenue": 7},
    ]

    assert _valid(widget_from_result(rows, None, None))["widget"] == "tabular"


def test_one_text_column_plus_a_number_is_a_ranked_breakdown() -> None:
    spec = _valid(widget_from_result(_by_region(), None, None))

    assert spec["widget"] == "ranked_breakdown"
    assert spec["items"][0] == {"label": "Europe", "value": 120}


def test_more_than_25_groups_become_a_table() -> None:
    rows: Rows = [{"label": f"item {index}", "total": index} for index in range(26)]

    assert _valid(widget_from_result(rows, None, None))["widget"] == "tabular"


def test_anything_else_is_a_table() -> None:
    rows: Rows = [
        {"region": "Europe", "channel": "web", "revenue": 5},
        {"region": "Asia", "channel": "app", "revenue": 7},
    ]

    spec = _valid(widget_from_result(rows, None, None))

    assert spec["widget"] == "tabular"
    assert len(spec["columns"]) == 3


# --- never blank, never raises ----------------------------------------------


@pytest.mark.parametrize("rows", [None, []])
def test_no_rows_means_no_widget(rows: Rows | None) -> None:
    assert widget_from_result(rows, {"type": "table"}, "Anything") is None


def test_a_failing_requested_chart_degrades_to_a_table_that_says_so() -> None:
    def explode(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("chart failed")

    with patch.object(from_result, "_ranked_breakdown", explode):
        spec = _valid(
            widget_from_result(
                _by_region(), {"type": "bar", "x": "region", "y": ["revenue"]}, None
            )
        )

    assert spec["widget"] == "tabular"
    assert spec["caption"] == (
        "This result couldn't be drawn as a bar chart, so it is shown as a table."
    )


def test_a_failing_shape_pick_degrades_to_a_plain_table() -> None:
    def explode(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("chart failed")

    with patch.object(from_result, "_ranked_breakdown", explode):
        spec = _valid(widget_from_result(_by_region(), None, None))

    assert spec["widget"] == "tabular"
    assert "caption" not in spec


def test_a_projection_failure_degrades_to_a_table_that_says_so() -> None:
    real_project = project

    def project_only_tables(spec: Any, rows: Any, **kwargs: Any) -> Any:
        if spec.get("widget") != "tabular":
            raise ValueError("cannot project this chart")
        return real_project(spec, rows, **kwargs)

    with patch("backend.widgets.emitted.project", project_only_tables):
        spec = _valid(
            widget_from_result(
                _by_region(), {"type": "bar", "x": "region", "y": ["revenue"]}, None
            )
        )

    assert spec["widget"] == "tabular"
    assert "couldn't be drawn as a bar chart" in spec["caption"]


def test_no_widget_when_even_the_table_cannot_be_built() -> None:
    def explode(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("nothing works")

    with patch.object(from_result, "project_emitted_widget", explode):
        assert widget_from_result(_by_region(), None, None) is None


def test_null_cells_do_not_remove_the_chart() -> None:
    rows: Rows = [
        {"day": date(2026, 3, 1), "revenue": None},
        {"day": date(2026, 3, 2), "revenue": 5},
    ]

    assert _valid(widget_from_result(rows, None, None))["widget"] == "time_trend"


def test_the_widget_rebuilds_from_fresh_rows_by_its_binding_keys() -> None:
    spec = _valid(
        widget_from_result(
            _by_region(), {"type": "bar", "x": "region", "y": ["revenue"]}, None
        )
    )

    fresh: Rows = [
        {"region": "Europe", "revenue": 300},
        {"region": "Asia", "revenue": 1},
    ]
    rebuilt: dict[str, Any] = project(spec, fresh)

    assert [item["value"] for item in rebuilt["items"]] == [300, 1]


def test_a_rate_compares_in_percentage_points() -> None:
    rows: Rows = [{"conversion_rate": 0.425, "previous_rate": 0.407}]

    spec = _valid(
        widget_from_result(
            rows,
            {"type": "number", "y": ["conversion_rate"], "compare": "previous_rate"},
            None,
        )
    )

    assert spec["format"] == "percent"
    assert spec["value"] == "42.5%"
    assert "pts" in spec["comparison"]["delta"]


def test_an_untitled_grouped_bar_names_every_measure_and_the_grouping() -> None:
    rows = [
        {"squad": "North Hub", "jul_signups": 4091, "aug_signups": 4989},
        {"squad": "Core Growth", "jul_signups": 2583, "aug_signups": 3053},
    ]
    spec = widget_from_result(
        rows, {"type": "bar", "x": "squad", "y": ["jul_signups", "aug_signups"]}, None
    )
    assert spec is not None
    assert spec["title"] == "Jul signups and aug signups by squad"


# --- a part that cannot be drawn is dropped and stated ----------------------


def _performance_rows() -> Rows:
    """The baseline's Performance case: an empty previous-period column."""
    return [
        {
            "month": date(2026, month, 1),
            "revenue": Decimal(1000 + month * 10),
            "previous_revenue": None,
        }
        for month in range(1, 7)
    ]


def test_an_empty_compare_keeps_the_requested_line_and_says_so() -> None:
    spec = _valid(
        widget_from_result(
            _performance_rows(),
            {
                "type": "line",
                "x": "month",
                "y": ["revenue"],
                "compare": "previous_revenue",
            },
            "Monthly total revenue",
        )
    )

    assert spec["widget"] == "time_trend"
    assert spec["title"] == "Monthly total revenue"
    assert len(spec["series"]["points"]) == 6
    assert "comparison" not in spec
    assert spec["caption"] == "No Previous Revenue values to compare with."


def test_a_compare_with_some_nulls_is_kept_without_a_caption() -> None:
    rows = _performance_rows()
    rows[0]["previous_revenue"] = Decimal(900)
    rows[1]["previous_revenue"] = Decimal(950)

    spec = _valid(
        widget_from_result(
            rows,
            {
                "type": "line",
                "x": "month",
                "y": ["revenue"],
                "compare": "previous_revenue",
            },
            None,
        )
    )

    assert [point["y"] for point in spec["comparison"]["points"]] == [900, 950]
    assert "caption" not in spec


def test_a_compare_beside_several_lines_is_dropped_and_stated() -> None:
    rows: Rows = [
        {"day": date(2026, 3, 1), "a": 1, "b": 10, "prior": 3},
        {"day": date(2026, 3, 2), "a": 2, "b": 20, "prior": 4},
    ]

    spec = _valid(
        widget_from_result(
            rows,
            {"type": "line", "x": "day", "y": ["a", "b"], "compare": "prior"},
            None,
        )
    )

    assert [series["value_key"] for series in spec["series"]] == ["a", "b"]
    assert "comparison" not in spec
    assert spec["caption"] == "The comparison is not drawn beside several lines."


def test_seven_lines_keep_the_first_five_and_say_so() -> None:
    measures = [f"m{index}" for index in range(7)]
    rows: Rows = [
        {"day": date(2026, 3, day), **{name: day for name in measures}}
        for day in (1, 2)
    ]

    spec = _valid(
        widget_from_result(rows, {"type": "line", "x": "day", "y": measures}, None)
    )

    assert [series["value_key"] for series in spec["series"]] == measures[:5]
    assert spec["caption"] == "Showing the first 5 of 7 lines."


def test_a_compare_equal_to_a_measure_is_no_comparison() -> None:
    spec = _valid(
        widget_from_result(
            _daily(),
            {"type": "line", "x": "day", "y": ["revenue"], "compare": "revenue"},
            None,
        )
    )

    assert spec["widget"] == "time_trend"
    assert "comparison" not in spec
    assert "caption" not in spec


def test_a_compare_column_the_result_lacks_is_dropped_and_stated() -> None:
    spec = _valid(
        widget_from_result(
            _daily(),
            {"type": "line", "x": "day", "y": ["revenue"], "compare": "last_year"},
            None,
        )
    )

    assert spec["widget"] == "time_trend"
    assert "comparison" not in spec
    assert spec["caption"] == "The comparison column last_year is not in this result."


def test_an_empty_compare_on_a_number_keeps_the_number_and_says_so() -> None:
    rows: Rows = [{"revenue": 2410000, "prior": None}]

    spec = _valid(
        widget_from_result(
            rows, {"type": "number", "y": ["revenue"], "compare": "prior"}, None
        )
    )

    assert spec["widget"] == "single_number"
    assert spec["value"] == "$2,410,000"
    assert "comparison" not in spec
    assert spec["caption"] == "No Previous period value to compare with."


def test_a_zero_baseline_keeps_the_number_and_says_no_change_is_shown() -> None:
    spec = _valid(
        widget_from_result(
            [{"revenue": 10, "prior": 0}],
            {"type": "number", "y": ["revenue"], "compare": "prior"},
            None,
        )
    )

    assert spec["widget"] == "single_number"
    assert "comparison" not in spec
    assert spec["caption"] == "Previous period is zero, so no change is shown."


def test_bar_compare_goes_into_the_comparison_slot_with_item_baselines() -> None:
    rows: Rows = [
        {"region": "Europe", "revenue": 120, "previous_revenue": 100},
        {"region": "Asia", "revenue": 80, "previous_revenue": None},
        {"region": "Africa", "revenue": 40, "previous_revenue": 45},
    ]

    spec = _valid(
        widget_from_result(
            rows,
            {
                "type": "bar",
                "x": "region",
                "y": ["revenue"],
                "compare": "previous_revenue",
            },
            None,
        )
    )

    assert spec["widget"] == "ranked_breakdown"
    assert spec["value_key"] == "revenue"
    assert spec["comparison"] == {
        "name": "Previous Revenue",
        "baseline_key": "previous_revenue",
    }
    assert [item.get("baseline") for item in spec["items"]] == [100, None, 45]
    assert [item["value"] for item in spec["items"]] == [120, 80, 40]
    assert "caption" not in spec


def test_an_empty_bar_compare_keeps_the_bars_and_says_so() -> None:
    rows: Rows = [
        {"region": "Europe", "revenue": 120, "prior": None},
        {"region": "Asia", "revenue": 80, "prior": None},
    ]

    spec = _valid(
        widget_from_result(
            rows,
            {"type": "bar", "x": "region", "y": ["revenue"], "compare": "prior"},
            None,
        )
    )

    assert spec["widget"] == "ranked_breakdown"
    assert "comparison" not in spec
    assert all("baseline" not in item for item in spec["items"])
    assert spec["caption"] == "No Previous period values to compare with."


def test_a_bar_compare_beside_several_measures_is_dropped_and_stated() -> None:
    rows: Rows = [
        {"region": "Europe", "current": 120, "previous": 100, "target": 110},
        {"region": "Asia", "current": 80, "previous": 90, "target": 85},
    ]

    spec = _valid(
        widget_from_result(
            rows,
            {
                "type": "bar",
                "x": "region",
                "y": ["current", "previous"],
                "compare": "target",
            },
            None,
        )
    )

    assert "comparison" not in spec
    assert spec["caption"] == "The comparison is not drawn beside several measures."


def test_a_generic_compare_column_is_named_previous_period() -> None:
    rows: Rows = [
        {"region": "Europe", "revenue": 120, "baseline": 100},
        {"region": "Asia", "revenue": 80, "baseline": 90},
    ]

    spec = _valid(
        widget_from_result(
            rows,
            {"type": "bar", "x": "region", "y": ["revenue"], "compare": "baseline"},
            None,
        )
    )

    assert spec["comparison"]["name"] == "Previous period"


def test_a_refresh_by_binding_keys_keeps_the_bars_baselines() -> None:
    rows: Rows = [
        {"region": "Europe", "revenue": 120, "previous_revenue": 100},
        {"region": "Asia", "revenue": 80, "previous_revenue": 90},
    ]
    spec = _valid(
        widget_from_result(
            rows,
            {
                "type": "bar",
                "x": "region",
                "y": ["revenue"],
                "compare": "previous_revenue",
            },
            None,
        )
    )

    fresh: Rows = [
        {"region": "Europe", "revenue": 300, "previous_revenue": 250},
        {"region": "Asia", "revenue": 1, "previous_revenue": 2},
    ]
    rebuilt: dict[str, Any] = project(spec, fresh)

    assert [item["value"] for item in rebuilt["items"]] == [300, 1]
    assert [item["baseline"] for item in rebuilt["items"]] == [250, 2]
    assert rebuilt["comparison"]["baseline_key"] == "previous_revenue"


def test_a_refresh_keeps_the_caption() -> None:
    rows = _performance_rows()
    spec = _valid(
        widget_from_result(
            rows,
            {
                "type": "line",
                "x": "month",
                "y": ["revenue"],
                "compare": "previous_revenue",
            },
            None,
        )
    )

    rebuilt = project(spec, rows)

    assert rebuilt["caption"] == spec["caption"]


def test_a_number_card_names_its_comparison_with_the_given_label() -> None:
    rows: Rows = [{"revenue": 4942150.43, "july_revenue": 3828691.37}]

    spec = _valid(
        widget_from_result(
            rows,
            {
                "type": "number",
                "y": ["revenue"],
                "compare": "july_revenue",
                "compare_label": "  July ",
            },
            None,
        )
    )

    assert spec["comparison"]["label"] == "July"
    assert spec["comparison"]["baseline_key"] == "july_revenue"


def test_a_number_card_without_a_label_never_says_vs_previous() -> None:
    specific: Rows = [{"revenue": 10, "july_revenue": 8}]
    generic: Rows = [{"revenue": 10, "baseline": 8}]

    named = _valid(
        widget_from_result(
            specific,
            {"type": "number", "y": ["revenue"], "compare": "july_revenue"},
            None,
        )
    )
    unnamed = _valid(
        widget_from_result(
            generic, {"type": "number", "y": ["revenue"], "compare": "baseline"}, None
        )
    )

    assert named["comparison"]["label"] == "July Revenue"
    assert unnamed["comparison"]["label"] == "Previous period"


def test_a_line_names_its_reference_with_the_given_label() -> None:
    rows: Rows = [
        {"day": "2026-08-01", "revenue": 10, "july": 8},
        {"day": "2026-08-02", "revenue": 12, "july": 9},
    ]

    spec = _valid(
        widget_from_result(
            rows,
            {
                "type": "line",
                "x": "day",
                "y": ["revenue"],
                "compare": "july",
                "compare_label": "July",
            },
            None,
        )
    )

    assert spec["comparison"]["name"] == "July"


def test_a_bar_names_its_comparison_with_the_given_label() -> None:
    rows: Rows = [
        {"region": "Europe", "revenue": 120, "previous": 100},
        {"region": "Asia", "revenue": 80, "previous": 90},
    ]

    spec = _valid(
        widget_from_result(
            rows,
            {
                "type": "bar",
                "x": "region",
                "y": ["revenue"],
                "compare": "previous",
                "compare_label": "last year",
            },
            None,
        )
    )

    assert spec["comparison"]["name"] == "last year"


def test_the_caption_for_a_missing_comparison_uses_the_given_label() -> None:
    rows: Rows = [{"revenue": 10, "prior": None}]

    spec = _valid(
        widget_from_result(
            rows,
            {
                "type": "number",
                "y": ["revenue"],
                "compare": "prior",
                "compare_label": "July",
            },
            None,
        )
    )

    assert spec["caption"] == "No July value to compare with."


def test_a_number_with_several_measures_is_a_strip_of_cards() -> None:
    rows: Rows = [{"revenue": 4942150.43, "sessions": 106152, "deposit_rate": 0.1038}]

    spec = _valid(
        widget_from_result(
            rows,
            {"type": "number", "y": ["revenue", "sessions", "deposit_rate"]},
            "Headline performance",
        )
    )

    assert spec["widget"] == "single_number"
    assert spec["value_key"] == "revenue"
    assert spec["value"] == "$4,942,150.43"
    # Every card is named by its own measure, the first included.
    assert spec["label"] == "Revenue"
    assert [card["label"] for card in spec["cards"]] == ["Sessions", "Deposit Rate"]
    assert [card["value_key"] for card in spec["cards"]] == ["sessions", "deposit_rate"]
    assert [card["value"] for card in spec["cards"]] == ["106,152", "10.38%"]
    assert [card["format"] for card in spec["cards"]] == ["number", "percent"]
    assert "caption" not in spec


def test_a_strip_compares_its_headline_card_only() -> None:
    rows: Rows = [{"revenue": 120, "sessions": 50, "july_revenue": 100}]

    spec = _valid(
        widget_from_result(
            rows,
            {
                "type": "number",
                "y": ["revenue", "sessions"],
                "compare": "july_revenue",
                "compare_label": "July",
            },
            None,
        )
    )

    assert spec["comparison"]["label"] == "July"
    assert spec["comparison"]["baseline"] == 100
    assert all("comparison" not in card for card in spec["cards"])


def test_a_strip_compares_each_card_the_request_names() -> None:
    rows: Rows = [
        {
            "revenue": 120,
            "sessions": 50,
            "signups": 9,
            "prior_revenue": 100,
            "prior_signups": 12,
        }
    ]

    spec = _valid(
        widget_from_result(
            rows,
            {
                "type": "number",
                "y": ["revenue", "sessions", "signups"],
                "compare": ["prior_revenue", "", "prior_signups"],
                "compare_label": "last month",
            },
            None,
        )
    )

    assert spec["comparison"]["baseline"] == 100
    assert spec["comparison"]["label"] == "last month"
    sessions, signups = spec["cards"]
    assert "comparison" not in sessions
    assert signups["comparison"]["label"] == "last month"
    assert signups["comparison"]["baseline"] == 12
    assert signups["comparison"]["direction"] == "down"
    assert "caption" not in spec


def test_a_strip_compare_list_may_skip_the_headline_card() -> None:
    rows: Rows = [{"revenue": 120, "sessions": 50, "prior_sessions": 40}]

    spec = _valid(
        widget_from_result(
            rows,
            {
                "type": "number",
                "y": ["revenue", "sessions"],
                "compare": [None, "prior_sessions"],
            },
            None,
        )
    )

    assert "comparison" not in spec
    assert spec["cards"][0]["comparison"]["baseline"] == 40


def test_a_strip_card_comparison_that_cannot_be_drawn_is_stated() -> None:
    rows: Rows = [{"revenue": 120, "sessions": 50, "prior_sessions": 0}]

    spec = _valid(
        widget_from_result(
            rows,
            {
                "type": "number",
                "y": ["revenue", "sessions"],
                "compare": ["", "prior_sessions"],
                "compare_label": "July",
            },
            None,
        )
    )

    assert "comparison" not in spec["cards"][0]
    assert spec["caption"] == "July is zero, so no change is shown."


def test_a_strip_card_comparison_is_refreshed_from_new_rows() -> None:
    rows: Rows = [{"revenue": 120, "sessions": 50, "prior_sessions": 40}]
    spec = _valid(
        widget_from_result(
            rows,
            {
                "type": "number",
                "y": ["revenue", "sessions"],
                "compare": ["", "prior_sessions"],
            },
            None,
        )
    )

    rebuilt: dict[str, Any] = project(
        spec, [{"revenue": 1, "sessions": 20, "prior_sessions": 40}]
    )

    assert rebuilt["cards"][0]["comparison"]["direction"] == "down"
    assert rebuilt["cards"][0]["comparison"]["baseline"] == 40


def test_a_strip_past_the_cap_is_cut_and_stated() -> None:
    keys = [f"m{i}" for i in range(7)]
    rows: Rows = [dict.fromkeys(keys, 1)]

    spec = _valid(widget_from_result(rows, {"type": "number", "y": keys}, None))

    assert len(spec["cards"]) == 4
    assert spec["caption"] == "Showing the first 5 of 7 cards."


def test_a_strip_naming_a_missing_column_is_a_table_that_says_so() -> None:
    rows: Rows = [{"revenue": 1, "sessions": 2}]

    spec = _valid(
        widget_from_result(rows, {"type": "number", "y": ["revenue", "clicks"]}, None)
    )

    assert spec["widget"] == "tabular"
    assert "clicks" in spec["caption"]


def test_a_strip_refreshes_every_card_from_new_rows() -> None:
    rows: Rows = [{"revenue": 100, "sessions": 50}]
    spec = _valid(
        widget_from_result(rows, {"type": "number", "y": ["revenue", "sessions"]}, None)
    )

    rebuilt: dict[str, Any] = project(spec, [{"revenue": 300, "sessions": 1200}])

    assert rebuilt["value"] == "$300"
    assert rebuilt["cards"][0]["value"] == "1,200"


def test_a_single_measure_number_has_no_cards() -> None:
    rows: Rows = [{"revenue": 100}]

    spec = _valid(widget_from_result(rows, {"type": "number", "y": ["revenue"]}, None))

    assert "cards" not in spec


_SITES: Rows = [
    {"site": "emberwheel.com", "revenue": 658660, "change_pct": 0.229, "n": 4989},
    {"site": "orchidplay.net", "revenue": 583650, "change_pct": 0.249, "n": 3237},
]


def test_a_bar_detail_is_bound_and_read_per_item() -> None:
    spec = _valid(
        widget_from_result(
            _SITES,
            {"type": "bar", "x": "site", "y": ["revenue"], "detail": "change_pct"},
            None,
        )
    )

    assert spec["detail_key"] == "change_pct"
    assert spec["detail_format"] == "percent"
    assert [item["detail"] for item in spec["items"]] == [0.229, 0.249]
    assert "caption" not in spec


def test_a_bar_detail_survives_a_refresh_by_binding_keys() -> None:
    spec = _valid(
        widget_from_result(
            _SITES,
            {"type": "bar", "x": "site", "y": ["revenue"], "detail": "n"},
            None,
        )
    )

    rebuilt: dict[str, Any] = project(
        spec,
        [{"site": "emberwheel.com", "revenue": 700000, "change_pct": 0.1, "n": 5100}],
    )

    assert rebuilt["items"][0]["detail"] == 5100
    assert rebuilt["detail_key"] == "n"


def test_a_missing_detail_column_is_dropped_and_stated_with_the_bars_drawn() -> None:
    spec = _valid(
        widget_from_result(
            _SITES,
            {"type": "bar", "x": "site", "y": ["revenue"], "detail": "change"},
            None,
        )
    )

    assert spec["widget"] == "ranked_breakdown"
    assert "detail_key" not in spec
    assert spec["caption"] == "The detail column change is not in this result."


def test_a_detail_beside_several_measures_is_dropped_and_stated() -> None:
    spec = _valid(
        widget_from_result(
            _SITES,
            {
                "type": "bar",
                "x": "site",
                "y": ["revenue", "n"],
                "detail": "change_pct",
            },
            None,
        )
    )

    assert "detail_key" not in spec
    assert spec["caption"] == "The detail is not drawn beside several measures."


def test_a_text_detail_column_keeps_the_authored_counts_and_units() -> None:
    counts = "3,053 signups · 2,113 FTDs"
    rows: Rows = [
        {"squad": "Core Growth", "s2d": 0.6921, "counts": counts},
        {"squad": "South Hub", "s2d": 0.6803, "counts": None},
        {"squad": "New Markets", "s2d": 0.6703, "counts": "up"},
        {"squad": "North Hub", "s2d": 0.6468, "counts": "  "},
    ]
    spec = _valid(
        widget_from_result(
            rows, {"type": "bar", "x": "squad", "y": ["s2d"], "detail": "counts"}, None
        )
    )

    assert spec["detail_key"] == "counts"
    assert "detail_format" not in spec and "caption" not in spec
    assert [item.get("detail_text") for item in spec["items"]] == [
        counts,
        None,
        "up",
        None,
    ]
    assert all("detail" not in item for item in spec["items"])


def test_a_blank_detail_column_is_dropped_and_stated() -> None:
    rows: Rows = [{"site": "a", "revenue": 1, "note": "  "}]

    spec = _valid(
        widget_from_result(
            rows, {"type": "bar", "x": "site", "y": ["revenue"], "detail": "note"}, None
        )
    )

    assert "detail_key" not in spec
    assert spec["caption"] == "No note values to show beside the bars."


def test_a_detail_that_repeats_the_measure_is_no_detail() -> None:
    spec = _valid(
        widget_from_result(
            _SITES,
            {"type": "bar", "x": "site", "y": ["revenue"], "detail": "revenue"},
            None,
        )
    )

    assert "detail_key" not in spec
    assert "caption" not in spec


def test_a_detail_with_a_null_on_some_rows_keeps_the_rest() -> None:
    rows: Rows = [
        {"site": "a", "revenue": 2, "n": 7},
        {"site": "b", "revenue": 1, "n": None},
    ]

    spec = _valid(
        widget_from_result(
            rows, {"type": "bar", "x": "site", "y": ["revenue"], "detail": "n"}, None
        )
    )

    assert spec["items"][0]["detail"] == 7
    assert "detail" not in spec["items"][1]


def test_a_detail_on_a_line_is_ignored() -> None:
    rows: Rows = [
        {"day": "2026-08-01", "revenue": 1, "n": 2},
        {"day": "2026-08-02", "revenue": 2, "n": 3},
    ]

    spec = _valid(
        widget_from_result(
            rows, {"type": "line", "x": "day", "y": ["revenue"], "detail": "n"}, None
        )
    )

    assert spec["widget"] == "time_trend"
    assert "caption" not in spec


def test_a_bar_keeps_the_order_of_the_result_with_its_comparison_and_detail() -> None:
    rows: Rows = [
        {"site": "small", "revenue": 10, "july": 8, "n": 1},
        {"site": "big", "revenue": 90, "july": 70, "n": 2},
    ]

    spec = _valid(
        widget_from_result(
            rows,
            {
                "type": "bar",
                "x": "site",
                "y": ["revenue"],
                "compare": "july",
                "compare_label": "July",
                "detail": "n",
            },
            None,
        )
    )

    assert [item["label"] for item in spec["items"]] == ["small", "big"]
    assert [item["baseline"] for item in spec["items"]] == [8, 70]
    assert spec["comparison"]["name"] == "July"


# ---- The request says how the numbers read (y_format, detail_format) --------

_GAPS: Rows = [
    {"operator": "Goldline", "gap": -0.0784, "chg": -0.415},
    {"operator": "Oakstake", "gap": -0.017, "chg": 0.214},
]


def test_a_request_format_overrides_the_resolvers_guess_on_a_bar() -> None:
    inferred = _valid(
        widget_from_result(_GAPS, {"type": "bar", "x": "operator", "y": ["gap"]}, None)
    )
    points = _valid(
        widget_from_result(
            _GAPS,
            {
                "type": "bar",
                "x": "operator",
                "y": ["gap"],
                "y_format": "points",
                "detail": "chg",
                "detail_format": "percent",
            },
            None,
        )
    )

    assert inferred["value_format"] == "number"  # the data alone cannot say
    assert points["value_format"] == "points"
    assert points["detail_format"] == "percent"
    assert [item["value"] for item in points["items"]] == [-0.0784, -0.017]


def test_a_request_can_say_the_detail_is_a_change() -> None:
    signed = _valid(
        widget_from_result(
            _SITES,
            {
                "type": "bar",
                "x": "site",
                "y": ["revenue"],
                "detail": "change_pct",
                "detail_sign": True,
            },
            None,
        )
    )
    plain = _valid(
        widget_from_result(
            _SITES,
            {"type": "bar", "x": "site", "y": ["revenue"], "detail": "change_pct"},
            None,
        )
    )
    unsaid = _valid(
        widget_from_result(
            _SITES,
            {
                "type": "bar",
                "x": "site",
                "y": ["revenue"],
                "detail": "change_pct",
                "detail_sign": False,
            },
            None,
        )
    )

    assert signed["detail_signed"] is True
    assert "detail_signed" not in plain  # absent = today's behaviour
    assert "detail_signed" not in unsaid


def test_detail_sign_without_a_detail_adds_nothing() -> None:
    spec = _valid(
        widget_from_result(
            _SITES,
            {"type": "bar", "x": "site", "y": ["revenue"], "detail_sign": True},
            None,
        )
    )

    assert "detail_signed" not in spec


def test_a_request_can_say_money_where_the_name_does_not() -> None:
    rows: Rows = [{"site": "a", "total": 1200}, {"site": "b", "total": 800}]

    inferred = _valid(
        widget_from_result(rows, {"type": "bar", "x": "site", "y": ["total"]}, None)
    )
    said = _valid(
        widget_from_result(
            rows,
            {"type": "bar", "x": "site", "y": ["total"], "y_format": "currency"},
            None,
        )
    )

    assert inferred["value_format"] == "number"
    assert said["value_format"] == "currency"


def test_a_request_format_sets_a_lines_y_format() -> None:
    rows: Rows = [
        {"day": "2026-08-01", "gap": -0.02},
        {"day": "2026-08-02", "gap": 0.01},
    ]

    spec = _valid(
        widget_from_result(
            rows,
            {"type": "line", "x": "day", "y": ["gap"], "y_format": "points"},
            None,
        )
    )

    assert spec["y_format"] == "points"


def test_a_request_format_covers_every_line_of_a_multi_series_trend() -> None:
    rows: Rows = [
        {"day": "2026-08-01", "a": 0.1, "b": 0.2},
        {"day": "2026-08-02", "a": 0.2, "b": 0.3},
    ]

    spec = _valid(
        widget_from_result(
            rows,
            {"type": "line", "x": "day", "y": ["a", "b"], "y_format": "percent"},
            None,
        )
    )

    assert spec["y_format"] == "percent"


def test_a_request_format_sets_a_number_cards_format_and_its_strip() -> None:
    rows: Rows = [{"gap": -0.0784, "july_gap": -0.035, "other": 0.5}]

    card = _valid(
        widget_from_result(
            rows,
            {
                "type": "number",
                "y": ["gap"],
                "compare": "july_gap",
                "y_format": "points",
            },
            None,
        )
    )
    strip = _valid(
        widget_from_result(
            rows,
            {"type": "number", "y": ["gap", "other"], "y_format": "points"},
            None,
        )
    )

    assert card["format"] == "points"
    assert card["value"] == "-7.8 pts"
    assert card["comparison"]["delta"] == "-4.3 pts"
    assert strip["format"] == "points"
    assert strip["cards"][0]["format"] == "points"
    assert strip["cards"][0]["value"] == "+50.0 pts"


def test_a_percent_rate_card_still_changes_in_points() -> None:
    rows: Rows = [{"rate": 0.104, "prior": 0.075}]

    card = _valid(
        widget_from_result(
            rows,
            {
                "type": "number",
                "y": ["rate"],
                "compare": "prior",
                "y_format": "percent",
            },
            None,
        )
    )

    assert card["value"] == "10.4%"
    assert card["comparison"]["delta"].endswith("pts")


def test_an_unknown_request_format_is_ignored_for_the_resolvers() -> None:
    rows: Rows = [{"site": "a", "revenue": 10}, {"site": "b", "revenue": 5}]

    spec = _valid(
        widget_from_result(
            rows,
            {"type": "bar", "x": "site", "y": ["revenue"], "y_format": "ratio"},
            None,
        )
    )

    assert spec["value_format"] == "currency"


def test_a_points_bar_survives_a_refresh_by_binding_keys() -> None:
    spec = _valid(
        widget_from_result(
            _GAPS,
            {"type": "bar", "x": "operator", "y": ["gap"], "y_format": "points"},
            None,
        )
    )

    rebuilt: dict[str, Any] = project(
        spec,
        [
            {"operator": "Goldline", "gap": -0.1, "chg": 0},
            {"operator": "Oak", "gap": 0.02, "chg": 0},
        ],
    )

    assert rebuilt["value_format"] == "points"
    assert [item["value"] for item in rebuilt["items"]] == [-0.1, 0.02]


# --- the model's note --------------------------------------------------------


@pytest.mark.parametrize(
    "request_",
    [
        {"type": "number", "y": ["revenue"]},
        {"type": "line", "x": "day", "y": ["revenue"]},
        {"type": "bar", "x": "day", "y": ["revenue"]},
        {"type": "table"},
        {},  # no chart named: the shape picks one, the note still shows
    ],
)
def test_the_note_is_kept_as_written_on_every_family(
    request_: dict[str, Any],
) -> None:
    rows: Rows = [{"day": date(2026, 3, 1), "revenue": 5}]
    note = "Share of 13,152 signups"
    chart = {**request_, "note": note}

    spec = _valid(widget_from_result(rows, chart, None))

    assert spec["note"] == note


def test_the_note_survives_a_refresh() -> None:
    rows: Rows = [{"day": date(2026, 3, 1), "revenue": 5}]
    spec = _valid(
        widget_from_result(
            rows, {"type": "number", "y": ["revenue"], "note": "In dollars"}, None
        )
    )

    assert project(spec, [{"day": date(2026, 3, 2), "revenue": 9}])["note"] == (
        "In dollars"
    )


def test_a_note_rides_a_table_that_replaced_a_chart() -> None:
    spec = _valid(
        widget_from_result(
            _by_region(),
            {"type": "number", "y": ["revenue"], "note": "Revenue by region"},
            None,
        )
    )

    assert spec["widget"] == "tabular"
    assert spec["note"] == "Revenue by region"


def test_no_note_leaves_the_spec_without_one() -> None:
    spec = _valid(
        widget_from_result([{"revenue": 5}], {"type": "number", "y": ["revenue"]}, None)
    )

    assert "note" not in spec


# --- the model names its measures (AV-13) -----------------------------------


def test_a_strip_card_is_named_as_the_model_said() -> None:
    rows: Rows = [{"revenue": 120, "ftd": 50, "august_signups": 9}]

    spec = _valid(
        widget_from_result(
            rows,
            {
                "type": "number",
                "y": ["revenue", "ftd", "august_signups"],
                "labels": ["", "First-time deposits", None],
            },
            None,
        )
    )

    # "" and null keep the column's own name; the model's text is as written.
    assert spec["label"] == "Revenue"
    assert [card["label"] for card in spec["cards"]] == [
        "First-time deposits",
        "August Signups",
    ]


def test_a_lone_cards_title_still_wins_over_its_label() -> None:
    rows: Rows = [{"ftd": 50}]

    titled = _valid(
        widget_from_result(
            rows,
            {"type": "number", "y": ["ftd"], "labels": ["First-time deposits"]},
            "Deposits",
        )
    )
    untitled = _valid(
        widget_from_result(
            rows,
            {"type": "number", "y": ["ftd"], "labels": ["First-time deposits"]},
            None,
        )
    )

    assert titled["label"] == "Deposits"
    assert untitled["label"] == "First-time deposits"


def test_a_line_series_is_named_as_the_model_said() -> None:
    spec = _valid(
        widget_from_result(
            _daily(),
            {"type": "line", "x": "day", "y": ["revenue"], "labels": ["Daily revenue"]},
            None,
        )
    )

    assert spec["series"]["name"] == "Daily revenue"


def test_a_bar_measure_is_named_as_the_model_said() -> None:
    spec = _valid(
        widget_from_result(
            _by_region(),
            {"type": "bar", "x": "region", "y": ["revenue"], "labels": ["Net revenue"]},
            None,
        )
    )

    assert spec["x_label"] == "Net revenue"


def test_labels_are_optional_and_a_bare_name_names_the_first_measure() -> None:
    plain = _valid(
        widget_from_result(
            _by_region(), {"type": "bar", "x": "region", "y": ["revenue"]}, None
        )
    )
    bare = _valid(
        widget_from_result(
            _by_region(),
            {"type": "bar", "x": "region", "y": ["revenue"], "labels": "Net revenue"},
            None,
        )
    )

    assert plain["x_label"] == "Revenue"
    assert bare["x_label"] == "Net revenue"


def test_grouped_bars_are_named_per_measure() -> None:
    rows: Rows = [{"region": "Europe", "revenue": 120, "cost": 80}]

    spec = _valid(
        widget_from_result(
            rows,
            {
                "type": "bar",
                "x": "region",
                "y": ["revenue", "cost"],
                "labels": ["", "Spend"],
            },
            None,
        )
    )

    assert [entry["name"] for entry in spec["items"][0]["series"]] == [
        "Revenue",
        "Spend",
    ]
