"""AV-2: prose figures match a result by magnitude, in the units prose uses.

The answer text may cite any query of the turn. A figure that fell is written
unsigned ("fell 10.6%"), a negative amount keeps its minus before the currency
symbol ("-$35,108.00"), and a point change says "pts". Every one of those is in
a result; a figure no result value reaches still fails.
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.evaluation.arms.checks import (
    _check_prose_numbers_in_result,
    extract_prose_numbers,
    score_case,
)
from backend.evaluation.arms.schema import (
    ArmObservation,
    ArmScenario,
    ExecutedResult,
)

DATASET = {
    "workspace_id": "11111111-1111-1111-1111-111111111111",
    "dataset_id": "56877037-634a-41f8-b54c-1c2f3211cf11",
    "connection_id": "ce218cda-d054-4d2b-b8bb-961760949cd7",
}
ANSWER_SQL = "SELECT date, SUM(signups) AS signups FROM t GROUP BY date"
SUPPORT_SQL = "WITH p AS (SELECT 1) SELECT click_change, ftd_change FROM p"


def _result(sql: str, rows: list[dict[str, Any]]) -> ExecutedResult:
    return ExecutedResult(sql=sql, rows=rows, row_count=len(rows))


# Stored the way the chat turn keeps them: numerics as strings.
CLICKS = _result(
    SUPPORT_SQL,
    [
        {
            "click_change": "-0.10645630696178295167",
            "ftd_change": "0.24000583600817041144",
        }
    ],
)
DELTAS = _result(
    "SELECT rs_delta, cpa_delta FROM w",
    [{"rs_delta": "-36835.25", "cpa_delta": "-35108.00"}],
)
SHARES = _result(
    "SELECT squad, ftd_share_change FROM s",
    [
        {"squad": "North Hub", "ftd_share_change": "-0.01598962551525569547"},
        {"squad": "South Hub", "ftd_share_change": "0.01799999999999999999"},
    ],
)


def grounded(answer: str, *results: ExecutedResult) -> tuple[bool, list[str]]:
    return _check_prose_numbers_in_result(answer, list(results))


def test_a_minus_before_the_currency_symbol_is_the_figures_sign() -> None:
    numbers = dict(
        (raw, value)
        for value, raw in extract_prose_numbers(
            "CPA changed by -$35,108.00 (-$35.1K), revenue by +$12.50 and $7.00."
        )
    )
    assert numbers["-$35,108.00"] == -35108.0
    assert numbers["-$35.1K"] == -35100.0
    assert numbers["+$12.50"] == 12.5
    assert numbers["$7.00"] == 7.0


def test_a_hyphenated_range_is_not_a_negative_figure() -> None:
    values = [v for v, _ in extract_prose_numbers("Weeks 3-9 and $5-$9 held up.")]
    assert all(v >= 0 for v in values)


def test_pts_is_a_point_unit() -> None:
    numbers = extract_prose_numbers("North Hub's FTD share fell -1.6 pts, up +0.8 pt.")
    assert [raw for _, raw in numbers] == ["-1.6 pts", "+0.8 pt"]


@pytest.mark.parametrize(
    "unit",
    [
        " percentage point",
        " percentage points",
        " percentage-point",
        "-percentage-point",
        " Percentage Points",
        " pp",
        "pp",
        " PTS",
        " points",
    ],
)
def test_point_units_use_the_same_fraction_and_authored_precision(unit: str) -> None:
    source = _result("SELECT change FROM fixture", [{"change": "-0.01231"}])
    assert extract_prose_numbers(f"A 1.23{unit} decrease.") == [(1.23, f"1.23{unit}")]
    assert grounded(f"A 1.23{unit} decrease.", source)[0]
    assert grounded(f"The change was -1.2{unit}.", source)[0]
    assert not grounded(f"The change was 1.24{unit}.", source)[0]
    assert not grounded(f"The change was 0.01231{unit}.", source)[0]


def test_spelled_out_points_do_not_change_neighboring_counts_or_plain_values() -> None:
    prose = "A gain of 2 percentage points on 300 signups. The ratio is 0.02."
    assert extract_prose_numbers(prose) == [
        (2, "2 percentage points"),
        (300, "300"),
        (0.02, "0.02"),
    ]
    assert extract_prose_numbers("A 1.2 percentage increase.") == [(1.2, "1.2")]


def test_a_decline_written_unsigned_is_grounded_by_its_negative_cell() -> None:
    ok, _ = grounded("Clicks fell 10.6% versus July.", CLICKS)
    assert ok
    ok, _ = grounded("Clicks changed by -10.6% versus July.", CLICKS)
    assert ok


def test_a_percent_no_result_holds_still_fails() -> None:
    ok, evidence = grounded("Clicks fell 12.3% versus July.", CLICKS)
    assert not ok
    assert "12.3%" in evidence[0]
    # The right figure at the wrong precision is no match either.
    ok, _ = grounded("Clicks fell 10.9% versus July.", CLICKS)
    assert not ok


def test_a_negative_amount_is_grounded_signed_or_unsigned() -> None:
    answer = "CPA changed by -$35,108.00 (-$35.1K) and revenue share by -$36,835.25."
    assert grounded(answer, DELTAS)[0]
    assert grounded("CPA fell $35,108.00.", DELTAS)[0]


def test_an_amount_of_the_wrong_magnitude_still_fails() -> None:
    ok, evidence = grounded("Revenue share fell -$36,000.00.", DELTAS)
    assert not ok
    assert "36,000.00" in evidence[0]
    ok, _ = grounded("CPA fell $35,109.00.", DELTAS)
    assert not ok


def test_a_point_change_in_pts_is_grounded_by_a_share_change() -> None:
    assert grounded("North Hub's FTD share fell -1.6 pts.", SHARES)[0]
    assert grounded("South Hub's FTD share rose +1.8 pts.", SHARES)[0]
    ok, _ = grounded("North Hub's FTD share fell -1.7 pts.", SHARES)
    assert not ok


def test_a_point_difference_of_two_shares_of_a_result_is_grounded() -> None:
    shares = _result(
        "SELECT august_share, july_share FROM s",
        [
            {
                "august_share": "0.46099541122484998235",
                "july_share": "0.45302013422818791946",
            }
        ],
    )
    assert grounded("That was +0.8 pts above July's 45.3%.", shares)[0]
    ok, _ = grounded("That was +1.4 pts above July's 45.3%.", shares)
    assert not ok


def test_pts_is_not_a_license_for_a_count() -> None:
    """A point claim is read as percent: 1,600 is no -0.016 even in points."""
    ok, _ = grounded("The share fell by 1600 pts.", SHARES)
    assert not ok


def test_the_score_reads_a_supporting_query_of_the_turn() -> None:
    """End to end: the answer query holds the days, a supporting query the click
    change the prose cites."""
    case = ArmScenario.model_validate(
        {
            "scenario_id": "t",
            "version": "v1",
            "title": "t",
            "kind": "question",
            "prompt": "q",
            "dataset": DATASET,
            "checklist": [{"type": "prose_numbers_in_result"}],
        }
    )
    answer_rows = [{"date": "2026-08-01", "signups": "398"}]
    designated = [_result(ANSWER_SQL, answer_rows)]

    def score(text: str) -> bool | None:
        observation = ArmObservation(
            arm="etchbi",
            scenario_id="t",
            rep=1,
            completed=True,
            answer_text=text,
            designated_sql=[ANSWER_SQL],
            explored_results=[_result(ANSWER_SQL, answer_rows), CLICKS],
        )
        return score_case(case, observation, designated).items[0].passed

    assert score("August had 398 signups on day one; clicks fell 10.6% versus July.")
    assert not score("August had 398 signups on day one; clicks fell 12.3%.")
