"""The rule that decides whether two measures may share one axis.

The case these tests exist for is a real tile: "Top sites by FTDs", built as a
three-series bar chart of Clicks 341 / Signups 12 / FTDs 1 per site. Every
structural check passed and the tile was unreadable, because the two measures the
title named drew as identical slivers next to clicks.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from backend.widgets.commensurability import (
    column_magnitudes,
    dwarfed_series,
    series_magnitudes,
    unreadable_shared_axis,
)


def _breakdown(series_per_item: list[list[tuple[str, object]]]) -> dict[str, Any]:
    return {
        "widget": "ranked_breakdown",
        "version": 1,
        "eyebrow": "Funnel",
        "title": "By site",
        "x_label": "Count",
        "label_key": "site_tag",
        "items": [
            {
                "label": f"site-{index}",
                "series": [
                    {"name": name, "value": value, "value_key": name.lower()}
                    for name, value in series
                ],
            }
            for index, series in enumerate(series_per_item)
        ],
    }


def _trend(series: list[tuple[str, list[object]]]) -> dict[str, Any]:
    return {
        "widget": "time_trend",
        "version": 1,
        "eyebrow": "Funnel",
        "title": "Over time",
        "x_label": "Day",
        "y_label": "Count",
        "x_key": "day",
        "series": [
            {
                "name": name,
                "value_key": name.lower(),
                "points": [
                    {"x": f"2026-04-0{index + 1}", "y": value}
                    for index, value in enumerate(values)
                ],
            }
            for name, values in series
        ],
    }


class TestTheFunnelCase:
    def test_the_shipped_tile_is_reported_unreadable(self) -> None:
        verdict = unreadable_shared_axis(
            _breakdown(
                [
                    [("Clicks", 341), ("Signups", 12), ("FTDs", 1)],
                    [("Clicks", 181), ("Signups", 8), ("FTDs", 1)],
                ]
            )
        )

        assert verdict is not None
        assert verdict.dominant == "Clicks"
        assert verdict.dwarfed == ("Signups", "FTDs")
        assert verdict.ratio == Decimal(341)

    def test_the_dwarfed_names_keep_the_order_the_chart_shows_them_in(self) -> None:
        """The note reads them out, so a set would make the sentence unstable."""
        verdict = unreadable_shared_axis(
            _breakdown([[("Clicks", 500), ("FTDs", 1), ("Signups", 2)]])
        )

        assert verdict is not None
        assert verdict.dwarfed == ("FTDs", "Signups")

    def test_a_measure_is_judged_on_its_largest_value_not_its_first(self) -> None:
        """One tall row is enough to make a series readable across the chart."""
        readable = _breakdown(
            [
                [("Signups", 900), ("FTDs", 2)],
                [("Signups", 100), ("FTDs", 800)],
            ]
        )

        assert unreadable_shared_axis(readable) is None


class TestWhatStaysAChart:
    def test_measures_within_an_order_of_magnitude_share_the_axis(self) -> None:
        assert (
            unreadable_shared_axis(
                _breakdown(
                    [
                        [("Signups", 182), ("FTDs", 34)],
                        [("Signups", 121), ("FTDs", 28)],
                    ]
                )
            )
            is None
        )

    def test_exactly_one_order_of_magnitude_is_still_readable(self) -> None:
        """The threshold is inclusive, so a documented 10x example does not trip."""
        assert unreadable_shared_axis(_breakdown([[("A", 100), ("B", 10)]])) is None

    def test_just_past_one_order_of_magnitude_is_not(self) -> None:
        verdict = unreadable_shared_axis(_breakdown([[("A", 100), ("B", 9)]]))

        assert verdict is not None
        assert verdict.dwarfed == ("B",)

    def test_a_wide_spread_inside_one_series_is_the_answer_not_a_defect(self) -> None:
        """A ranked chart exists to show that the top item dwarfs the last one."""
        assert (
            unreadable_shared_axis(
                {
                    "widget": "ranked_breakdown",
                    "version": 1,
                    "eyebrow": "Sites",
                    "title": "FTDs by site",
                    "x_label": "FTDs",
                    "label_key": "site_tag",
                    "value_key": "ftds",
                    "items": [
                        {"label": "big", "value": 10_000},
                        {"label": "small", "value": 5},
                    ],
                }
            )
            is None
        )

    def test_an_all_zero_axis_is_a_data_story_not_a_presentation_failure(self) -> None:
        assert unreadable_shared_axis(_breakdown([[("A", 0), ("B", 0)]])) is None

    def test_a_kpi_and_a_table_are_not_asked_the_question(self) -> None:
        assert series_magnitudes({"widget": "single_number", "value": "12"}) is None
        assert series_magnitudes({"widget": "tabular", "rows": []}) is None
        assert unreadable_shared_axis({"widget": "tabular", "rows": []}) is None


class TestTrends:
    def test_a_rate_beside_a_count_cannot_share_a_y_axis(self) -> None:
        verdict = unreadable_shared_axis(
            _trend([("Clicks", [341, 380]), ("C2d_rate", [0.0033, 0.0041])])
        )

        assert verdict is not None
        assert verdict.dominant == "Clicks"
        assert verdict.dwarfed == ("C2d_rate",)

    def test_comparable_series_share_it(self) -> None:
        assert (
            unreadable_shared_axis(
                _trend([("Signups", [182, 201]), ("FTDs", [34, 41])])
            )
            is None
        )

    def test_the_single_series_form_has_nothing_to_be_incommensurable_with(
        self,
    ) -> None:
        single = {
            "widget": "time_trend",
            "version": 1,
            "eyebrow": "Revenue",
            "title": "Revenue",
            "x_label": "Day",
            "y_label": "USD",
            "x_key": "day",
            "series": {
                "name": "Revenue",
                "value_key": "revenue",
                "points": [{"x": "2026-04-01", "y": 1}],
            },
        }

        assert series_magnitudes(single) is None
        assert unreadable_shared_axis(single) is None

    def test_a_flat_zero_series_is_unreadable_without_a_ratio_to_quote(self) -> None:
        verdict = unreadable_shared_axis(
            _trend([("Clicks", [341, 380]), ("FTDs", [0, 0])])
        )

        assert verdict is not None
        assert verdict.dwarfed == ("FTDs",)
        assert verdict.ratio is None


class TestNonNumericAndOddValues:
    def test_a_non_numeric_value_does_not_raise(self) -> None:
        verdict = unreadable_shared_axis(
            _breakdown([[("A", 100), ("B", None)], [("A", 90), ("B", "n/a")]])
        )

        assert verdict is not None
        assert verdict.dwarfed == ("B",)

    def test_negative_values_are_compared_by_size(self) -> None:
        """A drawdown chart is readable; sign is not magnitude."""
        assert unreadable_shared_axis(_breakdown([[("A", -100), ("B", 90)]])) is None

    def test_a_malformed_spec_is_not_a_verdict(self) -> None:
        assert unreadable_shared_axis({"widget": "ranked_breakdown"}) is None
        assert (
            unreadable_shared_axis({"widget": "time_trend", "series": "nope"}) is None
        )


class TestOverColumns:
    def test_result_columns_are_measured_the_same_way(self) -> None:
        rows: list[dict[str, Any]] = [
            {"site_tag": "a", "clicks": 341, "signups": 12, "ftds": 1},
            {"site_tag": "b", "clicks": 181, "signups": 8, "ftds": 1},
        ]

        verdict = dwarfed_series(column_magnitudes(rows, ["clicks", "signups", "ftds"]))

        assert verdict is not None
        assert verdict.dominant == "clicks"
        assert verdict.dwarfed == ("signups", "ftds")

    def test_a_missing_column_counts_as_zero_rather_than_raising(self) -> None:
        magnitudes = column_magnitudes([{"clicks": 10}], ["clicks", "absent"])

        assert magnitudes == {"clicks": Decimal(10), "absent": Decimal(0)}
