from __future__ import annotations

from decimal import Decimal

import pytest

from backend.widgets.format_resolver import (
    fill_missing_chart_formats,
    fill_missing_formats,
    fill_missing_kpi_format,
    fill_missing_table_formats,
    resolve_format,
    resolve_pivot_column_format,
)


def _columns(spec: dict[str, object]) -> list[dict[str, object]]:
    raw = spec.get("columns")
    assert isinstance(raw, list)
    columns = [column for column in raw if isinstance(column, dict)]
    assert len(columns) == len(raw)
    return columns


def test_zero_to_one_rate_named_column_resolves_to_percent() -> None:
    # The headline raw-float case: a conversion rate must render as a percent,
    # never 0.00322580645161290323.
    fmt = resolve_pivot_column_format(
        column_key="conversion_rate",
        values=[Decimal("0.00322580645161290323"), Decimal("0.41"), 0.5],
    )
    assert fmt == "percent"


@pytest.mark.parametrize(
    "key",
    [
        "conv_rate",
        "ctr",
        "cvr",
        "signup_rate",
        "click_pct",
        "win_percentage",
        "signup_share",
    ],
)
def test_rate_name_patterns_resolve_to_percent(key: str) -> None:
    assert (
        resolve_pivot_column_format(column_key=key, values=[0.1, 0.2, 0.9]) == "percent"
    )


def test_ratio_named_column_inside_zero_to_one_resolves_to_percent() -> None:
    """C2D as FTDs/clicks is a 0–1 rate even when the column is named `c2d`.

    The ratio vocabulary exists so a value that can exceed 1 is never forced
    into a misleading percent. That is a claim about the data, so a column
    whose every value sits inside 0–1 is a rate, including the conversion
    dashboard's `c2d` of 0.36%.
    """
    assert (
        resolve_pivot_column_format(
            column_key="c2d", values=[Decimal("0.0036"), Decimal("0.0041")]
        )
        == "percent"
    )


def test_ratio_named_column_resolves_to_ratio_not_percent() -> None:
    # A ratio can exceed 1 (C2D = clicks / ftds), so it must not be forced into
    # a misleading percent — but it must still be bounded decimals, never raw.
    assert (
        resolve_pivot_column_format(
            column_key="c2d", values=[Decimal("306.5"), Decimal("12.33")]
        )
        == "ratio"
    )
    assert (
        resolve_pivot_column_format(
            column_key="ftds_per_signup", values=[Decimal("0.5"), Decimal("2.1")]
        )
        == "ratio"
    )


def test_all_integer_measure_resolves_to_integer() -> None:
    assert (
        resolve_pivot_column_format(column_key="clicks", values=[14570, 230, 9])
        == "integer"
    )


def test_plain_decimal_measure_resolves_to_number() -> None:
    assert (
        resolve_pivot_column_format(
            column_key="avg_basket_value", values=[Decimal("12.50"), Decimal("9.99")]
        )
        # avg_* is treated as a ratio (bounded decimals) — still never raw.
        == "ratio"
    )
    assert (
        resolve_pivot_column_format(
            column_key="basket_size", values=[Decimal("12.5"), Decimal("9.9")]
        )
        == "number"
    )


def test_revenue_named_column_resolves_to_currency() -> None:
    assert (
        resolve_pivot_column_format(column_key="revenue", values=[30560, 1200])
        == "currency"
    )
    assert (
        resolve_pivot_column_format(
            column_key="revenue_amount", values=[Decimal("12.5"), Decimal("9.9")]
        )
        == "currency"
    )
    assert (
        resolve_pivot_column_format(column_key="amount", values=[30560]) == "currency"
    )
    assert (
        resolve_pivot_column_format(column_key="net_amount", values=[Decimal("12.5")])
        == "currency"
    )


def test_declared_currency_is_kept() -> None:
    # Declared currency used to be dropped (not in the allowed set) and the
    # column fell back to integer — so money rendered as a bare count.
    assert (
        resolve_pivot_column_format(
            column_key="clicks", values=[1, 2, 3], declared_format="currency"
        )
        == "currency"
    )
    assert (
        resolve_pivot_column_format(
            column_key="conversion_rate", values=[0.1], declared_format="number"
        )
        == "number"
    )


