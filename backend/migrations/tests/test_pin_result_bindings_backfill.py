"""What the 0038 backfill will and will not claim to have proven.

This is one-shot code that rewrites every pre-v4 pin in place, so the risk is
not that it fails — it is that it succeeds with the wrong column and a tile
quietly starts showing a different number. These tests are all about the
refusals: the derivation may only bind a column that uniquely reproduces what
the widget already displays, and must leave the pin untouched otherwise.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType
from typing import Any


def _load() -> ModuleType:
    path = (
        Path(__file__).resolve().parents[1] / "versions" / "0038_pin_result_bindings.py"
    )
    spec = importlib.util.spec_from_file_location("backfill_0038", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


backfill = _load()


def _kpi(**overrides: Any) -> dict[str, Any]:
    spec: dict[str, Any] = {
        "widget": "single_number",
        "version": 1,
        "eyebrow": "Last 30 days",
        "label": "FTDs",
        "value": "101",
    }
    spec.update(overrides)
    return spec


# --------------------------------------------------------------------------
# What it can prove.
# --------------------------------------------------------------------------


def test_a_kpi_binds_the_column_that_reproduces_its_headline() -> None:
    bound = backfill._bind(_kpi(), [{"total_clicks": 30560, "total_ftds": 101}])

    assert bound is not None
    assert bound["value_key"] == "total_ftds"
    assert bound["format"] == "number"


def test_a_currency_kpi_records_the_format_its_display_implies() -> None:
    bound = backfill._bind(_kpi(value="$30,560"), [{"revenue": 30560}])

    assert bound is not None
    assert bound["format"] == "currency"


def test_a_rounded_rate_still_binds_to_the_column_it_rounds_from() -> None:
    """0.00412 is 0.00412305246175069952 as displayed, and refusing that left
    every rate KPI unbound for a purely cosmetic reason."""
    bound = backfill._bind(
        _kpi(value="0.00412"), [{"c2d_rate": "0.00412305246175069952"}]
    )

    assert bound is not None
    assert bound["value_key"] == "c2d_rate"


def test_a_date_kpi_binds_the_date_column() -> None:
    bound = backfill._bind(_kpi(value="2026-06-10"), [{"latest_date": "2026-06-10"}])

    assert bound is not None
    assert bound["value_key"] == "latest_date"


def test_a_midnight_timestamp_is_the_same_claim_as_its_date() -> None:
    bound = backfill._bind(
        _kpi(value="2026-05-12"), [{"period_start": "2026-05-12 00:00:00"}]
    )

    assert bound is not None
    assert bound["value_key"] == "period_start"


def test_a_trend_binds_its_axis_and_series_from_the_points_it_drew() -> None:
    spec = {
        "widget": "time_trend",
        "version": 1,
        "eyebrow": "Daily",
        "title": "Clicks",
        "x_label": "Date",
        "y_label": "Clicks",
        "series": {
            "name": "Clicks",
            "points": [{"x": "Jan 1", "y": 190}, {"x": "Jan 2", "y": 205}],
        },
    }

    bound = backfill._bind(
        spec,
        [
            {"day": "Jan 1", "total_clicks": 190, "total_ftds": 3},
            {"day": "Jan 2", "total_clicks": 205, "total_ftds": 4},
        ],
    )

    assert bound is not None
    assert bound["x_key"] == "day"
    assert bound["series"]["value_key"] == "total_clicks"


def test_a_rate_trend_binds_through_the_precision_json_dropped() -> None:
    """The widget froze `0.017699115044247787`; the cell holds twenty digits.

    Every rate tile on the daily-conversion dashboard is shaped like this, and
    demanding exact decimal equality left all of them unbound over digits the
    frozen point could never have carried.
    """
    spec = {
        "widget": "time_trend",
        "version": 1,
        "eyebrow": "Daily",
        "title": "C2D rate",
        "x_label": "Date",
        "y_label": "Rate",
        "series": {
            "name": "C2D rate",
            "points": [
                {"x": "2026-01-02", "y": 0.017699115044247787},
                {"x": "2026-01-03", "y": 0.0041230524617507},
            ],
        },
    }

    bound = backfill._bind(
        spec,
        [
            {"date": "2026-01-02", "c2d_rate": "0.01769911504424778761", "ftds": 8},
            {"date": "2026-01-03", "c2d_rate": "0.00412305246175069952", "ftds": 2},
        ],
    )

    assert bound is not None
    assert bound["x_key"] == "date"
    assert bound["series"]["value_key"] == "c2d_rate"


def test_a_breakdown_binds_its_label_and_value() -> None:
    spec = {
        "widget": "ranked_breakdown",
        "version": 1,
        "eyebrow": "Top",
        "title": "Operators",
        "x_label": "FTDs",
        "items": [{"label": "WCINO", "value": 17}, {"label": "LKRBL", "value": 16}],
    }

    bound = backfill._bind(
        spec,
        [
            {"operator": "WCINO", "total_ftds": 17, "clicks": 900},
            {"operator": "LKRBL", "total_ftds": 16, "clicks": 800},
        ],
    )

    assert bound is not None
    assert bound["label_key"] == "operator"
    assert bound["value_key"] == "total_ftds"


# --------------------------------------------------------------------------
# What it refuses. Each of these would otherwise be a silent wrong column.
# --------------------------------------------------------------------------


def test_two_columns_carrying_the_same_value_prove_nothing() -> None:
    assert backfill._bind(_kpi(), [{"total_ftds": 101, "ftds_again": 101}]) is None


def test_a_headline_no_column_reproduces_is_left_alone() -> None:
    assert backfill._bind(_kpi(value="999"), [{"total_ftds": 101}]) is None


def test_a_kpi_over_several_rows_is_left_alone() -> None:
    """Which row was the headline is exactly what a pre-v4 spec never recorded."""
    spec = _kpi(value="87")
    rows = [{"month": "Apr", "total_ftds": 94}, {"month": "May", "total_ftds": 87}]

    assert backfill._bind(spec, rows) is None


def test_a_comparison_whose_headline_is_not_a_number_is_left_alone() -> None:
    """A tile labelled "Total orders" displaying a timestamp: binding it
    faithfully would record a projection that can never compute its delta."""
    spec = _kpi(
        value="2026-04-01 00:00:00+00:00",
        label="Total orders",
        comparison={"direction": "up", "delta": "5", "label": "vs. prior"},
    )

    assert (
        backfill._bind(spec, [{"month": "2026-04-01 00:00:00+00:00", "n": 5}]) is None
    )


def test_a_trend_whose_points_do_not_line_up_with_the_rows_is_left_alone() -> None:
    spec = {
        "widget": "time_trend",
        "version": 1,
        "eyebrow": "Daily",
        "title": "Clicks",
        "x_label": "Date",
        "y_label": "Clicks",
        "series": {"name": "Clicks", "points": [{"x": "Jan 1", "y": 190}]},
    }

    assert (
        backfill._bind(
            spec, [{"day": "Jan 1", "clicks": 190}, {"day": "Jan 2", "clicks": 205}]
        )
        is None
    )


def test_an_already_bound_pin_is_not_touched() -> None:
    assert backfill._bind(_kpi(value_key="total_ftds"), [{"total_ftds": 101}]) is None


def test_two_series_never_bind_to_the_same_column() -> None:
    spec = {
        "widget": "time_trend",
        "version": 1,
        "eyebrow": "Daily",
        "title": "Funnel",
        "x_label": "Date",
        "y_label": "Count",
        "series": [
            {"name": "Clicks", "points": [{"x": "Jan 1", "y": 190}]},
            {"name": "Signups", "points": [{"x": "Jan 1", "y": 190}]},
        ],
    }

    assert backfill._bind(spec, [{"day": "Jan 1", "clicks": 190}]) is None
