from __future__ import annotations

from typing import Any

import pytest

from backend.widgets.bindings import (
    binds_result_columns,
    declared_bindings,
    validate_authored_bindings,
)
from backend.widgets.registry import WidgetRegistry

registry = WidgetRegistry()


def _kpi(**overrides: Any) -> Any:
    spec: dict[str, Any] = {
        "widget": "single_number",
        "version": 1,
        "eyebrow": "Metric",
        "label": "Signups",
        "value": "30,560",
        "value_key": "total_signups",
        "format": "number",
    }
    spec.update(overrides)
    return registry.parse(spec)


def _trend(**overrides: Any) -> Any:
    spec: dict[str, Any] = {
        "widget": "time_trend",
        "version": 1,
        "eyebrow": "Time series",
        "title": "Daily signups",
        "x_label": "Day",
        "y_label": "Signups",
        "x_key": "day",
        "y_format": "number",
        "series": {
            "name": "Signups",
            "points": [{"x": "2026-04-01", "y": 12}],
            "value_key": "signups",
        },
    }
    spec.update(overrides)
    return registry.parse(spec)


def _breakdown(**overrides: Any) -> Any:
    spec: dict[str, Any] = {
        "widget": "ranked_breakdown",
        "version": 1,
        "eyebrow": "Breakdown",
        "title": "Signups by site",
        "x_label": "Signups",
        "label_key": "site_tag",
        "value_key": "signups",
        "value_format": "number",
        "items": [{"label": "GSORG", "value": 120}],
    }
    spec.update(overrides)
    return registry.parse(spec)


def _codes(findings: Any) -> list[str]:
    return [finding.code for finding in findings]


def _actual(finding: Any) -> str:
    """The finding's `actual`, which every check below is expected to fill in."""
    assert finding.actual is not None
    return str(finding.actual)


def test_dataless_widgets_bind_nothing() -> None:
    prose = registry.parse({"widget": "prose", "version": 1, "markdown": "hi"})
    assert binds_result_columns(prose) is False
    assert validate_authored_bindings(prose, [["anything"]]) == ()


def test_keyed_widgets_are_not_reported_by_this_check() -> None:
    """`tabular` addresses its result through columns[].key, checked elsewhere."""
    table = registry.parse(
        {
            "widget": "tabular",
            "version": 1,
            "eyebrow": "Rows",
            "title": "Sites",
            "columns": [{"key": "site_tag", "label": "Site", "type": "string"}],
            "rows": [{"site_tag": "GSORG"}],
        }
    )
    assert binds_result_columns(table) is False
    assert validate_authored_bindings(table, [["site_tag"]]) == ()


def test_fully_bound_kpi_resolves_against_its_result() -> None:
    assert validate_authored_bindings(_kpi(), [["total_signups"]]) == ()


def test_unbound_kpi_is_told_which_slots_to_fill() -> None:
    findings = validate_authored_bindings(
        _kpi(value_key=None, format=None), [["total_signups"]]
    )
    assert _codes(findings) == [
        "widget_bindings_not_declared",
        "single_number_format_not_declared",
    ]
    missing = findings[0]
    assert missing.severity == "repairable"
    assert missing.stage == "widget"
    assert "value_key" in (missing.expected or "")
    assert "value_key" in missing.repair_instruction


def test_kpi_bound_to_a_column_the_result_lacks_is_rejected() -> None:
    findings = validate_authored_bindings(
        _kpi(value_key="signups"), [["total_signups"]]
    )
    assert _codes(findings) == ["widget_bindings_unresolved"]
    assert "value_key='signups'" in _actual(findings[0])
    assert "total_signups" in (findings[0].expected or "")


def test_a_strip_card_binds_its_own_columns() -> None:
    card = {
        "label": "Sessions",
        "value": "1",
        "value_key": "sessions",
        "format": "number",
        "comparison": {
            "direction": "up",
            "delta": "+1%",
            "label": "July",
            "baseline_key": "july_sessions",
        },
    }
    strip = _kpi(cards=[card])

    assert declared_bindings(strip) == {
        "value_key": "total_signups",
        "cards[0].value_key": "sessions",
        "cards[0].comparison.baseline_key": "july_sessions",
    }
    assert (
        validate_authored_bindings(
            strip, [["total_signups", "sessions", "july_sessions"]]
        )
        == ()
    )
    findings = validate_authored_bindings(strip, [["total_signups", "sessions"]])
    assert _codes(findings) == ["widget_bindings_unresolved"]
    assert "cards[0].comparison.baseline_key='july_sessions'" in _actual(findings[0])


def test_a_strip_with_an_unbound_headline_is_not_a_valid_spec() -> None:
    with pytest.raises(Exception, match="complete or absent"):
        _kpi(
            value_key=None,
            format=None,
            cards=[{"label": "Sessions", "value": "1", "value_key": "sessions"}],
        )


def test_a_case_only_mismatch_is_still_rejected_but_names_the_column() -> None:
    """The projection will do an exact lookup, so near-misses cannot pass."""
    findings = validate_authored_bindings(
        _kpi(value_key="Total_Signups"), [["total_signups"]]
    )
    assert _codes(findings) == ["widget_bindings_unresolved"]
    assert "'Total_Signups' -> 'total_signups'" in findings[0].repair_instruction


def test_kpi_must_declare_what_its_number_is() -> None:
    findings = validate_authored_bindings(_kpi(format=None), [["total_signups"]])
    assert _codes(findings) == ["single_number_format_not_declared"]
    assert "currency" in findings[0].repair_instruction
    assert "amount" not in findings[0].repair_instruction


