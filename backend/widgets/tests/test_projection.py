"""What `project(spec, rows)` will and will not do.

The tests are written against the two properties the module exists to hold:
a declared key is read exactly, and an undeclared or unresolvable one fails
loudly instead of finding a substitute. The second half matters more than the
first — every defect this replaces was a stage quietly picking a plausible
column and painting a confident wrong number.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from backend.shared.errors import PinDataShapeMismatchError, PinResultEmptyError
from backend.widgets.projection import UnboundWidgetError, project


def _kpi(**overrides: object) -> dict[str, object]:
    spec: dict[str, object] = {
        "widget": "single_number",
        "version": 1,
        "eyebrow": "Last 30 days",
        "label": "First time depositors",
        "value": "101",
        "value_key": "total_ftds",
        "format": "number",
    }
    spec.update(overrides)
    return spec


def _trend(**overrides: object) -> dict[str, object]:
    spec: dict[str, object] = {
        "widget": "time_trend",
        "version": 1,
        "eyebrow": "Daily",
        "title": "Daily clicks",
        "x_label": "Date",
        "y_label": "Clicks",
        "x_key": "day",
        "series": {
            "name": "Clicks",
            "value_key": "total_clicks",
            "points": [{"x": "Jan 1", "y": 1}],
        },
    }
    spec.update(overrides)
    return spec


def _breakdown(**overrides: object) -> dict[str, object]:
    spec: dict[str, object] = {
        "widget": "ranked_breakdown",
        "version": 1,
        "eyebrow": "Top operators",
        "title": "Operators by FTDs",
        "x_label": "FTDs",
        "label_key": "operator",
        "value_key": "total_ftds",
        "items": [{"label": "seed", "value": 1}],
    }
    spec.update(overrides)
    return spec


# --------------------------------------------------------------------------
# It reads the column it was told to read.
# --------------------------------------------------------------------------


def test_a_kpi_reads_the_column_it_named() -> None:
    result = project(_kpi(), [{"total_clicks": 30560, "total_ftds": 101}])

    assert result["value"] == "101"


def test_a_kpi_is_not_swayed_by_column_order() -> None:
    """The whole point of a key: position stops meaning anything."""
    first = project(_kpi(), [{"total_ftds": 101, "total_clicks": 30560}])
    reordered = project(_kpi(), [{"total_clicks": 30560, "total_ftds": 101}])

    assert first["value"] == reordered["value"] == "101"


def test_a_kpi_ignores_columns_it_did_not_ask_for() -> None:
    result = project(
        _kpi(),
        [{"total_ftds": 101, "total_clicks": 30560, "signups": 336, "day": "Jun 10"}],
    )

    assert result["value"] == "101"


def test_a_kpi_formats_by_its_declared_format_not_its_frozen_string() -> None:
    """After a refresh there is no display string left to sniff — only `format`."""
    result = project(
        _kpi(value="1", format="currency", value_key="revenue"),
        [{"revenue": 30560}],
    )

    assert result["value"] == "$30,560"


def test_a_compact_kpi_value_stays_compact_after_refresh() -> None:
    """P9 defect: a KPI authored as "$4.94M" must not silently expand to full
    precision on a deterministic refresh of the identical underlying number
    — even though a *fresh* currency render otherwise always prefers full
    money (`test_currency_is_full_money_not_compact`)."""
    result = project(
        _kpi(value="$4.94M", format="currency", value_key="revenue"),
        [{"revenue": Decimal("4942150.43")}],
    )

    assert result["value"] == "$4.94M"


def test_a_full_precision_kpi_value_stays_full_precision_after_refresh() -> None:
    """The other half of the same rule: an authored full-precision value is
    never compacted just because the number happens to be large."""
    result = project(
        _kpi(value="$4,942,150.43", format="currency", value_key="revenue"),
        [{"revenue": Decimal("4942150.43")}],
    )

    assert result["value"] == "$4,942,150.43"


def test_a_compact_plain_number_kpi_stays_compact_with_no_currency_prefix() -> None:
    result = project(
        _kpi(value="4.9M", format="number", value_key="signups"),
        [{"signups": Decimal("4942150")}],
    )

    assert result["value"] == "4.94M"


def test_a_kpi_comparison_reads_its_baseline_column() -> None:
    result = project(
        _kpi(
            comparison={
                "direction": "up",
                "delta": "94",
                "label": "vs. prior period",
                "baseline_key": "prior_ftds",
            }
        ),
        [{"total_ftds": 101, "prior_ftds": 94}],
    )

    comparison = result["comparison"]
    assert isinstance(comparison, dict)
    assert comparison["direction"] == "up"


def test_a_falling_kpi_comparison_reports_down() -> None:
    result = project(
        _kpi(
            value="87",
            comparison={
                "direction": "up",
                "delta": "94",
                "label": "vs. prior period",
                "baseline_key": "prior_ftds",
            },
        ),
        [{"total_ftds": 87, "prior_ftds": 94}],
    )

    comparison = result["comparison"]
    assert isinstance(comparison, dict)
    assert comparison["direction"] == "down"


@pytest.mark.parametrize(
    ("displayed", "primary", "baseline", "expected"),
    [
        ("+$488K", Decimal("1488228"), Decimal("1000000"), "+$488.23K"),
        ("+$2M", Decimal("3000000"), Decimal("1000000"), "+$2M"),
        ("+$1B", Decimal("1500000000"), Decimal("500000000"), "+$1B"),
    ],
)
def test_a_kpi_delta_preserves_its_compact_magnitude_suffix(
    displayed: str,
    primary: Decimal,
    baseline: Decimal,
    expected: str,
) -> None:
    result = project(
        _kpi(
            value="$0",
            value_key="revenue",
            format="currency",
            comparison={
                "direction": "up",
                "delta": displayed,
                "label": "vs. prior period",
                "baseline_key": "prior_revenue",
            },
        ),
        [{"revenue": primary, "prior_revenue": baseline}],
    )

    comparison = result["comparison"]
    assert isinstance(comparison, dict)
    assert comparison["delta"] == expected


def test_a_compact_delta_remains_suffix_safe_after_refresh_data_moves() -> None:
    first = project(
        _kpi(
            value="$0",
            value_key="revenue",
            format="currency",
            comparison={
                "direction": "up",
                "delta": "+$488K",
                "label": "vs. prior period",
                "baseline_key": "prior_revenue",
            },
        ),
        [{"revenue": 1_488_228, "prior_revenue": 1_000_000}],
    )

    refreshed = project(first, [{"revenue": 3_000_000, "prior_revenue": 1_000_000}])

    comparison = refreshed["comparison"]
    assert isinstance(comparison, dict)
    assert comparison["delta"] == "+$2M"


def test_a_percent_kpi_delta_renders_the_difference_in_percentage_points() -> None:
    result = project(
        _kpi(
            value="0%",
            value_key="conversion_rate",
            format="percent",
            comparison={
                "direction": "up",
                "delta": "+0.08 pp",
                "label": "vs. prior period",
                "baseline_key": "prior_conversion_rate",
            },
        ),
        [
            {
                "conversion_rate": Decimal("0.0041"),
                "prior_conversion_rate": Decimal("0.0033"),
            }
        ],
    )

    comparison = result["comparison"]
    assert isinstance(comparison, dict)
    assert comparison["delta"] == "+0.08 pp"


def test_a_percent_kpi_pts_pill_keeps_points_and_relative_change() -> None:
    """Live Keep 422: conversion 0.36% with sage ``+0.10 pts (+35.7%)``.

    ``pts`` is percentage points, not a raw fraction. The parenthetical `%`
    next to it is relative change, not a second copy of the point gap.
    Treating either as the other rewrote the pill to ``+0.00 pts (+0.10%)``
    and freeze refused a number the reader had already seen.
    """
    result = project(
        _kpi(
            value="0.36%",
            value_key="conversion_rate",
            format="percent",
            comparison={
                "direction": "up",
                "delta": "+0.10 pts (+35.7%)",
                "label": "vs prior 7 days",
                "baseline_key": "prior_conversion_rate",
            },
        ),
        [
            {
                "conversion_rate": Decimal("0.0036"),
                "prior_conversion_rate": Decimal("0.0026"),
            }
        ],
    )

    assert result["value"] == "0.36%"
    comparison = result["comparison"]
    assert isinstance(comparison, dict)
    assert comparison["direction"] == "up"
    assert comparison["delta"] == "+0.10 pts (+38.5%)"


def test_a_percent_kpi_points_unit_still_renders_percentage_points() -> None:
    result = project(
        _kpi(
            value="0%",
            value_key="conversion_rate",
            format="percent",
            comparison={
                "direction": "up",
                "delta": "+0.08 points",
                "label": "vs. prior period",
                "baseline_key": "prior_conversion_rate",
            },
        ),
        [
            {
                "conversion_rate": Decimal("0.0041"),
                "prior_conversion_rate": Decimal("0.0033"),
            }
        ],
    )

    comparison = result["comparison"]
    assert isinstance(comparison, dict)
    assert comparison["delta"] == "+0.08 points"


def test_a_kpi_keeps_its_number_when_the_comparison_baseline_is_null() -> None:
    """A null prior is a missing pill, not a missing KPI.

    Live Daily KPI tiles computed current and prior in one SELECT. After the
    date chip injected the current window, ``prior_*`` was NULL. Projection
    used to treat that as a shape mismatch and the builder degraded a valid
    Number into a one-row table.
    """
    result = project(
        _kpi(
            comparison={
                "direction": "up",
                "delta": "+0%",
                "label": "vs. prior period",
                "baseline_key": "prior_ftds",
            }
        ),
        [{"total_ftds": 101, "prior_ftds": None}],
    )

    assert result["widget"] == "single_number"
    assert result["value"] == "101"
    assert "comparison" not in result


def test_a_null_comparison_is_omitted_not_painted() -> None:
    """A missing comparison is not a vs/yoy widget.

    Dumping the Pydantic default stored ``"comparison": null`` and made a
    recovered SUM KPI look like a period comparison.
    """
    result = project(_kpi(comparison=None), [{"total_ftds": 101}])

    assert result["widget"] == "single_number"
    assert result["value"] == "101"
    assert "comparison" not in result


def test_a_kpi_comparison_still_refuses_a_missing_baseline_column() -> None:
    """A null prior is droppable; a baseline the result never returned is not."""
    with pytest.raises(PinDataShapeMismatchError) as caught:
        project(
            _kpi(
                comparison={
                    "direction": "up",
                    "delta": "+0%",
                    "label": "vs. prior period",
                    "baseline_key": "prior_ftds",
                }
            ),
            [{"total_ftds": 101}],
        )

    assert "'prior_ftds'" in str(caught.value)


def test_a_trend_reads_its_axis_and_series_by_key() -> None:
    result = project(
        _trend(),
        [
            {"day": "Jan 1", "total_clicks": 190, "total_ftds": 3},
            {"day": "Jan 2", "total_clicks": 205, "total_ftds": 4},
        ],
    )

    series = result["series"]
    assert isinstance(series, dict)
    assert series["points"] == [
        {"x": "Jan 1", "y": 190},
        {"x": "Jan 2", "y": 205},
    ]


def test_a_metrics_first_result_still_reads_by_key() -> None:
    """The measure coming first in the projection used to make it the x axis."""
    result = project(
        _trend(),
        [{"total_clicks": 190, "day": "Jan 1"}, {"total_clicks": 205, "day": "Jan 2"}],
    )

    series = result["series"]
    assert isinstance(series, dict)
    assert series["points"] == [
        {"x": "Jan 1", "y": 190},
        {"x": "Jan 2", "y": 205},
    ]


def test_each_trend_series_reads_its_own_column() -> None:
    result = project(
        _trend(
            series=[
                {
                    "name": "Clicks",
                    "value_key": "clicks",
                    "points": [{"x": "a", "y": 1}],
                },
                {"name": "FTDs", "value_key": "ftds", "points": [{"x": "a", "y": 1}]},
            ]
        ),
        [{"day": "Jan 1", "clicks": 190, "ftds": 3}],
    )

    series = result["series"]
    assert isinstance(series, list)
    assert series[0]["points"] == [{"x": "Jan 1", "y": 190}]
    assert series[1]["points"] == [{"x": "Jan 1", "y": 3}]


def test_a_trend_comparison_reads_its_baseline_column() -> None:
    result = project(
        _trend(
            comparison={
                "name": "Prior period",
                "baseline_key": "prior_clicks",
                "points": [{"x": "a", "y": 1}],
            }
        ),
        [{"day": "Jan 1", "total_clicks": 190, "prior_clicks": 150}],
    )

    comparison = result["comparison"]
    assert isinstance(comparison, dict)
    assert comparison["points"] == [{"x": "Jan 1", "y": 150}]


def test_a_breakdown_reads_its_label_and_value_by_key() -> None:
    result = project(
        _breakdown(),
        [
            {"operator": "WCINO", "total_ftds": 17, "total_clicks": 900},
            {"operator": "LKRBL", "total_ftds": 16, "total_clicks": 800},
        ],
    )

    assert result["items"] == [
        {"label": "WCINO", "value": 17},
        {"label": "LKRBL", "value": 16},
    ]


def test_a_breakdown_comparison_reads_each_rows_baseline() -> None:
    result: dict[str, Any] = project(
        _breakdown(comparison={"name": "Previous period", "baseline_key": "prior"}),
        [
            {"operator": "WCINO", "total_ftds": 17, "prior": Decimal("12.5")},
            {"operator": "LKRBL", "total_ftds": 16, "prior": None},
        ],
    )

    assert result["items"] == [
        {"label": "WCINO", "value": 17, "baseline": 12.5},
        {"label": "LKRBL", "value": 16},
    ]
    assert result["comparison"]["baseline_key"] == "prior"


def test_a_breakdown_with_no_baseline_anywhere_drops_its_comparison() -> None:
    # A bar without its reference is still the bar that was asked for.
    result: dict[str, Any] = project(
        _breakdown(comparison={"name": "Previous period", "baseline_key": "prior"}),
        [
            {"operator": "WCINO", "total_ftds": 17, "prior": None},
            {"operator": "LKRBL", "total_ftds": 16, "prior": None},
        ],
    )

    assert "comparison" not in result
    assert all("baseline" not in item for item in result["items"])


def test_a_breakdown_comparison_still_refuses_a_missing_baseline_column() -> None:
    with pytest.raises(PinDataShapeMismatchError, match="prior"):
        project(
            _breakdown(comparison={"name": "Previous period", "baseline_key": "prior"}),
            [{"operator": "WCINO", "total_ftds": 17}],
        )


def test_a_caption_survives_a_projection_and_a_blank_one_is_dropped() -> None:
    kept = project(_kpi(caption="No Prior value to compare with."), [{"total_ftds": 5}])
    blank = project(_kpi(caption="  "), [{"total_ftds": 5}])

    assert kept["caption"] == "No Prior value to compare with."
    assert "caption" not in blank


def test_a_breakdown_keeps_authored_labels_when_the_result_uses_slugs() -> None:
    """The agent wrote `North America`; the warehouse stored `north-america`.

    Rewriting the bar label to the raw slug was a presentation edit, then Keep
    refused the answer that was already on screen.
    """
    result = project(
        _breakdown(
            label_key="region",
            value_key="revenue",
            items=[
                {"label": "North America", "value": 1040000},
                {"label": "Europe", "value": 687000},
            ],
        ),
        [
            {"region": "north-america", "revenue": 1040000},
            {"region": "europe", "revenue": 687000},
        ],
    )

    assert result["items"] == [
        {"label": "North America", "value": 1040000},
        {"label": "Europe", "value": 687000},
    ]


def test_a_breakdown_keeps_the_authored_total_instead_of_summing_displayed_rows() -> (
    None
):
    """`30 total FTDs` is the agent's total, not the sum of the top five bars."""
    result = project(
        _breakdown(
            total="30 total FTDs",
            items=[
                {"label": "WCINO", "value": 17},
                {"label": "LKRBL", "value": 16},
            ],
        ),
        [
            {"operator": "WCINO", "total_ftds": 17},
            {"operator": "LKRBL", "total_ftds": 16},
        ],
    )

    assert result["total"] == "30 total FTDs"


