from __future__ import annotations

import re
from typing import Any

import pytest
from pydantic import ValidationError

from backend.widgets.specs import (
    PivotTableRowSpec,
    PivotTableWidgetSpec,
    RankedBreakdownWidgetSpec,
    SectionHeadingWidgetSpec,
    TabularWidgetSpec,
)


def _pivot_spec_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "widget": "pivot_table",
        "version": 1,
        "eyebrow": "Pivot",
        "title": "Operators by sitemap",
        "group_label": "Sitemap",
        "group_key": "sitemap",
        "columns": [
            {"key": "operator", "label": "Operator", "format": "string"},
            {"key": "op_clicks", "label": "Op. clicks", "format": "integer"},
        ],
        "rows": [
            {
                "row_role": "detail",
                "group": "Best Online Casinos",
                "cells": {"operator": "duckyluck", "op_clicks": 341},
            },
            {
                "row_role": "subtotal",
                "group": "Best Online Casinos",
                "cells": {"operator": None, "op_clicks": 341},
            },
            {
                "row_role": "total",
                "group": None,
                "cells": {"operator": None, "op_clicks": 341},
            },
        ],
    }
    payload.update(overrides)
    return payload


def test_pivot_table_spec_accepts_detail_subtotal_and_total_rows() -> None:
    spec = PivotTableWidgetSpec.model_validate(_pivot_spec_payload())

    assert [row.row_role for row in spec.rows] == ["detail", "subtotal", "total"]
    assert spec.rows[-1].group is None
    assert spec.group_key == "sitemap"


def test_pivot_table_spec_accepts_conditional_formatting_rules() -> None:
    spec = PivotTableWidgetSpec.model_validate(
        _pivot_spec_payload(
            conditional_formatting=[
                {
                    "column_key": "op_clicks",
                    "operator": "lt",
                    "value": 200,
                    "tone": "ochre",
                    "scope": "row",
                    "row_role": "detail",
                }
            ]
        )
    )

    assert spec.conditional_formatting is not None
    assert spec.conditional_formatting[0].column_key == "op_clicks"


def test_tabular_spec_accepts_conditional_formatting_rules() -> None:
    spec = TabularWidgetSpec.model_validate(
        {
            "widget": "tabular",
            "version": 1,
            "eyebrow": "Table",
            "title": "Operator conversion",
            "columns": [
                {"key": "operator", "label": "Operator", "type": "string"},
                {"key": "ftd_rate", "label": "FTD rate", "type": "number"},
            ],
            "rows": [{"operator": "duckyluck", "ftd_rate": 0.083}],
            "conditional_formatting": [
                {
                    "column_key": "ftd_rate",
                    "operator": "lt",
                    "value": 0.1,
                    "tone": "crimson",
                }
            ],
        }
    )

    assert spec.conditional_formatting is not None
    assert spec.conditional_formatting[0].tone == "crimson"


def test_section_heading_spec_accepts_optional_eyebrow() -> None:
    spec = SectionHeadingWidgetSpec.model_validate(
        {
            "widget": "section_heading",
            "version": 1,
            "eyebrow": "Executive summary",
            "text": "Revenue performance",
        }
    )

    assert spec.eyebrow == "Executive summary"
    assert spec.text == "Revenue performance"


def test_time_trend_spec_accepts_multiple_series_with_shared_x_values() -> None:
    from backend.widgets.specs import TimeTrendWidgetSpec

    spec = TimeTrendWidgetSpec.model_validate(
        {
            "widget": "time_trend",
            "version": 1,
            "eyebrow": "Time series",
            "title": "Clicks, signups, and FTDs",
            "x_label": "Day",
            "y_label": "Count",
            "series": [
                {
                    "name": "Clicks",
                    "points": [
                        {"x": "2026-04-01", "y": 1240},
                        {"x": "2026-04-02", "y": 1380},
                    ],
                },
                {
                    "name": "Signups",
                    "points": [
                        {"x": "2026-04-01", "y": 182},
                        {"x": "2026-04-02", "y": 201},
                    ],
                },
            ],
        }
    )

    assert isinstance(spec.series, list)
    assert [series.name for series in spec.series] == ["Clicks", "Signups"]


