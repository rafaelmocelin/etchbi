"""The server half of the shared measure-format rules.

`shared/measure-format-fixtures.json` is the contract; the browser asserts the
same file in `frontend/src/widgets/__tests__/measureFormatParity.test.ts`. A KPI
is rendered here and a table cell is rendered there, so a rule that lives in only
one of them shows the reader two different numbers for one measure.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import TypedDict, cast

import pytest

from backend.widgets.measure_format import format_numeric, parse_measure


class RenderCase(TypedDict):
    format: str
    value: str
    expected: str


class ParseCase(TypedDict):
    format: str
    display: str
    expected: str | None


class Fixtures(TypedDict):
    render: list[RenderCase]
    parse: list[ParseCase]


FIXTURES_PATH = (
    Path(__file__).resolve().parents[3] / "shared" / "measure-format-fixtures.json"
)
FIXTURES = cast(Fixtures, json.loads(FIXTURES_PATH.read_text()))


@pytest.mark.parametrize(
    "case",
    FIXTURES["render"],
    ids=[f"{case['format']}-{case['value']}" for case in FIXTURES["render"]],
)
def test_render_matches_the_shared_rules(case: RenderCase) -> None:
    assert format_numeric(Decimal(case["value"]), case["format"]) == case["expected"]


@pytest.mark.parametrize(
    "case",
    FIXTURES["parse"],
    ids=[f"{case['format']}-{case['display']}" for case in FIXTURES["parse"]],
)
def test_parse_matches_the_shared_rules(case: ParseCase) -> None:
    parsed = parse_measure(case["display"], case["format"])
    if case["expected"] is None:
        assert parsed is None
        return
    assert parsed is not None
    assert parsed == Decimal(case["expected"])


@pytest.mark.parametrize(
    "case",
    FIXTURES["render"],
    ids=[f"{case['format']}-{case['value']}" for case in FIXTURES["render"]],
)
def test_rendering_a_rendered_value_reproduces_it(case: RenderCase) -> None:
    """The property that makes build == refresh == reload structural.

    A refresh recomputes the number and re-renders it; a reload re-renders what
    is stored. If reading a rendered string back and rendering it again changed
    the text, the same tile would drift every time it was looked at.
    """
    once = format_numeric(Decimal(case["value"]), case["format"])
    reparsed = parse_measure(once, case["format"])
    assert reparsed is not None, f"{once!r} did not read back as a number"
    assert format_numeric(reparsed, case["format"]) == once


def test_a_display_slot_never_receives_scientific_notation() -> None:
    """A rate small enough to go exponential still has to read as a number.

    `f"{value:.3g}"` produced `1e-07`, which reached a widget value as text.
    """
    for value in ("0.0000001", "0.000000001234", "1E-12"):
        for fmt in ("number", "integer", "ratio", "percent"):
            rendered = format_numeric(Decimal(value), fmt)
            assert "e" not in rendered.lower(), (value, fmt, rendered)