def test_non_numeric_column_resolves_to_string() -> None:
    assert (
        resolve_pivot_column_format(
            column_key="operator", values=["duckyluck", "bovada", None]
        )
        == "string"
    )
    assert resolve_pivot_column_format(column_key="x", values=[None, None]) == "string"


def test_resolve_format_maps_tabular_type() -> None:
    assert resolve_format(column_key="clicks", values=[1, 2]).tabular_type == "number"
    assert resolve_format(column_key="operator", values=["a"]).tabular_type == "string"
    # A numeric column never collapses to a string type (would render raw).
    assert (
        resolve_format(
            column_key="conversion_rate", values=[Decimal("0.0032")]
        ).tabular_type
        == "number"
    )


def test_non_finite_c2d_rate_does_not_raise_invalid_operation() -> None:
    """Funnel by Region / Site Tier died here: float(sNaN) / to_integral_value.

    A 0/0 C2D cell must still resolve a format so the proposed pivot paints.
    """
    values = [
        Decimal("0.00759253400822524518"),
        Decimal("NaN"),
        Decimal("sNaN"),
        Decimal("Infinity"),
        float("nan"),
    ]
    # Percent, because the one finite cell is a 0.76% conversion rate. This used
    # to answer `ratio` — the name "c2d" outranking the values — which is what put
    # a bare `0.0076` on a tile.
    assert (
        resolve_pivot_column_format(column_key="c2d_rate", values=values) == "percent"
    )
    assert resolve_format(column_key="c2d_rate", values=values).tabular_type == "number"
    assert (
        resolve_pivot_column_format(column_key="clicks", values=[3161, Decimal("NaN")])
        == "integer"
    )


def test_numeric_strings_resolve_as_integer_not_string() -> None:
    """JSON / pin-refresh stringify warehouse ints; they are still measures."""
    resolved = resolve_format(
        column_key="total_clicks",
        values=["30560", "128303"],
    )
    assert resolved.tabular_type == "number"
    assert resolved.pivot_format == "integer"
    assert (
        resolve_pivot_column_format(column_key="total_clicks", values=["30560"])
        == "integer"
    )


def test_label_column_stays_string_even_if_one_value_looks_numeric() -> None:
    assert (
        resolve_format(
            column_key="operator", values=["duckyluck", "30560"]
        ).tabular_type
        == "string"
    )


def test_a_rate_named_column_inside_zero_to_one_beats_a_ratio_name() -> None:
    """`c2d_rate` is a rate whose name also reads as a ratio.

    The ratio vocabulary exists so a value that can exceed 1 is never forced into
    a misleading percent. That is a claim about the data, so it is checked against
    the data: all inside 0–1 means percent, and one value past 1 means ratio.
    """
    assert (
        resolve_pivot_column_format(
            column_key="c2d_rate", values=[Decimal("0.0033"), Decimal("0.0041")]
        )
        == "percent"
    )
    assert (
        resolve_pivot_column_format(
            column_key="c2d_rate", values=[Decimal("0.0033"), Decimal("1.4")]
        )
        == "ratio"
    )


def test_a_rate_trend_without_y_format_is_filled_as_percent() -> None:
    spec: dict[str, object] = {
        "widget": "time_trend",
        "series": {
            "name": "C2D",
            "value_key": "c2d_rate",
            "points": [{"x": "a", "y": 1}],
        },
    }
    filled = fill_missing_chart_formats(
        spec, [{"day": "Jun 4", "c2d_rate": Decimal("0.0036")}]
    )
    assert filled["y_format"] == "percent"


def test_declared_number_on_a_rate_upgrades_to_percent() -> None:
    trend: dict[str, object] = {
        "widget": "time_trend",
        "y_format": "number",
        "series": {
            "name": "C2D",
            "value_key": "c2d_rate",
            "points": [{"x": "a", "y": 1}],
        },
    }
    assert (
        fill_missing_chart_formats(trend, [{"c2d_rate": Decimal("0.0036")}])["y_format"]
        == "percent"
    )

    kpi = fill_missing_kpi_format(
        {
            "widget": "single_number",
            "value_key": "c2d_rate",
            "value": "0.0036",
            "format": "number",
        },
        [{"c2d_rate": Decimal("0.0036")}],
    )
    assert kpi["format"] == "percent"

    table: dict[str, object] = {
        "widget": "tabular",
        "columns": [
            {
                "key": "c2d_rate",
                "label": "Click-to-FTD",
                "type": "number",
                "format": "number",
            }
        ],
    }
    filled = fill_missing_table_formats(table, [{"c2d_rate": 0.0134}])
    assert _columns(filled)[0]["format"] == "percent"