def test_time_trend_spec_accepts_y_format() -> None:
    from backend.widgets.specs import TimeTrendWidgetSpec

    spec = TimeTrendWidgetSpec.model_validate(_trend_payload(y_format="percent"))
    assert spec.y_format == "percent"


def test_time_trend_spec_rejects_unknown_y_format() -> None:
    from backend.widgets.specs import TimeTrendWidgetSpec

    with pytest.raises(ValidationError):
        TimeTrendWidgetSpec.model_validate(_trend_payload(y_format="ratio"))


def test_ranked_breakdown_spec_accepts_value_format() -> None:
    from backend.widgets.specs import RankedBreakdownWidgetSpec

    spec = RankedBreakdownWidgetSpec.model_validate(
        _breakdown_payload(value_format="percent")
    )
    assert spec.value_format == "percent"


def _two_period_payload(**overrides: object) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "widget": "time_trend",
        "version": 1,
        "eyebrow": "Time series",
        "title": "Revenue by week",
        "x_label": "Week",
        "y_label": "Revenue",
        "series": [
            {
                "name": "Current",
                "points": [{"x": "2026-07-27", "y": 7}, {"x": "2026-08-03", "y": None}],
            },
            {
                "name": "Previous",
                "points": [{"x": "2026-07-27", "y": None}, {"x": "2026-08-03", "y": 9}],
            },
        ],
    }
    payload.update(overrides)
    return payload


def test_time_trend_multi_series_may_have_a_null_y_where_a_series_has_no_value() -> (
    None
):
    from backend.widgets.specs import TimeTrendWidgetSpec

    spec = TimeTrendWidgetSpec.model_validate(_two_period_payload())

    assert isinstance(spec.series, list)
    assert [point.y for point in spec.series[0].points] == [7, None]


def test_time_trend_single_series_still_needs_a_y_at_every_x() -> None:
    from backend.widgets.specs import TimeTrendWidgetSpec

    payload = _two_period_payload()
    payload["series"] = payload["series"][0]

    with pytest.raises(ValidationError, match="needs a y at every x"):
        TimeTrendWidgetSpec.model_validate(payload)


def test_time_trend_spec_rejects_mismatched_multi_series_x_values() -> None:
    from backend.widgets.specs import TimeTrendWidgetSpec

    with pytest.raises(ValidationError, match="share x values"):
        TimeTrendWidgetSpec.model_validate(
            {
                "widget": "time_trend",
                "version": 1,
                "eyebrow": "Time series",
                "title": "Clicks and signups",
                "x_label": "Day",
                "y_label": "Count",
                "series": [
                    {
                        "name": "Clicks",
                        "points": [
                            {"x": "2026-04-01", "y": 1240},
                            {"x": "2026-04-02", "y": 1380},
                        ],
                    },
                    {
                        "name": "Signups",
                        "points": [
                            {"x": "2026-04-01", "y": 182},
                            {"x": "2026-04-03", "y": 193},
                        ],
                    },
                ],
            }
        )


def test_pivot_table_total_row_may_omit_group_entirely() -> None:
    row = PivotTableRowSpec.model_validate(
        {"row_role": "total", "cells": {"op_clicks": 613}}
    )

    assert row.group is None


@pytest.mark.parametrize("row_role", ("detail", "subtotal"))
def test_pivot_table_grouped_rows_require_a_group_value(row_role: str) -> None:
    with pytest.raises(ValidationError, match="require a group value"):
        PivotTableRowSpec.model_validate(
            {"row_role": row_role, "group": None, "cells": {"op_clicks": 1}}
        )


