from __future__ import annotations

import json
from pathlib import Path
from typing import TypedDict, cast

import pytest

from backend.shared.errors import WidgetSpecError
from backend.widgets.registry import WidgetRegistry
from backend.widgets.specs import (
    PivotTableWidgetSpec,
    ProseWidgetSpec,
    RankedBreakdownWidgetSpec,
    SectionHeadingWidgetSpec,
    SingleNumberWidgetSpec,
    TabularWidgetSpec,
    TimeTrendWidgetSpec,
)


class WidgetFixture(TypedDict):
    widget: str
    name: str
    spec: object


class WidgetFixtures(TypedDict):
    valid: list[WidgetFixture]
    invalid: list[WidgetFixture]


FIXTURES_PATH = Path(__file__).resolve().parents[3] / "shared" / "widget-fixtures.json"
FIXTURES = cast(WidgetFixtures, json.loads(FIXTURES_PATH.read_text()))
EXPECTED_SPEC_TYPES = {
    "prose": ProseWidgetSpec,
    "single_number": SingleNumberWidgetSpec,
    "time_trend": TimeTrendWidgetSpec,
    "ranked_breakdown": RankedBreakdownWidgetSpec,
    "tabular": TabularWidgetSpec,
    "pivot_table": PivotTableWidgetSpec,
    "section_heading": SectionHeadingWidgetSpec,
}


@pytest.mark.parametrize(
    "fixture",
    FIXTURES["valid"],
    ids=[fixture["name"] for fixture in FIXTURES["valid"]],
)
def test_parses_valid_specs_from_shared_fixtures(fixture: WidgetFixture) -> None:
    registry = WidgetRegistry()

    parsed_spec = registry.parse(fixture["spec"])

    assert isinstance(parsed_spec, EXPECTED_SPEC_TYPES[fixture["widget"]])
    assert parsed_spec.model_dump(exclude_unset=True) == fixture["spec"]


@pytest.mark.parametrize(
    "fixture",
    FIXTURES["invalid"],
    ids=[fixture["name"] for fixture in FIXTURES["invalid"]],
)
def test_rejects_invalid_specs_from_shared_fixtures(fixture: WidgetFixture) -> None:
    registry = WidgetRegistry()

    with pytest.raises(WidgetSpecError):
        registry.parse(fixture["spec"])


@pytest.mark.parametrize(
    ("widget", "expected_type", "expected_compatible"),
    (
        ("prose", ProseWidgetSpec, []),
        ("single_number", SingleNumberWidgetSpec, []),
        ("time_trend", TimeTrendWidgetSpec, [("tabular", 1)]),
        ("ranked_breakdown", RankedBreakdownWidgetSpec, [("tabular", 1)]),
        (
            "tabular",
            TabularWidgetSpec,
            [("ranked_breakdown", 1), ("time_trend", 1), ("pivot_table", 1)],
        ),
        ("pivot_table", PivotTableWidgetSpec, [("tabular", 1)]),
    ),
)
def test_lookup_and_compatibility_for_supported_v1_specs(
    widget: str,
    expected_type: type[ProseWidgetSpec],
    expected_compatible: list[tuple[str, int]],
) -> None:
    registry = WidgetRegistry()

    assert registry.lookup(widget, 1) is expected_type
    assert registry.compatible_specs(widget, 1) == expected_compatible
