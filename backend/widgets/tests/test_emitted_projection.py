"""Tests for chart projection policy: charts drawn from query results.

Chat charts (time_trend@1, ranked_breakdown@1, single_number@1) are painted from
the SQL run's full retained rows through the model's declared bindings, never from
the numbers the model hand-writes. Authored points and items serve as display
hints (e.g. x labels), but values always come from query rows.
"""

from __future__ import annotations

from decimal import Decimal
from typing import cast

import pytest

from backend.shared.errors import PinResultEmptyError
from backend.widgets.emitted import project_emitted_widget
from backend.widgets.projection import project
from backend.widgets.registry import WidgetRegistry


def test_authored_7_point_trend_with_31_rows_projects_all_31_points() -> None:
    # 7 authored points with custom x labels (like "Aug 1", "Aug 5", etc.)
    authored_points = [
        {"x": f"Aug {day}", "y": day * 100} for day in (1, 5, 10, 15, 20, 25, 31)
    ]
    spec = {
        "widget": "time_trend",
        "version": 1,
        "eyebrow": "August Revenue",
        "title": "Daily Total Revenue",
        "x_label": "Date",
        "y_label": "Revenue",
        "x_key": "date",
        "y_format": "currency",
        "series": {
            "name": "Revenue",
            "value_key": "revenue",
            "points": authored_points,
        },
    }
    # 31 query result rows
    rows: list[dict[str, object]] = [
        {"date": f"2026-08-{day:02d}", "revenue": Decimal(str(day * 1000))}
        for day in range(1, 32)
    ]

    projected = project_emitted_widget(spec, rows)

    assert projected is not None
    assert projected["widget"] == "time_trend"
    series = cast(dict[str, object], projected["series"])
    points = cast(list[dict[str, object]], series["points"])
    assert len(points) == 31
    # Check that points are in row order and values come from query rows, not authored
    for day in range(1, 32):
        pt = points[day - 1]
        assert pt["y"] == day * 1000
    WidgetRegistry().parse(projected)


def test_authored_x_labels_reused_when_matching_result_display() -> None:
    spec = {
        "widget": "time_trend",
        "version": 1,
        "eyebrow": "Trend",
        "title": "Revenue",
        "x_label": "Date",
        "y_label": "Revenue",
        "x_key": "date",
        "y_format": "currency",
        "series": {
            "name": "Revenue",
            "value_key": "revenue",
            "points": [
                {"x": "Day 1", "y": 999},
                {"x": "Day 2", "y": 888},
            ],
        },
    }
    # Result has matching "Day 1" and "Day 2" labels, but different row values
    rows: list[dict[str, object]] = [
        {"date": "Day 1", "revenue": 10},
        {"date": "Day 2", "revenue": 20},
        {"date": "Day 3", "revenue": 30},
    ]

    projected = project_emitted_widget(spec, rows)

    assert projected is not None
    series = cast(dict[str, object], projected["series"])
    points = cast(list[dict[str, object]], series["points"])
    assert len(points) == 3
    assert points[0] == {"x": "Day 1", "y": 10}
    assert points[1] == {"x": "Day 2", "y": 20}
    assert points[2] == {"x": "Day 3", "y": 30}


def test_ranked_breakdown_single_and_multi_series_projects_all_rows() -> None:
    # Single-series breakdown: authored spec had 2 items, rows have 5 items
    single_spec = {
        "widget": "ranked_breakdown",
        "version": 1,
        "eyebrow": "Regions",
        "title": "Revenue by Region",
        "x_label": "Revenue",
        "label_key": "region",
        "value_key": "revenue",
        "value_format": "currency",
        "items": [
            {"label": "US", "value": 100},
            {"label": "EU", "value": 80},
        ],
    }
    single_rows: list[dict[str, object]] = [
        {"region": "US", "revenue": 1000},
        {"region": "EU", "revenue": 800},
        {"region": "APAC", "revenue": 600},
        {"region": "LATAM", "revenue": 400},
        {"region": "AFRICA", "revenue": 200},
    ]
    single_projected = project_emitted_widget(single_spec, single_rows)
    assert single_projected is not None
    items = cast(list[dict[str, object]], single_projected["items"])
    assert len(items) == 5
    assert [it["label"] for it in items] == ["US", "EU", "APAC", "LATAM", "AFRICA"]
    assert [it["value"] for it in items] == [1000, 800, 600, 400, 200]
    WidgetRegistry().parse(single_projected)

    # Multi-series breakdown
    multi_spec = {
        "widget": "ranked_breakdown",
        "version": 1,
        "eyebrow": "Funnel",
        "title": "Funnel by Operator",
        "x_label": "Count",
        "label_key": "operator",
        "items": [
            {
                "label": "Op1",
                "series": [
                    {"name": "Signups", "value": 5, "value_key": "signups"},
                    {"name": "FTDs", "value": 1, "value_key": "ftds"},
                ],
            }
        ],
    }
    multi_rows: list[dict[str, object]] = [
        {"operator": "Op1", "signups": 100, "ftds": 20},
        {"operator": "Op2", "signups": 80, "ftds": 15},
        {"operator": "Op3", "signups": 60, "ftds": 10},
    ]
    multi_projected = project_emitted_widget(multi_spec, multi_rows)
    assert multi_projected is not None
    multi_items = cast(list[dict[str, object]], multi_projected["items"])
    assert len(multi_items) == 3
    assert multi_items[0]["label"] == "Op1"
    series_0 = cast(list[dict[str, object]], multi_items[0]["series"])
    assert series_0[0]["value"] == 100
    assert series_0[1]["value"] == 20
    WidgetRegistry().parse(multi_projected)