def test_pivot_table_total_row_rejects_a_group_value() -> None:
    with pytest.raises(ValidationError, match="must not carry a group value"):
        PivotTableRowSpec.model_validate(
            {
                "row_role": "total",
                "group": "Best Online Casinos",
                "cells": {"op_clicks": 613},
            }
        )


def test_pivot_table_rejects_group_key_colliding_with_a_column_key() -> None:
    with pytest.raises(ValidationError, match="group_key"):
        PivotTableWidgetSpec.model_validate(_pivot_spec_payload(group_key="operator"))


def test_pivot_table_rejects_reserved_group_key() -> None:
    with pytest.raises(ValidationError, match="reserved row_role"):
        PivotTableWidgetSpec.model_validate(_pivot_spec_payload(group_key="row_role"))


@pytest.mark.parametrize(
    ("cells", "message"),
    (
        ({"operator": "duckyluck"}, "missing: op_clicks"),
        (
            {"operator": "duckyluck", "op_clicks": 341, "extra_metric": 9},
            "unexpected: extra_metric",
        ),
    ),
)
def test_pivot_table_rejects_rows_whose_cells_do_not_match_columns(
    cells: dict[str, object],
    message: str,
) -> None:
    with pytest.raises(ValidationError, match=message):
        PivotTableWidgetSpec.model_validate(
            _pivot_spec_payload(
                rows=[
                    {
                        "row_role": "detail",
                        "group": "Best Online Casinos",
                        "cells": cells,
                    }
                ]
            )
        )


def test_pivot_table_rejects_unknown_row_role_and_format() -> None:
    with pytest.raises(ValidationError):
        PivotTableWidgetSpec.model_validate(
            _pivot_spec_payload(
                rows=[
                    {
                        "row_role": "summary",
                        "group": "Best Online Casinos",
                        "cells": {"operator": "duckyluck", "op_clicks": 1},
                    }
                ]
            )
        )

    with pytest.raises(ValidationError):
        PivotTableWidgetSpec.model_validate(
            _pivot_spec_payload(
                columns=[{"key": "op_clicks", "label": "Op. clicks", "format": "money"}]
            )
        )


def test_pivot_table_rejects_extra_fields() -> None:
    with pytest.raises(ValidationError):
        PivotTableWidgetSpec.model_validate(_pivot_spec_payload(sort="asc"))


def test_pivot_table_rejects_conditional_formatting_unknown_column() -> None:
    with pytest.raises(ValidationError, match="existing column"):
        PivotTableWidgetSpec.model_validate(
            _pivot_spec_payload(
                conditional_formatting=[
                    {
                        "column_key": "missing",
                        "operator": "lt",
                        "value": 200,
                        "tone": "ochre",
                    }
                ]
            )
        )


def test_pivot_table_rejects_conditional_formatting_string_column() -> None:
    with pytest.raises(ValidationError, match="numeric columns"):
        PivotTableWidgetSpec.model_validate(
            _pivot_spec_payload(
                conditional_formatting=[
                    {
                        "column_key": "operator",
                        "operator": "lt",
                        "value": 200,
                        "tone": "ochre",
                    }
                ]
            )
        )


def test_tabular_rejects_conditional_formatting_row_role() -> None:
    with pytest.raises(ValidationError, match="must not set row_role"):
        TabularWidgetSpec.model_validate(
            {
                "widget": "tabular",
                "version": 1,
                "eyebrow": "Table",
                "title": "Operator conversion",
                "columns": [
                    {"key": "operator", "label": "Operator", "type": "string"},
                    {"key": "ftd_rate", "label": "FTD rate", "type": "number"},
                ],
                "rows": [{"operator": "duckyluck", "ftd_rate": 0.083}],
                "conditional_formatting": [
                    {
                        "column_key": "ftd_rate",
                        "operator": "lt",
                        "value": 0.1,
                        "tone": "crimson",
                        "row_role": "detail",
                    }
                ],
            }
        )