def test_a_breakdown_keeps_authored_item_deltas_when_values_still_match() -> None:
    result = project(
        _breakdown(
            items=[
                {
                    "label": "Goldline",
                    "value": 200,
                    "delta": {"direction": "up", "text": "+10%"},
                }
            ]
        ),
        [{"operator": "Goldline", "total_ftds": 200}],
    )

    assert result["items"] == [
        {
            "label": "Goldline",
            "value": 200,
            "delta": {"direction": "up", "text": "+10%"},
        }
    ]


def test_a_trend_keeps_authored_x_when_the_result_is_iso_dates() -> None:
    """`May 28` is what the agent plotted; ISO is how the column arrives."""
    result = project(
        _trend(
            series={
                "name": "Clicks",
                "value_key": "total_clicks",
                "points": [
                    {"x": "May 28", "y": 190},
                    {"x": "May 29", "y": 205},
                ],
            }
        ),
        [
            {"day": date(2026, 5, 28), "total_clicks": 190},
            {"day": date(2026, 5, 29), "total_clicks": 205},
        ],
    )

    series = result["series"]
    assert isinstance(series, dict)
    assert [point["x"] for point in series["points"]] == ["May 28", "May 29"]
    assert [point["y"] for point in series["points"]] == [190, 205]


def test_a_trend_does_not_keep_seed_x_when_a_filter_leaves_one_row() -> None:
    """Two seed points vs one filtered row must read the result date.

    Matching `y=1` onto `Seed 1` painted that placeholder after a dashboard
    filter; the axis belongs to `2026-04-13`.
    """
    result = project(
        _trend(
            series={
                "name": "Clicks",
                "value_key": "total_clicks",
                "points": [
                    {"x": "Seed 1", "y": 1},
                    {"x": "Seed 2", "y": 2},
                ],
            }
        ),
        [{"day": "2026-04-13", "total_clicks": 1}],
    )

    series = result["series"]
    assert isinstance(series, dict)
    assert series["points"] == [{"x": "2026-04-13", "y": 1}]