def test_mixed_rate_and_count_series_do_not_share_an_axis_format() -> None:
    spec: dict[str, object] = {
        "widget": "time_trend",
        "series": [
            {"name": "C2D", "value_key": "c2d_rate", "points": [{"x": "a", "y": 1}]},
            {"name": "Clicks", "value_key": "clicks", "points": [{"x": "a", "y": 1}]},
        ],
    }
    filled = fill_missing_chart_formats(
        spec, [{"c2d_rate": Decimal("0.0036"), "clicks": 190}]
    )
    assert "y_format" not in filled


def test_a_rate_breakdown_without_value_format_is_filled_as_percent() -> None:
    spec: dict[str, object] = {
        "widget": "ranked_breakdown",
        "value_key": "c2d",
        "items": [{"label": "WCINO", "value": 0.01}],
    }
    filled = fill_missing_chart_formats(spec, [{"operator": "WCINO", "c2d": 0.0036}])
    assert filled["value_format"] == "percent"


def test_a_revenue_breakdown_without_value_format_is_filled_as_currency() -> None:
    spec: dict[str, object] = {
        "widget": "ranked_breakdown",
        "value_key": "total_revenue",
        "items": [{"label": "WCINO", "value": 637211.1}],
    }
    filled = fill_missing_chart_formats(
        spec, [{"operator": "WCINO", "total_revenue": 637211.1}]
    )
    assert filled["value_format"] == "currency"


def test_a_revenue_trend_without_y_format_is_filled_as_currency() -> None:
    spec: dict[str, object] = {
        "widget": "time_trend",
        "series": {
            "name": "Revenue",
            "value_key": "revenue",
            "points": [{"x": "a", "y": 1}],
        },
    }
    filled = fill_missing_chart_formats(spec, [{"revenue": 123}])
    assert filled["y_format"] == "currency"


def test_declared_number_on_revenue_upgrades_to_currency() -> None:
    trend: dict[str, object] = {
        "widget": "time_trend",
        "y_format": "number",
        "series": {
            "name": "Revenue",
            "value_key": "revenue",
            "points": [{"x": "a", "y": 1}],
        },
    }
    assert (
        fill_missing_chart_formats(trend, [{"revenue": 123}])["y_format"] == "currency"
    )

    breakdown: dict[str, object] = {
        "widget": "ranked_breakdown",
        "value_format": "number",
        "value_key": "revenue",
        "items": [{"label": "WCINO", "value": 30560}],
    }
    filled = fill_missing_chart_formats(breakdown, [{"revenue": 30560}])
    assert filled["value_format"] == "currency"

    kpi = fill_missing_kpi_format(
        {
            "widget": "single_number",
            "value_key": "revenue",
            "value": "30560",
            "format": "number",
        },
        [{"revenue": 30560}],
    )
    assert kpi["format"] == "currency"


def test_a_count_trend_does_not_invent_a_format() -> None:
    spec: dict[str, object] = {
        "widget": "time_trend",
        "series": {
            "name": "Clicks",
            "value_key": "clicks",
            "points": [{"x": "a", "y": 1}],
        },
    }
    filled = fill_missing_chart_formats(spec, [{"clicks": 190}])
    assert "y_format" not in filled


def test_a_count_breakdown_does_not_invent_a_format() -> None:
    spec: dict[str, object] = {
        "widget": "ranked_breakdown",
        "value_key": "clicks",
        "items": [{"label": "WCINO", "value": 190}],
    }
    filled = fill_missing_chart_formats(spec, [{"clicks": 190}])
    assert "value_format" not in filled


def test_declared_number_on_clicks_is_left_as_number() -> None:
    spec: dict[str, object] = {
        "widget": "time_trend",
        "y_format": "number",
        "series": {
            "name": "Clicks",
            "value_key": "clicks",
            "points": [{"x": "a", "y": 1}],
        },
    }
    assert fill_missing_chart_formats(spec, [{"clicks": 190}])["y_format"] == "number"