# ── ranked_breakdown multi-series ─────────────────────────────────────────────


def _ranked_multi_series_payload(**overrides: object) -> dict[str, Any]:
    payload: dict[str, object] = {
        "widget": "ranked_breakdown",
        "version": 1,
        "eyebrow": "Funnel",
        "title": "Clicks, signups, and FTDs by operator",
        "x_label": "Clicks / Signups / FTDs",
        "items": [
            {
                "label": "duckyluck",
                "series": [
                    {"name": "Clicks", "value": 341},
                    {"name": "Signups", "value": 12},
                    {"name": "FTDs", "value": 1},
                ],
            },
            {
                "label": "bovada",
                "series": [
                    {"name": "Clicks", "value": 181},
                    {"name": "Signups", "value": 8},
                    {"name": "FTDs", "value": 1},
                ],
            },
        ],
    }
    payload.update(overrides)
    return payload


def test_ranked_breakdown_accepts_multi_series_items() -> None:
    from backend.widgets.specs import RankedBreakdownWidgetSpec

    spec = RankedBreakdownWidgetSpec.model_validate(_ranked_multi_series_payload())

    assert spec.items[0].series is not None
    assert spec.items[0].value is None
    assert [s.name for s in spec.items[0].series] == ["Clicks", "Signups", "FTDs"]


def test_ranked_breakdown_multi_series_rejects_total() -> None:
    from backend.widgets.specs import RankedBreakdownWidgetSpec

    with pytest.raises(ValidationError, match="does not support 'total'"):
        RankedBreakdownWidgetSpec.model_validate(
            _ranked_multi_series_payload(total="$522")
        )


def test_ranked_breakdown_multi_series_rejects_mismatched_names() -> None:
    from backend.widgets.specs import RankedBreakdownWidgetSpec

    payload = _ranked_multi_series_payload()
    payload["items"][1]["series"] = [
        {"name": "Clicks", "value": 181},
        {"name": "FTDs", "value": 1},
    ]
    with pytest.raises(ValidationError, match="same series names"):
        RankedBreakdownWidgetSpec.model_validate(payload)


def test_ranked_breakdown_multi_series_rejects_mixing_value_and_series() -> None:
    from backend.widgets.specs import RankedBreakdownWidgetSpec

    payload = _ranked_multi_series_payload()
    payload["items"][1] = {"label": "bovada", "value": 181}
    with pytest.raises(ValidationError, match="Cannot mix"):
        RankedBreakdownWidgetSpec.model_validate(payload)


def test_ranked_breakdown_multi_series_rejects_delta_on_series_item() -> None:
    from backend.widgets.specs import RankedBreakdownWidgetSpec

    payload = _ranked_multi_series_payload()
    payload["items"][0]["delta"] = {"direction": "up", "text": "+10%"}
    with pytest.raises(ValidationError, match="not supported for multi-series"):
        RankedBreakdownWidgetSpec.model_validate(payload)


def test_ranked_breakdown_multi_series_rejects_both_value_and_series() -> None:
    from backend.widgets.specs import RankedBreakdownItemSpec

    with pytest.raises(ValidationError, match="not both"):
        RankedBreakdownItemSpec.model_validate(
            {
                "label": "x",
                "value": 1,
                "series": [{"name": "A", "value": 1}],
            }
        )


def test_ranked_breakdown_multi_series_requires_at_least_two_series() -> None:
    from backend.widgets.specs import RankedBreakdownWidgetSpec

    payload = _ranked_multi_series_payload()
    payload["items"][0]["series"] = [{"name": "Clicks", "value": 341}]
    payload["items"][1]["series"] = [{"name": "Clicks", "value": 181}]
    with pytest.raises(ValidationError, match="2-5 series"):
        RankedBreakdownWidgetSpec.model_validate(payload)