def test_a_breakdown_does_not_keep_seed_label_when_a_filter_leaves_one_row() -> None:
    """Two seed bars vs one filtered row must read the result's label."""
    result = project(
        _breakdown(
            items=[
                {"label": "Seed 1", "value": 1},
                {"label": "Seed 2", "value": 2},
            ]
        ),
        [{"operator": "WCINO", "total_ftds": 1}],
    )

    assert result["items"] == [{"label": "WCINO", "value": 1}]


def test_a_breakdown_with_two_label_shaped_columns_is_no_longer_ambiguous() -> None:
    """This shape used to fail with "multiple possible label columns"."""
    result = project(
        _breakdown(),
        [{"operator": "WCINO", "region": "EU", "total_ftds": 17}],
    )

    assert result["items"] == [{"label": "WCINO", "value": 17}]


def test_each_breakdown_series_reads_its_own_column() -> None:
    result = project(
        _breakdown(
            value_key=None,
            items=[
                {
                    "label": "seed",
                    "series": [
                        {"name": "Clicks", "value": 1, "value_key": "clicks"},
                        {"name": "FTDs", "value": 1, "value_key": "ftds"},
                    ],
                }
            ],
        ),
        [{"operator": "WCINO", "clicks": 900, "ftds": 17}],
    )

    items = result["items"]
    assert isinstance(items, list)
    assert items[0]["series"] == [
        {"name": "Clicks", "value": 900, "value_key": "clicks"},
        {"name": "FTDs", "value": 17, "value_key": "ftds"},
    ]


