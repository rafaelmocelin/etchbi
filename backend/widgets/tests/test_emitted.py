"""Project the family the model emitted; never guess a measure column."""

from __future__ import annotations

from decimal import Decimal

from backend.widgets.emitted import project_emitted_widget
from backend.widgets.registry import WidgetRegistry


def test_kpi_extra_title_and_subtitle_are_stripped_not_rejected() -> None:
    """GLM writes subtitle/title onto a KPI. extra=forbid must not be a tool error."""
    spec = {
        "widget": "single_number",
        "version": 1,
        "eyebrow": "Last 30 days",
        "label": "Sessions",
        "value": "105230",
        "value_key": "sessions",
        "format": "number",
        "title": "Sessions",
        "subtitle": "Last 30 days",
    }
    rows: list[dict[str, object]] = [{"sessions": 105230}]

    projected = project_emitted_widget(spec, rows)

    assert projected is not None
    assert projected["widget"] == "single_number"
    assert "subtitle" not in projected
    assert "title" not in projected
    assert "comparison" not in projected
    WidgetRegistry().parse(projected)


def test_emitted_kpi_omits_a_null_comparison() -> None:
    """A Pydantic default of null is not a painted vs/yoy pill."""
    spec = {
        "widget": "single_number",
        "version": 1,
        "eyebrow": "CPA Revenue",
        "label": "CPA Revenue",
        "value": "127787",
        "value_key": "total_cpa",
        "format": "number",
        "comparison": None,
    }
    projected = project_emitted_widget(spec, [{"total_cpa": 127787}])

    assert projected is not None
    assert projected["widget"] == "single_number"
    assert projected["value_key"] == "total_cpa"
    assert "comparison" not in projected
    WidgetRegistry().parse(projected)


def test_tabular_integer_type_and_missing_rows_fill_from_sql() -> None:
    """Catalog type is string|number; fill rows and eyebrow instead of retrying."""
    spec = {
        "widget": "tabular",
        "version": 1,
        "title": "Performance by site",
        "columns": [
            {"key": "site", "label": "Site", "type": "string"},
            {"key": "clicks", "label": "Clicks", "type": "integer"},
            {"key": "s2d", "label": "S2D", "type": "number", "format": "number"},
            {"key": "c2d", "label": "C2D", "type": "number", "format": "percent"},
        ],
    }
    rows: list[dict[str, object]] = [
        {
            "site": "GSORG",
            "clicks": 1000,
            "s2d": Decimal("0.11"),
            "c2d": Decimal("10.4"),
        },
        {"site": "OUSC", "clicks": 800, "s2d": Decimal("0.08"), "c2d": Decimal("9.2")},
    ]

    projected = project_emitted_widget(spec, rows)

    assert projected is not None
    assert projected["widget"] == "tabular"
    assert projected["eyebrow"]
    projected_rows = projected["rows"]
    projected_columns = projected["columns"]
    assert isinstance(projected_rows, list)
    assert isinstance(projected_columns, list)
    assert len(projected_rows) == 2
    by_key = {
        column["key"]: column
        for column in projected_columns
        if isinstance(column, dict)
    }
    assert by_key["clicks"]["type"] == "number"
    assert by_key["s2d"]["format"] == "percent"
    assert by_key["c2d"]["format"] == "number"
    WidgetRegistry().parse(projected)


def test_ratio_format_on_a_unit_interval_kpi_coerces_to_percent() -> None:
    spec = {
        "widget": "single_number",
        "version": 1,
        "eyebrow": "Conversion",
        "label": "C2D",
        "value": "0.0033",
        "value_key": "c2d",
        "format": "ratio",
    }
    rows: list[dict[str, object]] = [{"c2d": Decimal("0.0033")}]

    projected = project_emitted_widget(spec, rows)

    assert projected is not None
    assert projected["widget"] == "single_number"
    assert projected["format"] == "percent"
    WidgetRegistry().parse(projected)


def test_unambiguous_kpi_fills_the_only_numeric_key() -> None:
    spec = {
        "widget": "single_number",
        "version": 1,
        "eyebrow": "Metric",
        "label": "Clicks",
        "value": "42",
        "format": "number",
    }
    rows: list[dict[str, object]] = [{"clicks": 42}]

    projected = project_emitted_widget(spec, rows)

    assert projected is not None
    assert projected["value_key"] == "clicks"
    assert str(projected["value"]).replace(",", "") in {"42", "42.0"}