def test_ranked_breakdown_single_value_still_works() -> None:
    from backend.widgets.specs import RankedBreakdownWidgetSpec

    spec = RankedBreakdownWidgetSpec.model_validate(
        {
            "widget": "ranked_breakdown",
            "version": 1,
            "eyebrow": "Breakdown",
            "title": "Revenue by region",
            "x_label": "Revenue",
            "items": [{"label": "APAC", "value": 7600000}],
        }
    )

    assert spec.items[0].value == 7600000
    assert spec.items[0].series is None


# ─── result bindings ────────────────────────────────────────────────────────
#
# `tabular` and `pivot_table` have always named the result column behind every
# rendered cell; the KPI, trend and breakdown specs did not, so every stage that
# rebuilt one from fresh rows had to guess which column a number came from. These
# tests pin the two halves of that contract: a spec written before bindings
# existed stays valid forever, and a *partly* bound spec — which would read as
# addressed and then still need a guess — is refused.


def _kpi_payload(**overrides: object) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "widget": "single_number",
        "version": 1,
        "eyebrow": "Metric",
        "label": "Total clicks",
        "value": "30,560",
    }
    payload.update(overrides)
    return payload


def _trend_payload(**overrides: object) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "widget": "time_trend",
        "version": 1,
        "eyebrow": "Time series",
        "title": "Daily clicks",
        "x_label": "Day",
        "y_label": "Clicks",
        "series": {"name": "Clicks", "points": [{"x": "2026-06-10", "y": 13}]},
    }
    payload.update(overrides)
    return payload


def _breakdown_payload(**overrides: object) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "widget": "ranked_breakdown",
        "version": 1,
        "eyebrow": "Breakdown",
        "title": "Top sites by FTDs",
        "x_label": "FTDs",
        "items": [{"label": "OUSC", "value": 24}],
    }
    payload.update(overrides)
    return payload


@pytest.mark.parametrize(
    ("label", "payload"),
    (
        ("kpi", _kpi_payload()),
        (
            "kpi with comparison",
            _kpi_payload(
                comparison={
                    "direction": "up",
                    "delta": "+56.0%",
                    "label": "vs. prior 30 days",
                }
            ),
        ),
        ("trend", _trend_payload()),
        ("breakdown", _breakdown_payload()),
    ),
)
def test_specs_written_before_bindings_existed_stay_valid(
    label: str,
    payload: dict[str, Any],
) -> None:
    from backend.widgets.registry import WidgetRegistry

    assert WidgetRegistry().parse(payload) is not None, label


def test_kpi_records_the_column_its_number_came_from() -> None:
    from backend.widgets.specs import SingleNumberWidgetSpec

    spec = SingleNumberWidgetSpec.model_validate(
        _kpi_payload(value_key="total_clicks", format="number")
    )

    assert spec.value_key == "total_clicks"
    assert spec.format == "number"


def test_kpi_cannot_declare_a_compact_format() -> None:
    from backend.widgets.specs import SingleNumberWidgetSpec

    # "$30.56K" where "$30,560" belongs is the defect the field exists to stop,
    # so the catalog does not let a spec ask for it in the first place.
    with pytest.raises(ValidationError):
        SingleNumberWidgetSpec.model_validate(
            _kpi_payload(value_key="total_clicks", format="compact")
        )


def test_a_binding_cannot_be_an_empty_column_name() -> None:
    from backend.widgets.specs import SingleNumberWidgetSpec

    with pytest.raises(ValidationError):
        SingleNumberWidgetSpec.model_validate(_kpi_payload(value_key=""))