# --------------------------------------------------------------------------
# It refuses rather than substituting.
# --------------------------------------------------------------------------


def test_an_unbound_kpi_is_refused_and_told_what_it_needs() -> None:
    with pytest.raises(UnboundWidgetError) as caught:
        project(_kpi(value_key=None), [{"total_ftds": 101}])

    assert "value_key" in str(caught.value)


def test_an_unbound_kpi_does_not_take_the_only_numeric_column() -> None:
    """The sole-numeric fallback was the most confident guesser of them all."""
    with pytest.raises(UnboundWidgetError):
        project(_kpi(value_key=None), [{"whatever_this_is": 101}])


def test_an_unbound_trend_is_refused() -> None:
    """A pin frozen before v4: no keys at all, which the catalog still stores."""
    with pytest.raises(UnboundWidgetError):
        project(
            _trend(
                x_key=None, series={"name": "Clicks", "points": [{"x": "a", "y": 1}]}
            ),
            [{"day": "Jan 1", "total_clicks": 190}],
        )


def test_an_unbound_breakdown_is_refused() -> None:
    with pytest.raises(UnboundWidgetError):
        project(
            _breakdown(label_key=None, value_key=None),
            [{"operator": "WCINO", "total_ftds": 17}],
        )


def test_a_half_bound_spec_is_rejected_before_it_is_ever_read() -> None:
    """All-or-none is a catalog rule: a spec that addresses some of its values
    and leaves the rest to be guessed is worse than one plainly unbound."""
    with pytest.raises(PinDataShapeMismatchError):
        project(_breakdown(label_key=None), [{"operator": "WCINO", "total_ftds": 17}])