def test_comparison_from_second_run_uses_comparison_rows() -> None:
    spec = {
        "widget": "time_trend",
        "version": 1,
        "eyebrow": "Revenue",
        "title": "Daily Revenue vs Prior",
        "x_label": "Date",
        "y_label": "Revenue",
        "x_key": "day",
        "y_format": "currency",
        "series": {
            "name": "Current",
            "value_key": "revenue",
            "points": [{"x": "2026-08-01", "y": 100}],
        },
        "comparison": {
            "name": "Prior",
            "baseline_key": "prior_revenue",
            "points": [{"x": "2026-08-01", "y": 90}],
        },
    }
    # Primary rows have 'day' and 'revenue', but lack 'prior_revenue'
    primary_rows: list[dict[str, object]] = [
        {"day": "2026-08-01", "revenue": 1000},
        {"day": "2026-08-02", "revenue": 1200},
    ]
    # Comparison rows have 'day' and 'prior_revenue'
    comparison_rows: list[dict[str, object]] = [
        {"day": "2026-08-01", "prior_revenue": 900},
        {"day": "2026-08-02", "prior_revenue": 1100},
    ]

    projected = project_emitted_widget(
        spec, primary_rows, comparison_rows=comparison_rows
    )

    assert projected is not None
    series = cast(dict[str, object], projected["series"])
    points = cast(list[dict[str, object]], series["points"])
    assert [p["y"] for p in points] == [1000, 1200]
    comparison = cast(dict[str, object], projected["comparison"])
    cmp_points = cast(list[dict[str, object]], comparison["points"])
    assert [p["y"] for p in cmp_points] == [900, 1100]
    WidgetRegistry().parse(projected)


def test_null_y_days_are_skipped_in_trend_projection() -> None:
    # Single-series trend with null days
    spec = {
        "widget": "time_trend",
        "version": 1,
        "eyebrow": "Daily",
        "title": "Revenue with Gaps",
        "x_label": "Day",
        "y_label": "Revenue",
        "x_key": "day",
        "y_format": "currency",
        "series": {
            "name": "Revenue",
            "value_key": "revenue",
            "points": [{"x": "2026-08-01", "y": 100}],
        },
    }
    rows: list[dict[str, object]] = [
        {"day": "2026-08-01", "revenue": 100},
        {"day": "2026-08-02", "revenue": None},
        {"day": "2026-08-03", "revenue": 300},
        {"day": "2026-08-04", "revenue": None},
        {"day": "2026-08-05", "revenue": 500},
    ]

    projected = project(spec, rows)
    series = cast(dict[str, object], projected["series"])
    points = cast(list[dict[str, object]], series["points"])
    assert len(points) == 3
    assert [p["x"] for p in points] == ["2026-08-01", "2026-08-03", "2026-08-05"]
    assert [p["y"] for p in points] == [100, 300, 500]

    # If all points in a series are null, it raises PinResultEmptyError
    all_null_rows: list[dict[str, object]] = [
        {"day": "2026-08-01", "revenue": None},
        {"day": "2026-08-02", "revenue": None},
    ]
    with pytest.raises(PinResultEmptyError):
        project(spec, all_null_rows)


def _two_series_trend_spec() -> dict[str, object]:
    return {
        "widget": "time_trend",
        "version": 1,
        "eyebrow": "Funnel",
        "title": "Funnel Trend",
        "x_label": "Day",
        "y_label": "Count",
        "x_key": "day",
        "series": [
            {
                "name": "Clicks",
                "value_key": "clicks",
                "points": [{"x": "2026-08-01", "y": 10}],
            },
            {
                "name": "Signups",
                "value_key": "signups",
                "points": [{"x": "2026-08-01", "y": 2}],
            },
        ],
    }


def test_multi_series_trend_keeps_a_row_where_one_series_is_null() -> None:
    rows: list[dict[str, object]] = [
        {"day": "2026-08-01", "clicks": 100, "signups": 20},
        {"day": "2026-08-02", "clicks": 150, "signups": None},
        {"day": "2026-08-03", "clicks": 200, "signups": 40},
    ]

    projected = project(_two_series_trend_spec(), rows)
    series_list = cast(list[dict[str, object]], projected["series"])
    clicks_pts = cast(list[dict[str, object]], series_list[0]["points"])
    signups_pts = cast(list[dict[str, object]], series_list[1]["points"])

    # Every series keeps every x, so they still share an axis; the missing value
    # stays a null the renderer draws around instead of a row lost to both.
    assert [p["x"] for p in clicks_pts] == ["2026-08-01", "2026-08-02", "2026-08-03"]
    assert [p["x"] for p in signups_pts] == ["2026-08-01", "2026-08-02", "2026-08-03"]
    assert [p["y"] for p in clicks_pts] == [100, 150, 200]
    assert [p["y"] for p in signups_pts] == [20, None, 40]


