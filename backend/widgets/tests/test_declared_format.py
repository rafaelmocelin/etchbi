"""A format check answers with the tile, and tolerates only what a widget lacks.

Checkpoint 8 put a conversion rate on a dashboard as ``0.0033``. The contract
said ``ratio``, which no KPI spec accepts; the agent settled for ``number``; and
the check that should have caught it was reading the contract rather than the
tile, so it raised the same mismatch against a neighbouring table that was
rendering ``0.78%`` exactly as asked. One confusion, one false negative and one
false positive.

These cases pin the two rules that separate those: what a widget can express,
and what a widget says it did.
"""

from __future__ import annotations

from backend.widgets.declared_format import (
    declared_measure_formats,
    format_satisfies,
    widget_format,
)


def test_a_kpi_cannot_be_asked_for_a_format_it_has_no_word_for() -> None:
    # `single_number` accepts number/currency/percent. `ratio`, `integer` and
    # `duration` are contract vocabulary with no KPI spelling, so each resolves
    # to the widget's word for a quantity instead of being handed over as-is.
    assert widget_format("ratio", "single_number") == "number"
    assert widget_format("integer", "single_number") == "number"
    assert widget_format("duration", "single_number") == "number"
    assert widget_format("percent", "single_number") == "percent"
    assert widget_format("currency", "single_number") == "currency"


def test_a_pivot_column_keeps_the_tokens_it_actually_has() -> None:
    # The pivot catalog is the widest: it declares `ratio` and `integer` itself,
    # so nothing is approximated for it.
    assert widget_format("ratio", "pivot_table") == "ratio"
    assert widget_format("integer", "pivot_table") == "integer"
    assert widget_format("duration", "pivot_table") == "number"


def test_a_chart_expresses_the_same_tokens_as_a_table() -> None:
    """A trend and a bar chart declare an axis format, same tokens as a cell.

    Without this slot a conversion-rate line shipped `0.0036` while the KPI
    beside it read `0.36%`. `percent` is expressible, so `number` never
    satisfies it — the same rule a KPI already had.
    """
    assert widget_format("percent", "time_trend") == "percent"
    assert widget_format("percent", "ranked_breakdown") == "percent"
    assert widget_format("ratio", "time_trend") == "number"
    assert widget_format("currency", "ranked_breakdown") == "currency"


def test_the_only_tolerated_substitution_is_the_one_the_widget_forces() -> None:
    assert format_satisfies(
        expected="ratio", actual="number", widget_type="single_number"
    )
    # ...and a KPI *does* have `percent`, so nothing else answers for it. This is
    # the whole defect: read as a pair of tokens, `ratio` accepted `number`
    # everywhere and a rate shipped as a bare fraction with nothing to say.
    assert not format_satisfies(
        expected="percent", actual="number", widget_type="single_number"
    )
    assert not format_satisfies(
        expected="currency", actual="number", widget_type="tabular"
    )
    # A pivot can say `ratio`, so `number` is a different answer, not the same
    # one in the only available words.
    assert not format_satisfies(
        expected="ratio", actual="number", widget_type="pivot_table"
    )
    assert format_satisfies(expected="percent", actual="percent", widget_type="tabular")


def test_a_whole_number_reading_of_a_number_is_the_same_reading() -> None:
    # A count declared `integer` renders `3,092`, exactly as `number` would, so
    # asking for a number and getting an integer is answered. The reverse is not:
    # `number` on a value expected to be whole would show decimals.
    assert format_satisfies(
        expected="number", actual="integer", widget_type="pivot_table"
    )
    assert not format_satisfies(
        expected="integer", actual="number", widget_type="pivot_table"
    )
    # `compact` is a visible difference — `1.1K` is not `1,092` — so it is not a
    # substitution, whatever the widget accepts.
    assert not format_satisfies(
        expected="number", actual="compact", widget_type="tabular"
    )


def test_a_kpis_declaration_is_read_from_the_spec_not_the_rendered_string() -> None:
    assert declared_measure_formats(
        {
            "widget": "single_number",
            "version": 1,
            "value": "0.33%",
            "value_key": "c2d_rate",
            "format": "percent",
        }
    ) == {"c2d_rate": "percent"}


def test_a_measure_with_no_declaration_is_absent_rather_than_assumed() -> None:
    """ "Declared nothing" and "declared the wrong thing" are different findings.

    Filling the gap with `number` is what let the review compare a brief's
    expectation against a declaration the tile never made.
    """
    assert (
        declared_measure_formats(
            {
                "widget": "single_number",
                "version": 1,
                "value": "0.0033",
                "value_key": "c2d_rate",
            }
        )
        == {}
    )
    assert (
        declared_measure_formats(
            {
                "widget": "tabular",
                "version": 1,
                "columns": [
                    {"key": "site_tag", "label": "Site", "type": "string"},
                    {"key": "clicks", "label": "Clicks", "type": "number"},
                ],
                "rows": [],
            }
        )
        == {}
    )


def test_a_table_reports_each_column_it_formats() -> None:
    assert declared_measure_formats(
        {
            "widget": "tabular@1",
            "version": 1,
            "columns": [
                {"key": "site_tag", "label": "Site", "type": "string"},
                {
                    "key": "clicks",
                    "label": "Clicks",
                    "type": "number",
                    "format": "number",
                },
                {
                    "key": "c2d_rate",
                    "label": "C2D",
                    "type": "number",
                    "format": "PERCENT",
                },
            ],
            "rows": [],
        }
    ) == {"clicks": "number", "c2d_rate": "percent"}


def test_a_chart_reports_the_axis_format_it_declared() -> None:
    assert declared_measure_formats(
        {
            "widget": "time_trend",
            "y_format": "percent",
            "series": {"name": "C2D", "value_key": "c2d_rate", "points": []},
        }
    ) == {"c2d_rate": "percent"}
    assert declared_measure_formats(
        {
            "widget": "ranked_breakdown",
            "value_key": "c2d",
            "value_format": "PERCENT",
            "items": [{"label": "WCINO", "value": 0.01}],
        }
    ) == {"c2d": "percent"}
    # The review runs over persisted pins, including ones written by older
    # versions; a spec it cannot read is not a spec that stops the review.
    assert declared_measure_formats({"widget": "time_trend", "series": {}}) == {}
    assert declared_measure_formats({"widget": "tabular", "columns": "nope"}) == {}
    assert declared_measure_formats({}) == {}
    assert declared_measure_formats(None) == {}