def test_a_key_the_result_lacks_names_itself_and_what_was_returned() -> None:
    with pytest.raises(PinDataShapeMismatchError) as caught:
        project(_kpi(value_key="ftds"), [{"total_ftds": 101, "day": "Jun 10"}])

    message = str(caught.value)
    assert "'ftds'" in message
    assert "total_ftds" in message
    assert "day" in message


def test_a_near_miss_column_name_is_not_quietly_accepted() -> None:
    """`ftds` is not `total_ftds`. Name-similarity matching is what got deleted."""
    with pytest.raises(PinDataShapeMismatchError):
        project(_trend(x_key="date"), [{"day": "Jan 1", "total_clicks": 190}])


def test_a_kpi_over_a_multi_row_result_reads_the_row_that_is_the_shown_number() -> None:
    """Apr 94 / May 87: the shown 87 is May, not row 0."""
    result = project(
        _kpi(value="87"),
        [
            {"month": "Apr 2026", "total_ftds": 94},
            {"month": "May 2026", "total_ftds": 87},
        ],
    )

    assert result["value"] == "87"


def test_a_kpi_over_a_multi_row_result_refuses_when_the_shown_number_is_ambiguous() -> (
    None
):
    with pytest.raises(PinDataShapeMismatchError) as caught:
        project(
            _kpi(value="87"),
            [
                {"month": "Apr 2026", "total_ftds": 87},
                {"month": "May 2026", "total_ftds": 87},
            ],
        )

    assert "2 rows" in str(caught.value)


def test_a_two_row_conversion_kpi_keeps_the_shown_rate_and_pts_pill() -> None:
    """Live Keep 422: latest conversion from LIMIT 2 without row_key."""
    result = project(
        _kpi(
            value="0.36%",
            value_key="conversion_rate",
            format="percent",
            comparison={
                "direction": "up",
                "delta": "+0.10 pts (+35.7%)",
                "label": "vs prior 7 days",
                "baseline_key": "conversion_rate",
            },
        ),
        [
            {"week_start": "2026-06-04", "conversion_rate": 0.0036},
            {"week_start": "2026-05-28", "conversion_rate": 0.0026},
        ],
    )

    assert result["value"] == "0.36%"
    comparison = result["comparison"]
    assert isinstance(comparison, dict)
    assert comparison["direction"] == "up"
    assert comparison["delta"] == "+0.10 pts (+38.5%)"


def test_a_data_widget_with_no_rows_says_the_query_returned_nothing() -> None:
    """Not a shape defect. A pin whose window aged past the data said "expected
    at least 4 columns", and the reader went looking for a broken widget."""
    with pytest.raises(PinResultEmptyError):
        project(_trend(), [])


def test_a_text_value_where_a_number_belongs_is_refused() -> None:
    with pytest.raises(PinDataShapeMismatchError):
        project(_trend(), [{"day": "Jan 1", "total_clicks": "not a number"}])


# --------------------------------------------------------------------------
# Tables were already key-addressed; they keep their ADR 0009 tolerance.
# --------------------------------------------------------------------------


def _tabular(**overrides: object) -> dict[str, object]:
    spec: dict[str, object] = {
        "widget": "tabular",
        "version": 1,
        "eyebrow": "Detail",
        "title": "Operators",
        "columns": [
            {"key": "operator", "label": "Operator", "type": "string"},
            {"key": "ftds", "label": "FTDs", "type": "number", "format": "number"},
        ],
        "rows": [{"operator": "seed", "ftds": 1}],
    }
    spec.update(overrides)
    return spec


def test_a_table_tolerates_extra_and_reordered_result_columns() -> None:
    result = project(
        _tabular(),
        [{"ftds": 17, "hidden_helper": "x", "operator": "WCINO"}],
    )

    assert result["rows"] == [{"operator": "WCINO", "ftds": 17}]


def test_project_fills_a_null_c2d_table_column_as_percent() -> None:
    spec = _tabular(
        columns=[
            {"key": "operator_tag", "label": "Operator", "type": "string"},
            {"key": "c2d_rate", "label": "Click-to-FTD", "type": "number"},
        ],
        rows=[{"operator_tag": "seed", "c2d_rate": 0.01}],
    )
    result = project(
        spec,
        [{"operator_tag": "WCINO", "c2d_rate": 0.013440860215053764}],
    )
    columns = result["columns"]
    assert isinstance(columns, list)
    by_key = {
        str(column["key"]): column for column in columns if isinstance(column, dict)
    }
    assert by_key["c2d_rate"]["format"] == "percent"


def test_a_table_fails_on_a_column_that_genuinely_disappeared() -> None:
    with pytest.raises(PinDataShapeMismatchError) as caught:
        project(_tabular(), [{"operator": "WCINO"}])

    assert "ftds" in str(caught.value)


def test_a_table_over_a_rollup_result_shows_detail_rows_only() -> None:
    """A flat table standing in for a pivot must not print the pivot's scaffolding.

    The build already drops `row_role` and the ROLLUP aggregates when it degrades
    a failed pivot to a table. If the projection did not apply the same rule, the
    first refresh would put them back — the tile would gain two rows with a `—`
    dimension and a column that sums to double, and build == reload would stop
    holding after exactly one refresh.
    """
    result = project(
        _tabular(),
        [
            {"operator": "WCINO", "ftds": 17, "row_role": "detail"},
            {"operator": "GSORG", "ftds": 3, "row_role": "detail"},
            {"operator": None, "ftds": 20, "row_role": "total"},
        ],
    )

    assert result["rows"] == [
        {"operator": "WCINO", "ftds": 17},
        {"operator": "GSORG", "ftds": 3},
    ]