@pytest.mark.parametrize(
    ("label", "payload", "missing"),
    (
        (
            "kpi keeps a comparison it cannot rebuild",
            _kpi_payload(
                value_key="total_signups",
                comparison={
                    "direction": "up",
                    "delta": "+56.0%",
                    "label": "vs. prior 30 days",
                },
            ),
            "comparison.baseline_key",
        ),
        (
            "kpi binds only the comparison",
            _kpi_payload(
                comparison={
                    "direction": "up",
                    "delta": "+56.0%",
                    "label": "vs. prior 30 days",
                    "baseline_key": "prior_signups",
                }
            ),
            "value_key",
        ),
        (
            "trend names the x column but not the measure",
            _trend_payload(x_key="event_date"),
            "series.value_key",
        ),
        (
            "trend names the measure but not the x column",
            _trend_payload(
                series={
                    "name": "Clicks",
                    "value_key": "total_clicks",
                    "points": [{"x": "2026-06-10", "y": 13}],
                }
            ),
            "x_key",
        ),
        (
            "trend binds one of two series",
            _trend_payload(
                x_key="event_date",
                series=[
                    {
                        "name": "Clicks",
                        "value_key": "total_clicks",
                        "points": [{"x": "2026-06-10", "y": 13}],
                    },
                    {"name": "FTDs", "points": [{"x": "2026-06-10", "y": 1}]},
                ],
            ),
            "series[1].value_key",
        ),
        (
            "breakdown names the dimension but not the measure",
            _breakdown_payload(label_key="site_tag"),
            "value_key",
        ),
        (
            "breakdown names the measure but not the dimension",
            _breakdown_payload(value_key="total_ftds"),
            "label_key",
        ),
    ),
)
def test_a_partly_bound_spec_is_refused_and_says_what_is_missing(
    label: str,
    payload: dict[str, Any],
    missing: str,
) -> None:
    from backend.shared.errors import WidgetSpecError
    from backend.widgets.registry import WidgetRegistry

    with pytest.raises(WidgetSpecError, match=re.escape(missing)):
        WidgetRegistry().parse(payload)


def test_two_trend_series_cannot_read_the_same_result_column() -> None:
    from backend.widgets.specs import TimeTrendWidgetSpec

    with pytest.raises(ValidationError, match="distinct result columns"):
        TimeTrendWidgetSpec.model_validate(
            _trend_payload(
                x_key="event_date",
                series=[
                    {
                        "name": "Clicks",
                        "value_key": "total_clicks",
                        "points": [{"x": "2026-06-10", "y": 13}],
                    },
                    {
                        "name": "FTDs",
                        "value_key": "total_clicks",
                        "points": [{"x": "2026-06-10", "y": 1}],
                    },
                ],
            )
        )


def test_multi_series_breakdown_binds_per_series_not_at_the_widget_level() -> None:
    from backend.widgets.specs import RankedBreakdownWidgetSpec

    payload = _ranked_multi_series_payload(label_key="operator", value_key="total_ftds")
    for item in payload["items"]:
        for series in item["series"]:
            series["value_key"] = f"total_{series['name'].lower()}"

    with pytest.raises(ValidationError, match="widget-level value_key"):
        RankedBreakdownWidgetSpec.model_validate(payload)


def test_a_breakdown_series_reads_one_column_on_every_row() -> None:
    from backend.widgets.specs import RankedBreakdownWidgetSpec

    payload = _ranked_multi_series_payload(label_key="operator")
    for item in payload["items"]:
        for series in item["series"]:
            series["value_key"] = f"total_{series['name'].lower()}"
    payload["items"][1]["series"][0]["value_key"] = "clicks_somewhere_else"

    with pytest.raises(ValidationError, match="same result column per series"):
        RankedBreakdownWidgetSpec.model_validate(payload)


# --- AV-4: the bar comparison slot and the caption ---------------------------


def _bound_breakdown_payload(**overrides: object) -> dict[str, Any]:
    payload: dict[str, object] = {
        "widget": "ranked_breakdown",
        "version": 1,
        "eyebrow": "Ranking",
        "title": "Revenue by region",
        "x_label": "Revenue",
        "label_key": "region",
        "value_key": "revenue",
        "items": [{"label": "Europe", "value": 120}, {"label": "Asia", "value": 80}],
    }
    payload.update(overrides)
    return payload