def test_two_periods_in_disjoint_columns_keep_all_their_points() -> None:
    """`current_*` and `previous_*` columns keyed by week: each is null on the
    other period's weeks. The chart gets both series, not one straddling week."""
    spec = _two_series_trend_spec()
    series = cast(list[dict[str, object]], spec["series"])
    series[0]["value_key"] = "current"
    series[1]["value_key"] = "previous"
    rows: list[dict[str, object]] = [
        {"day": "2026-06-29", "current": None, "previous": 5},
        {"day": "2026-07-06", "current": None, "previous": 6},
        {"day": "2026-07-27", "current": 7, "previous": None},
        {"day": "2026-08-03", "current": 8, "previous": None},
    ]

    projected = project(spec, rows)
    points = [
        cast(list[dict[str, object]], entry["points"])
        for entry in cast(list[dict[str, object]], projected["series"])
    ]

    assert [p["y"] for p in points[0]] == [None, None, 7, 8]
    assert [p["y"] for p in points[1]] == [5, 6, None, None]
    assert [p["x"] for p in points[0]] == [p["x"] for p in points[1]]


def test_a_row_where_every_series_is_null_is_skipped_and_a_dead_series_fails() -> None:
    rows: list[dict[str, object]] = [
        {"day": "2026-08-01", "clicks": 100, "signups": None},
        {"day": "2026-08-02", "clicks": None, "signups": None},
        {"day": "2026-08-03", "clicks": 200, "signups": None},
    ]

    with pytest.raises(PinResultEmptyError):
        project(_two_series_trend_spec(), rows)

    rows[0]["signups"] = 1
    projected = project(_two_series_trend_spec(), rows)
    first = cast(list[dict[str, object]], projected["series"])[0]
    assert [p["x"] for p in cast(list[dict[str, object]], first["points"])] == [
        "2026-08-01",
        "2026-08-03",
    ]
    WidgetRegistry().parse(projected)


def test_spec_drawn_points_disagree_with_bindings_renders_bound_rows() -> None:
    # 1. Single-series trend: authored points say 999, query result says 42
    trend_spec = {
        "widget": "time_trend",
        "version": 1,
        "eyebrow": "Trend",
        "title": "Revenue",
        "x_label": "Day",
        "y_label": "Revenue",
        "x_key": "day",
        "y_format": "currency",
        "series": {
            "name": "Revenue",
            "value_key": "revenue",
            "points": [{"x": "Day 1", "y": 999}],
        },
    }
    trend_rows = [{"day": "Day 1", "revenue": 42}]
    trend_proj = project_emitted_widget(trend_spec, trend_rows)
    assert trend_proj is not None
    assert cast(dict, trend_proj["series"])["points"][0]["y"] == 42

    # 2. Multi-series trend: authored points disagree
    multi_trend_spec = {
        "widget": "time_trend",
        "version": 1,
        "eyebrow": "Trend",
        "title": "Funnel",
        "x_label": "Day",
        "y_label": "Count",
        "x_key": "day",
        "series": [
            {
                "name": "Clicks",
                "value_key": "clicks",
                "points": [{"x": "Day 1", "y": 999}],
            },
            {
                "name": "Signups",
                "value_key": "signups",
                "points": [{"x": "Day 1", "y": 888}],
            },
        ],
    }
    multi_trend_rows = [{"day": "Day 1", "clicks": 50, "signups": 10}]
    multi_proj = project_emitted_widget(multi_trend_spec, multi_trend_rows)
    assert multi_proj is not None
    series = cast(list[dict], multi_proj["series"])
    assert series[0]["points"][0]["y"] == 50
    assert series[1]["points"][0]["y"] == 10

    # 3. Ranked breakdown: authored values disagree
    ranked_spec = {
        "widget": "ranked_breakdown",
        "version": 1,
        "eyebrow": "Ranking",
        "title": "By Country",
        "x_label": "Revenue",
        "label_key": "country",
        "value_key": "revenue",
        "value_format": "currency",
        "items": [{"label": "US", "value": 9999}],
    }
    ranked_rows = [{"country": "US", "revenue": 123}]
    ranked_proj = project_emitted_widget(ranked_spec, ranked_rows)
    assert ranked_proj is not None
    assert cast(list[dict], ranked_proj["items"])[0]["value"] == 123

    # 4. KPI: authored value says $999, query says 50
    kpi_spec = {
        "widget": "single_number",
        "version": 1,
        "eyebrow": "Metric",
        "label": "Total FTDs",
        "value": "$999",
        "value_key": "ftds",
        "format": "number",
    }
    kpi_rows: list[dict[str, object]] = [{"ftds": 50}]
    kpi_proj = project_emitted_widget(kpi_spec, kpi_rows)
    assert kpi_proj is not None
    assert kpi_proj["value"] == "50"