def test_ambiguous_numeric_columns_without_a_key_are_not_guessed() -> None:
    spec = {
        "widget": "single_number",
        "version": 1,
        "eyebrow": "Metric",
        "label": "FTDs",
        "value": "101",
        "format": "number",
    }
    rows: list[dict[str, object]] = [{"clicks": 30560, "ftds": 101}]

    assert project_emitted_widget(spec, rows) is None


def test_sparse_trend_builds_when_time_and_measure_are_unambiguous() -> None:
    spec = {"widget": "time_trend", "version": 1}
    rows: list[dict[str, object]] = [
        {"day": "2026-04-01", "revenue": 123},
        {"day": "2026-04-02", "revenue": 150},
    ]

    projected = project_emitted_widget(spec, rows)

    assert projected is not None
    assert projected["widget"] == "time_trend"
    assert projected["x_key"] == "day"
    series = projected["series"]
    assert isinstance(series, dict)
    assert series["value_key"] == "revenue"
    points = series["points"]
    assert isinstance(points, list)
    assert len(points) == 2
    assert projected["y_format"] == "currency"
    WidgetRegistry().parse(projected)


def test_wrong_binding_is_not_silently_replaced() -> None:
    spec = {
        "widget": "time_trend",
        "version": 1,
        "eyebrow": "Revenue",
        "title": "Revenue by day",
        "x_label": "Day",
        "y_label": "Revenue",
        "x_key": "date",
        "series": {
            "name": "Revenue",
            "points": [{"x": "2026-04-01", "y": 123}],
            "value_key": "revenue",
        },
    }
    rows: list[dict[str, object]] = [{"day": "2026-04-01", "revenue": 123}]

    assert project_emitted_widget(spec, rows) is None


def test_painted_kpi_value_is_not_overwritten_by_later_rows() -> None:
    """A verification query with the same alias must not rewrite the answer."""
    spec = {
        "widget": "single_number",
        "version": 1,
        "eyebrow": "Conversion",
        "label": "C2D",
        "value": "0.33%",
        "value_key": "c2d",
        "format": "percent",
    }
    rows: list[dict[str, object]] = [
        {"c2d": Decimal("0.0033")},
        {"c2d": Decimal("0.99")},
    ]

    projected = project_emitted_widget(spec, rows)

    assert projected is not None
    assert projected["value"] == "0.33%"
    assert projected["value_key"] == "c2d"


def test_zero_one_counts_are_not_coerced_to_percent() -> None:
    spec = {
        "widget": "single_number",
        "version": 1,
        "eyebrow": "Metric",
        "label": "Flag",
        "value": "1",
        "value_key": "is_active",
        "format": "ratio",
    }
    rows: list[dict[str, object]] = [{"is_active": 1}, {"is_active": 0}]

    projected = project_emitted_widget(spec, rows)

    assert projected is not None
    assert projected["format"] == "number"


def test_an_authored_rate_trend_gets_percent_and_projects_points_from_rows() -> None:
    spec = {
        "widget": "time_trend",
        "version": 1,
        "eyebrow": "Conversion",
        "title": "Daily C2D",
        "x_label": "Day",
        "y_label": "C2D",
        "x_key": "day",
        "series": {
            "name": "C2D",
            "value_key": "c2d_rate",
            "points": [{"x": "Jun 4", "y": 0.0036}],
        },
    }
    rows: list[dict[str, object]] = [{"day": "Jun 4", "c2d_rate": Decimal("0.99")}]

    projected = project_emitted_widget(spec, rows)

    assert projected is not None
    assert projected["y_format"] == "percent"
    series = projected["series"]
    assert isinstance(series, dict)
    points = series["points"]
    assert isinstance(points, list)
    assert points[0]["x"] == "Jun 4"
    assert points[0]["y"] == 0.99


def test_an_illegal_chart_format_token_is_coerced_from_the_bound_column() -> None:
    spec = {
        "widget": "ranked_breakdown",
        "version": 1,
        "eyebrow": "Conversion",
        "title": "C2D by operator",
        "x_label": "C2D",
        "label_key": "operator",
        "value_key": "c2d",
        "value_format": "ratio",
        "items": [{"label": "WCINO", "value": 0.0036}],
    }
    rows: list[dict[str, object]] = [{"operator": "WCINO", "c2d": Decimal("0.0036")}]

    projected = project_emitted_widget(spec, rows)

    assert projected is not None
    assert projected["value_format"] == "percent"
    items = projected["items"]
    assert isinstance(items, list)
    first = items[0]
    assert isinstance(first, dict)
    assert first["value"] == 0.0036