def test_a_persisted_fallback_table_loses_the_row_role_column_it_was_built_with() -> (
    None
):
    """The degraded tile already on the canvas has to get cleaner, not stay frozen.

    Checkpoint 4's funnel tile is this spec: a pivot that failed, degraded to a
    table, and persisted `row_role` as one of its own columns. Reading "declared,
    therefore intentional" would let precisely that tile exempt itself from the
    rule written for it, and it would keep its `Row Role` header and `—` subtotal
    rows through every future refresh. A pivot never reaches this projection, so
    a *table* declaring `row_role` is always the failed build's residue.
    """
    spec = _tabular(
        columns=[
            {"key": "operator", "label": "Operator", "type": "string"},
            {"key": "row_role", "label": "Row Role", "type": "string"},
        ],
        rows=[{"operator": "seed", "row_role": "detail"}],
    )

    result = project(
        spec,
        [
            {"operator": "WCINO", "row_role": "detail"},
            {"operator": None, "row_role": "total"},
        ],
    )

    assert result["rows"] == [{"operator": "WCINO"}]
    columns = result["columns"]
    assert isinstance(columns, list)
    assert [column["key"] for column in columns] == ["operator"]


def test_a_customer_column_named_row_role_is_data_and_is_left_alone() -> None:
    """The scaffolding rule reads the values, not the column name.

    A customer relation is allowed a `row_role` column of its own. Matching on
    the name would silently delete rows from a legitimate table, which is the
    same class of error as guessing a column — so the pivot marker has to prove
    itself through ADR 0003's vocabulary.
    """
    spec = _tabular(
        columns=[
            {"key": "operator", "label": "Operator", "type": "string"},
            {"key": "row_role", "label": "Role", "type": "string"},
        ],
        rows=[{"operator": "seed", "row_role": "admin"}],
    )

    result = project(
        spec,
        [
            {"operator": "WCINO", "row_role": "admin"},
            {"operator": "GSORG", "row_role": "editor"},
        ],
    )

    assert result["rows"] == [
        {"operator": "WCINO", "row_role": "admin"},
        {"operator": "GSORG", "row_role": "editor"},
    ]


def test_an_all_aggregate_rollup_result_still_renders_rows() -> None:
    """Dropping scaffolding must never be able to empty a tile."""
    result = project(
        _tabular(),
        [
            {"operator": "Tier 1", "ftds": 17, "row_role": "subtotal"},
            {"operator": None, "ftds": 20, "row_role": "total"},
        ],
    )

    assert result["rows"] == [
        {"operator": "Tier 1", "ftds": 17},
        {"operator": None, "ftds": 20},
    ]


def test_a_pivot_reshapes_by_group_and_row_role() -> None:
    spec = {
        "widget": "pivot_table",
        "version": 1,
        "eyebrow": "Pivot",
        "title": "By region",
        "group_key": "region",
        "group_label": "Region",
        "columns": [{"key": "ftds", "label": "FTDs", "format": "number"}],
        "rows": [{"row_role": "detail", "group": "EU", "cells": {"ftds": 1}}],
    }

    result = project(
        spec,
        [
            {"row_role": "detail", "region": "EU", "ftds": 17},
            {"row_role": "total", "region": None, "ftds": 17},
        ],
    )

    assert result["rows"] == [
        {"row_role": "detail", "group": "EU", "cells": {"ftds": 17}},
        {"row_role": "total", "group": None, "cells": {"ftds": 17}},
    ]


# --------------------------------------------------------------------------
# Dataless widgets.
# --------------------------------------------------------------------------


def test_prose_needs_no_rows_and_is_returned_as_authored() -> None:
    spec = {"widget": "prose", "version": 1, "markdown": "Clicks peaked on Feb 14."}

    assert project(spec, [])["markdown"] == "Clicks peaked on Feb 14."


def test_a_section_heading_needs_no_rows() -> None:
    spec = {"widget": "section_heading", "version": 1, "text": "Funnel"}

    assert project(spec, [])["text"] == "Funnel"


# --------------------------------------------------------------------------
# The defects this module was written to make impossible. Each of these was a
# real tile: the assertions moved here when the guessers that caused them were
# deleted, because the behaviour is still owed even though the code that got
# it wrong is gone.
# --------------------------------------------------------------------------


def test_a_kpi_named_ftds_does_not_show_clicks_because_clicks_came_first() -> None:
    """The 101-vs-30,560 tile. Column order decided the headline; now the key does."""
    result = project(_kpi(), [{"total_clicks": 30560, "total_ftds": 101}])

    assert result["value"] == "101"


def test_a_trend_axes_on_the_column_it_named_not_the_first_dimension() -> None:
    """A result ordered `[operator, day, clicks]` used to plot operators."""
    result = project(
        _trend(),
        [
            {"operator": "WCINO", "day": "Jan 1", "total_clicks": 190},
            {"operator": "LKRBL", "day": "Jan 2", "total_clicks": 205},
        ],
    )

    series = result["series"]
    assert isinstance(series, dict)
    assert [point["x"] for point in series["points"]] == ["Jan 1", "Jan 2"]
    assert [point["y"] for point in series["points"]] == [190, 205]


