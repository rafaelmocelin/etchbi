"""Whether a visual was drawn the way the model asked, counted not hoped (AV-4)."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from backend.widgets.from_result import widget_from_result
from backend.widgets.requested import drawn_as_requested, requested_kind


def _spec(widget: str, **extra: object) -> dict[str, Any]:
    return {"widget": widget, "version": 1, **extra}


@pytest.mark.parametrize(
    ("chart", "widget"),
    [
        ({"type": "number", "y": ["revenue"]}, "single_number"),
        ({"type": "line", "x": "day", "y": ["revenue"]}, "time_trend"),
        ({"type": "bar", "x": "region", "y": ["revenue"]}, "ranked_breakdown"),
        ({"type": "table"}, "tabular"),
    ],
)
def test_the_requested_family_is_as_requested(
    chart: dict[str, Any], widget: str
) -> None:
    assert drawn_as_requested(chart, _spec(widget)) == "as_requested"


def test_a_dropped_part_with_the_family_kept_is_still_as_requested() -> None:
    chart = {"type": "line", "x": "day", "y": ["revenue"], "compare": "prior"}
    spec = _spec("time_trend", caption="No Prior values to compare with.")

    assert drawn_as_requested(chart, spec) == "as_requested"


def test_another_family_with_a_caption_is_stated() -> None:
    chart = {"type": "line", "x": "day", "y": ["revenue"]}
    spec = _spec("tabular", caption="Day has repeated values.")

    assert drawn_as_requested(chart, spec) == "stated"


@pytest.mark.parametrize("caption", [None, "", "   "])
def test_another_family_with_no_caption_is_silent(caption: str | None) -> None:
    chart = {"type": "line", "x": "day", "y": ["revenue"]}
    spec = _spec("tabular") if caption is None else _spec("tabular", caption=caption)

    assert drawn_as_requested(chart, spec) == "silent"


@pytest.mark.parametrize("spec", [None, {}, {"widget": ""}])
def test_no_spec_for_a_request_is_silent(spec: dict[str, Any] | None) -> None:
    assert drawn_as_requested({"type": "bar", "y": ["revenue"]}, spec) == "silent"


@pytest.mark.parametrize(
    "chart",
    [
        None,
        "line",
        {},
        {"type": "pie", "y": ["revenue"]},
        {"type": 7},
        {"type": ["line"]},
        {"type": "line"},
        {"type": "bar", "y": 7},
    ],
)
def test_a_chart_that_is_not_a_usable_request_is_no_request(chart: object) -> None:
    assert requested_kind(chart) is None
    assert drawn_as_requested(chart, _spec("tabular")) == "no_request"


def test_a_table_request_needs_no_columns() -> None:
    assert requested_kind({"type": "table"}) == "table"


def test_a_versioned_widget_name_still_counts_as_its_family() -> None:
    chart = {"type": "bar", "x": "region", "y": ["revenue"]}

    assert drawn_as_requested(chart, _spec("ranked_breakdown@1")) == "as_requested"


def test_the_builders_output_is_never_silent_for_a_request() -> None:
    # The promise the count measures: whatever the builder does with a request,
    # the result is the requested chart or says why it is not.
    rows = [
        {"day": date(2026, 3, 1), "revenue": 5, "prior": None},
        {"day": date(2026, 3, 1), "revenue": 7, "prior": None},
    ]
    charts: list[dict[str, Any]] = [
        {"type": "line", "x": "day", "y": ["revenue"], "compare": "prior"},
        {"type": "line", "x": "day", "y": ["missing"]},
        {"type": "number", "y": ["revenue"]},
        {"type": "bar", "x": "day", "y": ["revenue"], "compare": "prior"},
        {"type": "table"},
    ]

    for chart in charts:
        spec = widget_from_result(rows, chart, None)
        assert drawn_as_requested(chart, spec) != "silent", chart


def test_a_bar_naming_only_a_detail_column_is_a_usable_request() -> None:
    assert requested_kind({"type": "bar", "detail": "change"}) == "bar"