def test_a_chat_table_with_null_c2d_format_fills_percent() -> None:
    spec = {
        "widget": "tabular",
        "version": 1,
        "eyebrow": "Operators",
        "title": "Top 5 operators by FTDs",
        "subtitle": "Jun 4-10, 2026",
        "columns": [
            {"key": "operator_tag", "label": "Operator", "type": "string"},
            {
                "key": "total_clicks",
                "label": "Clicks",
                "type": "number",
                "format": None,
            },
            {"key": "total_ftds", "label": "FTDs", "type": "number", "format": None},
            {
                "key": "c2d_rate",
                "label": "Click-to-FTD",
                "type": "number",
                "format": None,
            },
        ],
        "rows": [
            {
                "operator_tag": "WCINO",
                "total_clicks": 372,
                "total_ftds": 5,
                "c2d_rate": 0.013440860215053764,
            }
        ],
    }
    rows: list[dict[str, object]] = [
        {
            "operator_tag": "WCINO",
            "total_clicks": 372,
            "total_ftds": 5,
            "c2d_rate": Decimal("0.013440860215053764"),
        }
    ]

    projected = project_emitted_widget(spec, rows)

    assert projected is not None
    columns = projected["columns"]
    assert isinstance(columns, list)
    by_key = {
        str(column["key"]): column for column in columns if isinstance(column, dict)
    }
    assert by_key["c2d_rate"]["format"] == "percent"
    WidgetRegistry().parse(projected)


def test_an_authored_rate_kpi_without_format_fills_percent() -> None:
    spec = {
        "widget": "single_number",
        "version": 1,
        "eyebrow": "Conversion",
        "label": "C2D",
        "value": "0.0036",
        "value_key": "c2d_rate",
    }
    rows: list[dict[str, object]] = [{"c2d_rate": Decimal("0.0036")}]

    projected = project_emitted_widget(spec, rows)

    assert projected is not None
    assert projected["format"] == "percent"
    assert projected["value"] == "0.36%"
    WidgetRegistry().parse(projected)


def test_a_count_trend_without_y_format_does_not_project() -> None:
    spec = {
        "widget": "time_trend",
        "version": 1,
        "eyebrow": "Traffic",
        "title": "Daily clicks",
        "x_label": "Day",
        "y_label": "Clicks",
        "x_key": "day",
        "series": {
            "name": "Clicks",
            "value_key": "clicks",
            "points": [{"x": "Jun 4", "y": 190}],
        },
    }
    rows: list[dict[str, object]] = [{"day": "Jun 4", "clicks": 190}]

    assert project_emitted_widget(spec, rows) is None


def test_a_count_breakdown_without_value_format_does_not_project() -> None:
    spec = {
        "widget": "ranked_breakdown",
        "version": 1,
        "eyebrow": "Traffic",
        "title": "Clicks by operator",
        "x_label": "Clicks",
        "label_key": "operator",
        "value_key": "clicks",
        "items": [{"label": "WCINO", "value": 190}],
    }
    rows: list[dict[str, object]] = [{"operator": "WCINO", "clicks": 190}]

    assert project_emitted_widget(spec, rows) is None


def test_tabular_missing_column_type_is_inferred_from_values() -> None:
    spec = {
        "widget": "tabular",
        "version": 1,
        "title": "Revenue by region",
        "columns": [
            {"key": "region", "label": "Region"},
            {"key": "revenue", "label": "Revenue"},
        ],
    }
    rows: list[dict[str, object]] = [
        {"region": "EMEA", "revenue": 100},
        {"region": "APAC", "revenue": 80},
    ]

    projected = project_emitted_widget(spec, rows)

    assert projected is not None
    columns = projected["columns"]
    assert isinstance(columns, list)
    by_key = {column["key"]: column for column in columns if isinstance(column, dict)}
    assert by_key["region"]["type"] == "string"
    assert by_key["revenue"]["type"] == "number"
    WidgetRegistry().parse(projected)


def test_pivot_missing_eyebrow_and_rows_fill_from_sql() -> None:
    spec = {
        "widget": "pivot_table",
        "version": 1,
        "title": "Revenue by region",
        "group_key": "region",
        "columns": [{"key": "revenue", "label": "Revenue", "format": "number"}],
    }
    rows: list[dict[str, object]] = [
        {"region": "EMEA", "revenue": 100, "row_role": "detail"},
        {"region": None, "revenue": 180, "row_role": "total"},
    ]

    projected = project_emitted_widget(spec, rows)

    assert projected is not None
    assert projected["widget"] == "pivot_table"
    assert projected["eyebrow"]
    assert projected["group_label"]
    projected_rows = projected["rows"]
    assert isinstance(projected_rows, list)
    assert len(projected_rows) == 2
    WidgetRegistry().parse(projected)