def test_a_breakdown_reads_the_measure_it_named_over_the_one_beside_it() -> None:
    result = project(
        _breakdown(),
        [
            {"operator": "WCINO", "clicks": 9000, "total_ftds": 17},
            {"operator": "LKRBL", "clicks": 8000, "total_ftds": 16},
        ],
    )

    assert result["items"] == [
        {"label": "WCINO", "value": 17},
        {"label": "LKRBL", "value": 16},
    ]


def test_a_compound_headline_does_not_license_a_guess() -> None:
    """`FTDs · 31,660 clicks · 348 signups` is not a column name.

    The old code tried to read a measure out of labels like this one, and the
    safeguard against picking the wrong one was a heuristic about how many
    words the label had. The key is not the label.
    """
    result = project(
        _kpi(label="FTDs · 31,660 clicks · 348 signups"),
        [{"total_clicks": 31660, "total_ftds": 101, "signups": 348}],
    )

    assert result["value"] == "101"


def test_a_rate_trend_is_projected_with_percent() -> None:
    result = project(
        _trend(
            title="Daily C2D",
            y_label="C2D",
            series={
                "name": "C2D",
                "value_key": "c2d_rate",
                "points": [{"x": "Jan 1", "y": 1}],
            },
        ),
        [
            {"day": "Jan 1", "c2d_rate": 0.0036},
            {"day": "Jan 2", "c2d_rate": 0.0041},
        ],
    )

    assert result["y_format"] == "percent"
    series = result["series"]
    assert isinstance(series, dict)
    assert series["points"] == [
        {"x": "Jan 1", "y": 0.0036},
        {"x": "Jan 2", "y": 0.0041},
    ]


def test_a_rate_kpi_is_projected_with_percent() -> None:
    spec = _kpi(label="C2D", value="0.0036", value_key="c2d_rate")
    del spec["format"]
    result = project(spec, [{"c2d_rate": 0.0036}])

    assert result["format"] == "percent"
    assert result["value"] == "0.36%"


def test_a_declared_number_trend_format_upgrades_to_percent_on_project() -> None:
    result = project(
        _trend(
            y_format="number",
            series={
                "name": "C2D",
                "value_key": "c2d_rate",
                "points": [{"x": "Jan 1", "y": 1}],
            },
        ),
        [{"day": "Jan 1", "c2d_rate": 0.0036}],
    )

    assert result["y_format"] == "percent"


def test_a_declared_percent_trend_format_is_not_second_guessed_on_project() -> None:
    result = project(
        _trend(
            y_format="percent",
            series={
                "name": "C2D",
                "value_key": "c2d_rate",
                "points": [{"x": "Jan 1", "y": 1}],
            },
        ),
        [{"day": "Jan 1", "c2d_rate": 0.0036}],
    )

    assert result["y_format"] == "percent"


def test_a_declared_compact_revenue_trend_format_is_kept_on_project() -> None:
    result = project(
        _trend(
            y_format="compact",
            series={
                "name": "Revenue",
                "value_key": "revenue",
                "points": [{"x": "Jan 1", "y": 1}],
            },
        ),
        [{"day": "Jan 1", "revenue": 123456}],
    )

    assert result["y_format"] == "compact"


def test_mixed_trend_series_do_not_get_a_shared_format() -> None:
    result = project(
        _trend(
            series=[
                {
                    "name": "C2D",
                    "value_key": "c2d_rate",
                    "points": [{"x": "a", "y": 1}],
                },
                {
                    "name": "Clicks",
                    "value_key": "clicks",
                    "points": [{"x": "a", "y": 1}],
                },
            ]
        ),
        [{"day": "Jan 1", "c2d_rate": 0.0036, "clicks": 190}],
    )

    assert "y_format" not in result


def test_a_rate_breakdown_is_projected_with_percent() -> None:
    result = project(
        _breakdown(value_key="c2d", x_label="C2D", title="C2D by operator"),
        [{"operator": "WCINO", "c2d": 0.0036, "total_ftds": 5}],
    )

    assert result["value_format"] == "percent"


def _comparing_kpi(**comparison: object) -> dict[str, object]:
    return _kpi(
        value="$4.94M",
        value_key="revenue",
        format="currency",
        comparison={
            "direction": "up",
            "delta": "+0.0%",
            "label": "July",
            "baseline_key": "july_revenue",
            **comparison,
        },
    )


def test_a_kpi_comparison_carries_the_baseline_it_computed_the_delta_from() -> None:
    result = project(
        _comparing_kpi(),
        [{"revenue": Decimal("4942150.43"), "july_revenue": Decimal("3828691.37")}],
    )

    comparison = result["comparison"]
    assert isinstance(comparison, dict)
    assert comparison["baseline"] == 3828691.37
    assert comparison["delta"] == "+29.1%"


def test_a_whole_baseline_stays_a_whole_number() -> None:
    result = project(_comparing_kpi(), [{"revenue": 120, "july_revenue": 100}])

    comparison = result["comparison"]
    assert isinstance(comparison, dict)
    assert comparison["baseline"] == 100
    assert isinstance(comparison["baseline"], int)


