"""A planned measure the query returned must appear on the tile.

The live "Top operators by FTDs & conversion rate" tile ranked FTDs and
dropped conversion. SQL, the analysis contract, and the brief all had
``c2d_rate``. The widget bound ``total_ftds``. Validation said pass.
"""

from backend.widgets.measure_projection import (
    omitted_measures_note,
    unprojected_measures,
    widget_bound_keys,
)


def test_a_single_series_ranking_does_not_cover_a_second_measure() -> None:
    spec = {
        "widget": "ranked_breakdown",
        "version": 1,
        "title": "Top operators by FTDs & conversion rate",
        "label_key": "operator_tag",
        "value_key": "total_ftds",
        "items": [{"label": "LUCDR", "value": 12}],
    }
    omitted = unprojected_measures(
        measures=("ftds", "clicks", "c2d_rate"),
        spec=spec,
        result_columns=("operator_tag", "total_ftds", "total_clicks", "c2d_rate"),
    )
    assert omitted == ("clicks", "c2d_rate")
    assert widget_bound_keys(spec) == frozenset({"total_ftds"})


def test_total_prefix_covers_the_bare_measure_name() -> None:
    spec = {"widget": "single_number", "value_key": "total_ftds", "value": "101"}
    omitted = unprojected_measures(
        measures=("ftds", "clicks", "c2d_rate"),
        spec=spec,
        result_columns=("total_ftds", "total_clicks", "c2d_rate"),
    )
    assert omitted == ("clicks", "c2d_rate")


def test_a_multi_series_trend_covers_every_bound_column() -> None:
    spec = {
        "widget": "time_trend",
        "series": [
            {"name": "FTDs", "value_key": "total_ftds"},
            {"name": "C2D Rate", "value_key": "c2d_rate"},
        ],
    }
    omitted = unprojected_measures(
        measures=("ftds", "clicks", "c2d_rate"),
        spec=spec,
        result_columns=("day", "total_ftds", "total_clicks", "c2d_rate"),
    )
    assert omitted == ("clicks",)


def test_a_table_covers_every_column_it_declares() -> None:
    spec = {
        "widget": "tabular",
        "columns": [
            {"key": "operator_tag", "type": "string"},
            {"key": "total_ftds", "type": "number"},
            {"key": "c2d_rate", "type": "number"},
        ],
    }
    omitted = unprojected_measures(
        measures=("ftds", "c2d_rate"),
        spec=spec,
        result_columns=("operator_tag", "total_ftds", "c2d_rate"),
    )
    assert omitted == ()


def test_a_measure_absent_from_the_result_is_not_the_widget_omitting_it() -> None:
    spec = {"widget": "ranked_breakdown", "value_key": "ftds"}
    omitted = unprojected_measures(
        measures=("ftds", "signups"),
        spec=spec,
        result_columns=("site_tag", "ftds"),
    )
    assert omitted == ()


def test_c2d_in_the_plan_covers_c2d_rate_on_the_query() -> None:
    spec = {
        "widget": "ranked_breakdown",
        "value_key": "total_clicks",
        "items": [{"label": "LUCDR", "value": 1492}],
    }
    omitted = unprojected_measures(
        measures=("c2d", "clicks"),
        spec=spec,
        result_columns=("operator_tag", "total_clicks", "c2d_rate"),
    )
    assert omitted == ("c2d",)


def test_identifiers_cover_an_aliased_result_column() -> None:
    spec = {"widget": "ranked_breakdown", "value_key": "ftds"}
    omitted = unprojected_measures(
        measures=("c2d_rate",),
        spec=spec,
        result_columns=("ftds", "conversion"),
        identifiers={"c2d_rate": ("conversion",)},
    )
    assert omitted == ("c2d_rate",)


def test_the_note_names_what_was_dropped() -> None:
    assert omitted_measures_note(("c2d_rate",), actual_widget="tabular") == (
        "Shown as a table: c2d_rate was on the query and not on the tile."
    )