def test_a_stored_breakdown_with_no_comparison_still_validates() -> None:
    from backend.widgets.specs import RankedBreakdownWidgetSpec

    spec = RankedBreakdownWidgetSpec.model_validate(_bound_breakdown_payload())

    assert spec.comparison is None
    assert spec.caption is None
    assert "comparison.baseline_key" not in spec.binding_slots()


def test_a_breakdown_comparison_binds_its_baseline_column() -> None:
    from backend.widgets.specs import RankedBreakdownWidgetSpec

    spec = RankedBreakdownWidgetSpec.model_validate(
        _bound_breakdown_payload(
            comparison={"name": "Previous period", "baseline_key": "prior"},
            items=[
                {"label": "Europe", "value": 120, "baseline": 100},
                {"label": "Asia", "value": 80},
            ],
        )
    )

    assert spec.binding_slots()["comparison.baseline_key"] == "prior"
    assert spec.items[0].baseline == 100
    assert spec.items[1].baseline is None


def test_a_breakdown_comparison_must_be_bound_with_the_rest() -> None:
    from backend.widgets.specs import RankedBreakdownWidgetSpec

    with pytest.raises(ValidationError, match="complete or absent"):
        RankedBreakdownWidgetSpec.model_validate(
            _bound_breakdown_payload(comparison={"name": "Previous period"})
        )


def test_a_breakdown_comparison_is_refused_beside_several_series() -> None:
    from backend.widgets.specs import RankedBreakdownWidgetSpec

    payload = _ranked_multi_series_payload(
        label_key="operator",
        comparison={"name": "Previous period", "baseline_key": "prior"},
    )
    for item in payload["items"]:
        for series in item["series"]:
            series["value_key"] = f"total_{series['name'].lower()}"

    with pytest.raises(ValidationError, match="single-value items"):
        RankedBreakdownWidgetSpec.model_validate(payload)


def test_a_multi_series_item_has_no_baseline() -> None:
    from backend.widgets.specs import RankedBreakdownItemSpec

    with pytest.raises(ValidationError, match="Baseline is not supported"):
        RankedBreakdownItemSpec.model_validate(
            {
                "label": "Europe",
                "baseline": 5,
                "series": [{"name": "A", "value": 1}, {"name": "B", "value": 2}],
            }
        )


def _ranked_payload(**overrides: object) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "widget": "ranked_breakdown",
        "version": 1,
        "eyebrow": "Ranking",
        "title": "Revenue by site",
        "x_label": "Revenue",
        "label_key": "site",
        "value_key": "revenue",
        "detail_key": "change",
        "detail_format": "percent",
        "items": [{"label": "a", "value": 1, "detail": 0.2}],
    }
    payload.update(overrides)
    return payload


def test_ranked_breakdown_detail_signed_is_an_optional_bool() -> None:
    assert RankedBreakdownWidgetSpec(**_ranked_payload()).detail_signed is None
    signed = RankedBreakdownWidgetSpec(**_ranked_payload(detail_signed=True))
    assert signed.detail_signed is True
    with pytest.raises(ValidationError):
        RankedBreakdownWidgetSpec(**_ranked_payload(detail_signed="maybe"))


def test_ranked_breakdown_detail_signed_needs_single_value_items() -> None:
    with pytest.raises(ValidationError, match="detail requires single-value"):
        RankedBreakdownWidgetSpec(
            **_ranked_payload(
                value_key=None,
                detail_key=None,
                detail_format=None,
                detail_signed=True,
                items=[
                    {
                        "label": "a",
                        "series": [
                            {"name": "x", "value": 1, "value_key": "x"},
                            {"name": "y", "value": 2, "value_key": "y"},
                        ],
                    }
                ],
            )
        )