def test_declared_unit_formats_are_not_overruled() -> None:
    percent_trend: dict[str, object] = {
        "widget": "time_trend",
        "y_format": "percent",
        "series": {
            "name": "C2D",
            "value_key": "c2d_rate",
            "points": [{"x": "a", "y": 1}],
        },
    }
    assert (
        fill_missing_chart_formats(percent_trend, [{"c2d_rate": Decimal("0.0036")}])[
            "y_format"
        ]
        == "percent"
    )

    currency_kpi = fill_missing_kpi_format(
        {
            "widget": "single_number",
            "value_key": "clicks",
            "value": "190",
            "format": "currency",
        },
        [{"clicks": 190}],
    )
    assert currency_kpi["format"] == "currency"

    compact_trend: dict[str, object] = {
        "widget": "time_trend",
        "y_format": "compact",
        "series": {
            "name": "Revenue",
            "value_key": "revenue",
            "points": [{"x": "a", "y": 1}],
        },
    }
    assert (
        fill_missing_chart_formats(compact_trend, [{"revenue": 123456}])["y_format"]
        == "compact"
    )

    compact_table: dict[str, object] = {
        "widget": "tabular",
        "columns": [
            {
                "key": "revenue",
                "label": "Revenue",
                "type": "number",
                "format": "compact",
            }
        ],
    }
    filled = fill_missing_table_formats(compact_table, [{"revenue": 123456}])
    assert _columns(filled)[0]["format"] == "compact"


def test_a_rate_table_without_column_format_is_filled_as_percent() -> None:
    spec: dict[str, object] = {
        "widget": "tabular",
        "columns": [
            {"key": "operator_tag", "label": "Operator", "type": "string"},
            {"key": "total_clicks", "label": "Clicks", "type": "number"},
            {
                "key": "c2d_rate",
                "label": "Click-to-FTD",
                "type": "number",
                "format": None,
            },
        ],
    }
    filled = fill_missing_table_formats(
        spec,
        [
            {
                "operator_tag": "WCINO",
                "total_clicks": 372,
                "c2d_rate": 0.013440860215053764,
            }
        ],
    )
    by_key = {str(column["key"]): column for column in _columns(filled)}
    assert by_key["c2d_rate"]["format"] == "percent"
    assert by_key["total_clicks"].get("format") in {None, "number"}


def test_a_declared_percent_table_format_is_not_overruled() -> None:
    spec: dict[str, object] = {
        "widget": "tabular",
        "columns": [
            {
                "key": "c2d_rate",
                "label": "Click-to-FTD",
                "type": "number",
                "format": "percent",
            }
        ],
    }
    filled = fill_missing_table_formats(spec, [{"c2d_rate": 0.0134}])
    assert _columns(filled)[0]["format"] == "percent"


def test_fill_missing_formats_covers_every_data_family() -> None:
    rows: list[dict[str, object]] = [{"c2d_rate": Decimal("0.0036")}]

    kpi = fill_missing_formats(
        {"widget": "single_number", "value_key": "c2d_rate", "value": "0.0036"},
        rows,
    )
    assert kpi["format"] == "percent"

    trend = fill_missing_formats(
        {
            "widget": "time_trend",
            "series": {
                "name": "C2D",
                "value_key": "c2d_rate",
                "points": [{"x": "a", "y": 0.0036}],
            },
        },
        rows,
    )
    assert trend["y_format"] == "percent"

    breakdown = fill_missing_formats(
        {
            "widget": "ranked_breakdown",
            "value_key": "c2d_rate",
            "items": [{"label": "WCINO", "value": 0.0036}],
        },
        rows,
    )
    assert breakdown["value_format"] == "percent"

    table = fill_missing_formats(
        {
            "widget": "tabular",
            "columns": [
                {"key": "c2d_rate", "label": "C2D", "type": "number", "format": None}
            ],
        },
        rows,
    )
    assert _columns(table)[0]["format"] == "percent"

    pivot = fill_missing_formats(
        {
            "widget": "pivot_table",
            "columns": [{"key": "c2d_rate", "label": "C2D"}],
        },
        [{"c2d_rate": Decimal("0.0134"), "row_role": "detail", "operator": "WCINO"}],
    )
    assert _columns(pivot)[0]["format"] == "percent"


def test_a_share_named_column_outside_zero_to_one_is_not_a_percent() -> None:
    """`revenue_share` can be money: the values decide, the name only suggests."""
    assert (
        resolve_pivot_column_format(
            column_key="revenue_share", values=[2594896.31, 481059.71]
        )
        == "currency"
    )