def test_a_refresh_replaces_the_baseline_with_the_new_one() -> None:
    first = project(_comparing_kpi(), [{"revenue": 120, "july_revenue": 100}])

    again = project(first, [{"revenue": 300, "july_revenue": 250}])

    comparison = again["comparison"]
    assert isinstance(comparison, dict)
    assert comparison["baseline"] == 250


def test_an_older_spec_without_a_baseline_is_still_projected() -> None:
    older = _comparing_kpi()
    assert "baseline" not in older["comparison"]  # type: ignore[operator]

    result = project(older, [{"revenue": 120, "july_revenue": 100}])

    comparison = result["comparison"]
    assert isinstance(comparison, dict)
    assert comparison["label"] == "July"


def _strip(**overrides: object) -> dict[str, object]:
    return _kpi(
        value="$4.94M",
        value_key="revenue",
        format="currency",
        cards=[
            {"label": "Sessions", "value": "0", "value_key": "sessions"},
            {
                "label": "Deposit rate",
                "value": "0",
                "value_key": "deposit_rate",
                "format": "percent",
                "comparison": {
                    "direction": "up",
                    "delta": "+0.0 pts",
                    "label": "July",
                    "baseline_key": "july_deposit_rate",
                },
            },
        ],
        **overrides,
    )


_STRIP_ROW = {
    "revenue": Decimal("4942150.43"),
    "sessions": 106152,
    "deposit_rate": Decimal("0.104"),
    "july_deposit_rate": Decimal("0.075"),
}


def test_every_card_of_a_strip_is_read_from_the_row() -> None:
    result = project(_strip(), [_STRIP_ROW])

    cards = result["cards"]
    assert isinstance(cards, list)
    assert [card["value"] for card in cards] == ["106,152", "10.4%"]
    comparison = cards[1]["comparison"]
    assert comparison["delta"] == "+2.9 pts"
    assert comparison["direction"] == "up"
    assert comparison["baseline"] == 0.075


def test_a_card_comparison_with_no_baseline_is_dropped_not_the_card() -> None:
    row = {**_STRIP_ROW, "july_deposit_rate": None}

    result = project(_strip(), [row])

    cards = result["cards"]
    assert isinstance(cards, list)
    assert cards[1]["value"] == "10.4%"
    assert "comparison" not in cards[1]


def test_a_card_reading_a_column_the_result_lacks_fails_loudly() -> None:
    row = {key: value for key, value in _STRIP_ROW.items() if key != "sessions"}

    with pytest.raises(PinDataShapeMismatchError, match="sessions"):
        project(_strip(), [row])


def _detail_breakdown(**overrides: object) -> dict[str, object]:
    return _breakdown(
        value_key="revenue",
        value_format="currency",
        detail_key="change",
        detail_format="percent",
        items=[{"label": "seed", "value": 1}],
        **overrides,
    )


def test_a_bars_detail_is_read_from_its_own_column() -> None:
    result = project(
        _detail_breakdown(),
        [
            {"operator": "a", "revenue": 10, "change": Decimal("0.5")},
            {"operator": "b", "revenue": 5, "change": None},
        ],
    )

    items = result["items"]
    assert isinstance(items, list)
    assert items[0]["detail"] == 0.5
    assert "detail" not in items[1]
    assert result["detail_key"] == "change"


def test_a_text_detail_can_change_disappear_and_return_on_refresh() -> None:
    spec = _breakdown(
        detail_key="note", items=[{"label": "a", "value": 4, "detail_text": "Prior"}]
    )
    row = {"operator": "a", "total_ftds": 4}
    for note in ("Updated", None, "  ", "001", "0 · 12 signups"):
        spec = project(spec, [{**row, "note": note}])
        assert spec["detail_key"] == "note"
        items = spec["items"]
        assert isinstance(items, list)
        assert items[0].get("detail_text") == (note if note and note.strip() else None)
        assert "detail" not in items[0]


def test_stored_numeric_detail_remains_numeric_even_without_a_format() -> None:
    for spec in (
        _detail_breakdown(),
        _breakdown(
            value_key="revenue",
            detail_key="change",
            items=[{"label": "a", "value": 10, "detail": 0.25}],
        ),
    ):
        result = project(spec, [{"operator": "a", "revenue": 10, "change": "0.375"}])
        assert result["items"] == [{"label": "a", "value": 10, "detail": 0.375}]


def test_a_signed_detail_flag_survives_a_refresh() -> None:
    result = project(
        _detail_breakdown(detail_signed=True),
        [
            {"operator": "a", "revenue": 10, "change": Decimal("0.5")},
            {"operator": "b", "revenue": 5, "change": Decimal("0.1")},
        ],
    )

    assert result["detail_signed"] is True


def test_a_detail_with_no_value_on_any_row_is_dropped_not_a_failure() -> None:
    result: dict[str, Any] = project(
        _detail_breakdown(detail_signed=True),
        [
            {"operator": "a", "revenue": 10, "change": None},
            {"operator": "b", "revenue": 5, "change": None},
        ],
    )

    assert "detail_key" not in result
    assert "detail_format" not in result
    assert "detail_signed" not in result
    assert [item["detail"] for item in result["items"] if "detail" in item] == []  # type: ignore[union-attr]


def test_a_detail_column_the_result_lacks_fails_loudly() -> None:
    with pytest.raises(PinDataShapeMismatchError, match="change"):
        project(_detail_breakdown(), [{"operator": "a", "revenue": 10}])
