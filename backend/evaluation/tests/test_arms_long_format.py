"""Long-format report results (one row per squad per month) score as the same values.

Regression for MF-5.1c control run `report-aug-vs-jul-comparison` rep 2: the S2D
view returned squad x month rows. Pairing read the first row per squad (July),
so a correct view failed `result_matches_reference`.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from backend.evaluation.arms.checks import score_case
from backend.evaluation.arms.matching import match_result
from backend.evaluation.arms.references import load_scenarios_from_dir
from backend.evaluation.arms.schema import (
    AcceptedReference,
    ArmObservation,
    ExecutedResult,
)

FIXTURE = Path(__file__).parent / "fixtures/long_format_report_rep2.json"
SCENARIOS = Path(__file__).parents[1] / "scenarios/daily_kpis"


def load_record() -> dict[str, Any]:
    return json.loads(FIXTURE.read_text())


def scenario() -> Any:
    scenarios, _ = load_scenarios_from_dir(SCENARIOS)
    return next(s for s in scenarios if s.scenario_id == "report-aug-vs-jul-comparison")


def score(record: dict[str, Any]) -> Any:
    observation = ArmObservation.model_validate(record["observation"])
    executed = [ExecutedResult.model_validate(r) for r in record["executed_results"]]
    return score_case(scenario(), observation, executed)


def test_fixture_is_the_long_format_view() -> None:
    record = load_record()
    long_rows = record["executed_results"][1]["rows"]
    assert {"squad", "month", "s2d_pct"} <= set(long_rows[0])
    assert len(long_rows) == 8  # four squads x two months
    assert record["stored_score"]["items"][1]["passed"] is False


def test_long_format_report_now_passes() -> None:
    result = score(load_record())
    item = next(i for i in result.items if i.type == "result_matches_reference")
    assert item.passed is True, item.evidence
    assert result.numeric_correct is True


def test_long_format_s2d_matches_the_wide_reference_directly() -> None:
    record = load_record()
    rows = record["executed_results"][1]["rows"]
    view = next(v for v in scenario().views if v.view_id == "s2d_by_squad_aug")
    outcomes = [match_result(rows, ref) for ref in view.accepted_references]
    assert outcomes[0].passed, outcomes[0].evidence
    assert "long format" in outcomes[0].evidence[0]
    assert "month='2026-08'" in outcomes[0].evidence[0]


@pytest.mark.parametrize(
    "squad, bad_value",
    [("North Hub", 60.0), ("Core Growth", 70.9), ("South Hub", 0.5)],
)
def test_wrong_august_value_in_long_format_still_fails(
    squad: str, bad_value: float
) -> None:
    record = copy.deepcopy(load_record())
    for row in record["executed_results"][1]["rows"]:
        if row["squad"] == squad and row["month"] == "Aug 2026":
            row["s2d_pct"] = bad_value
    result = score(record)
    item = next(i for i in result.items if i.type == "result_matches_reference")
    assert item.passed is False
    assert result.numeric_correct is False


def test_wrong_period_values_only_are_still_rejected() -> None:
    """Values that belong to July do not satisfy an August reference."""
    record = copy.deepcopy(load_record())
    for row in record["executed_results"][1]["rows"]:
        if row["month"] == "Aug 2026":
            row["s2d_pct"] = 50.0
    assert not next(
        i for i in score(record).items if i.type == "result_matches_reference"
    ).passed


def test_missing_squad_in_long_format_fails() -> None:
    record = copy.deepcopy(load_record())
    record["executed_results"][1]["rows"] = [
        r for r in record["executed_results"][1]["rows"] if r["squad"] != "North Hub"
    ]
    assert not next(
        i for i in score(record).items if i.type == "result_matches_reference"
    ).passed


REFERENCE = AcceptedReference(
    label="rates",
    reference_sql="sql",
    key_column="squad",
    value_columns=["s2d"],
    ratio_columns=["s2d"],
    exact_keys=True,
    rows=[{"squad": "A", "s2d": 0.5}, {"squad": "B", "s2d": 0.6}],
)


def long_rows(aug_a: float = 50.0, aug_b: float = 60.0) -> list[dict[str, Any]]:
    return [
        {"squad": "A", "period": "2026-07", "s2d": 40.0},
        {"squad": "A", "period": "2026-08", "s2d": aug_a},
        {"squad": "B", "period": "2026-07", "s2d": 41.0},
        {"squad": "B", "period": "2026-08", "s2d": aug_b},
    ]


def test_long_format_with_any_period_column_name() -> None:
    assert match_result(long_rows(), REFERENCE).passed
    assert not match_result(long_rows(aug_a=51.0), REFERENCE).passed


def test_long_format_period_order_does_not_matter() -> None:
    rows = list(reversed(long_rows()))
    assert match_result(rows, REFERENCE).passed


def test_long_format_still_enforces_exact_keys() -> None:
    rows = [*long_rows(), {"squad": "C", "period": "2026-08", "s2d": 70.0}]
    outcome = match_result(rows, REFERENCE)
    assert not outcome.passed


def test_midnight_timestamp_key_equals_the_bare_date() -> None:
    ref = AcceptedReference(
        label="weeks",
        reference_sql="sql",
        key_column="week_start",
        value_columns=["n"],
        rows=[
            {"week_start": "2026-08-03", "n": 1},
            {"week_start": "2026-08-10", "n": 2},
        ],
    )
    rows = [
        {"week_start": "2026-08-03T00:00:00", "n": 1},
        {"week_start": "2026-08-10T00:00:00", "n": 2},
    ]
    assert match_result(rows, ref).passed