@pytest.mark.parametrize("declared", ["number", "currency", "percent"])
def test_every_catalog_format_satisfies_the_authoring_check(declared: str) -> None:
    assert validate_authored_bindings(_kpi(format=declared), [["total_signups"]]) == ()


def test_comparison_baseline_must_also_resolve() -> None:
    kpi = _kpi(
        comparison={
            "direction": "up",
            "delta": "+12%",
            "label": "vs. previous 30 days",
            "baseline_key": "prior_signups",
        }
    )
    assert declared_bindings(kpi) == {
        "value_key": "total_signups",
        "comparison.baseline_key": "prior_signups",
    }
    assert validate_authored_bindings(kpi, [["total_signups", "prior_signups"]]) == ()
    findings = validate_authored_bindings(kpi, [["total_signups"]])
    assert _codes(findings) == ["widget_bindings_unresolved"]
    assert "comparison.baseline_key='prior_signups'" in _actual(findings[0])


def test_bindings_must_all_come_from_one_result_not_the_union() -> None:
    """Split bindings cannot be re-projected from a single result later."""
    kpi = _kpi(
        comparison={
            "direction": "up",
            "delta": "+12%",
            "label": "vs. previous 30 days",
            "baseline_key": "prior_signups",
        }
    )
    findings = validate_authored_bindings(kpi, [["total_signups"], ["prior_signups"]])
    assert _codes(findings) == ["widget_bindings_unresolved"]


def test_the_closest_result_is_the_one_reported() -> None:
    kpi = _kpi(
        comparison={
            "direction": "up",
            "delta": "+12%",
            "label": "vs. previous 30 days",
            "baseline_key": "prior_signups",
        }
    )
    findings = validate_authored_bindings(
        kpi, [["unrelated"], ["total_signups", "something_else"]]
    )
    assert "something_else" in (findings[0].expected or "")
    assert "unrelated" not in (findings[0].expected or "")


def test_declared_bindings_with_no_result_at_all_is_rejected() -> None:
    findings = validate_authored_bindings(_kpi(), [])
    assert _codes(findings) == ["widget_bindings_unresolved"]
    assert _actual(findings[0]) == "no successful SQL result in this turn"


def test_trend_binds_its_x_axis_and_each_series() -> None:
    assert validate_authored_bindings(_trend(), [["day", "signups"]]) == ()
    findings = validate_authored_bindings(_trend(), [["day"]])
    assert "series.value_key='signups'" in _actual(findings[0])


def test_multi_series_trend_binds_every_series_column() -> None:
    trend = _trend(
        y_format=None,
        series=[
            {
                "name": "Clicks",
                "points": [{"x": "2026-04-01", "y": 100}],
                "value_key": "clicks",
            },
            {
                "name": "Signups",
                "points": [{"x": "2026-04-01", "y": 12}],
                "value_key": "signups",
            },
        ]
    )
    assert declared_bindings(trend) == {
        "x_key": "day",
        "series[0].value_key": "clicks",
        "series[1].value_key": "signups",
    }
    assert validate_authored_bindings(trend, [["day", "clicks", "signups"]]) == ()
    findings = validate_authored_bindings(trend, [["day", "clicks"]])
    assert "series[1].value_key='signups'" in _actual(findings[0])


def test_breakdown_binds_label_and_value() -> None:
    assert validate_authored_bindings(_breakdown(), [["site_tag", "signups"]]) == ()
    findings = validate_authored_bindings(_breakdown(), [["site_tag"]])
    assert "value_key='signups'" in _actual(findings[0])


def test_multi_series_breakdown_binds_each_series_column() -> None:
    breakdown = _breakdown(
        value_key=None,
        value_format=None,
        items=[
            {
                "label": "GSORG",
                "series": [
                    {"name": "Clicks", "value": 100, "value_key": "clicks"},
                    {"name": "Signups", "value": 12, "value_key": "signups"},
                ],
            }
        ],
    )
    assert declared_bindings(breakdown) == {
        "label_key": "site_tag",
        "series[0].value_key": "clicks",
        "series[1].value_key": "signups",
    }
    columns = ["site_tag", "clicks", "signups"]
    assert validate_authored_bindings(breakdown, [columns]) == ()


def test_single_series_trend_must_declare_y_format() -> None:
    findings = validate_authored_bindings(_trend(y_format=None), [["day", "signups"]])
    assert _codes(findings) == ["time_trend_y_format_not_declared"]
    assert findings[0].severity == "repairable"
    assert "currency" in findings[0].repair_instruction
    assert "amount" not in findings[0].repair_instruction


def test_a_one_item_series_list_still_requires_y_format() -> None:
    trend = _trend(
        y_format=None,
        series=[
            {
                "name": "Signups",
                "points": [{"x": "2026-04-01", "y": 12}],
                "value_key": "signups",
            }
        ],
    )
    findings = validate_authored_bindings(trend, [["day", "signups"]])
    assert _codes(findings) == ["time_trend_y_format_not_declared"]


def test_single_series_breakdown_must_declare_value_format() -> None:
    findings = validate_authored_bindings(
        _breakdown(value_format=None), [["site_tag", "signups"]]
    )
    assert _codes(findings) == ["ranked_breakdown_value_format_not_declared"]
    assert "currency" in findings[0].repair_instruction
    assert "amount" not in findings[0].repair_instruction


@pytest.mark.parametrize("declared", ["number", "currency", "percent", "compact"])
def test_every_chart_format_satisfies_the_authoring_check(declared: str) -> None:
    assert (
        validate_authored_bindings(_trend(y_format=declared), [["day", "signups"]])
        == ()
    )
    assert (
        validate_authored_bindings(
            _breakdown(value_format=declared), [["site_tag", "signups"]]
        )
        == ()
    )
