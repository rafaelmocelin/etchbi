from __future__ import annotations

from typing import Any

import pytest

from backend.evaluation.proof.pairs import (
    VerdictError,
    apply_sol_check,
    apply_takeaway,
    apply_verdict,
    make_pairs,
    spike2_outcome,
    summarize,
    unblind,
)

IDS = [f"q{n:02d}" for n in range(1, 11)] + ["r01", "r02"]
NOW = "2026-10-07T10:00:00+00:00"


def _verdict(**overrides: Any) -> dict[str, Any]:
    return {"item": "q01", "verdict": "A", "reason": "Clearer chart.", **overrides}


def test_the_same_seed_gives_the_same_pairs_and_both_orders_occur() -> None:
    first = make_pairs(IDS, seed=7)
    assert first == make_pairs(IDS, seed=7)
    assert first["seed"] == 7
    assert set(first["items"]) == set(IDS)
    orders = {(pair["A"], pair["B"]) for pair in first["items"].values()}
    assert orders == {("etchbi", "sol"), ("sol", "etchbi")}


def test_a_verdict_is_recorded_per_item() -> None:
    pairs = make_pairs(IDS, seed=1)
    verdicts = apply_verdict({}, _verdict(), pairs=pairs, now=NOW)
    verdicts = apply_verdict(
        verdicts,
        _verdict(item="q02", verdict="equal", sol_visual_shows_numbers=False),
        pairs=pairs,
        now=NOW,
    )

    assert verdicts["q01"] == {
        "verdict": "A",
        "reason": "Clearer chart.",
        "sol_visual_shows_numbers": None,
        "at": NOW,
    }
    assert verdicts["q02"]["sol_visual_shows_numbers"] is False


@pytest.mark.parametrize(
    "payload",
    [
        _verdict(item="q99"),
        _verdict(verdict="C"),
        _verdict(reason="   "),
        _verdict(reason="x" * 501),
        _verdict(sol_visual_shows_numbers="yes"),
    ],
)
def test_a_bad_verdict_is_refused(payload: dict[str, Any]) -> None:
    with pytest.raises(VerdictError):
        apply_verdict({}, payload, pairs=make_pairs(IDS, seed=1), now=NOW)


def test_a_takeaway_is_recorded_for_reports_only() -> None:
    good = {"item": "r01", "seconds": 8.24, "takeaway": "Revenue rose.", "reader": "R"}
    recorded = apply_takeaway({}, good, report_ids=["r01", "r02"], now=NOW)
    assert recorded["r01"]["seconds"] == 8.2

    for bad in (
        {**good, "item": "q01"},
        {**good, "seconds": 601},
        {**good, "seconds": True},
        {**good, "takeaway": ""},
        {**good, "reader": ""},
    ):
        with pytest.raises(VerdictError):
            apply_takeaway({}, bad, report_ids=["r01", "r02"], now=NOW)


def test_verdicts_map_back_to_the_setups_in_either_order() -> None:
    assert unblind("A", {"A": "etchbi", "B": "sol"}) == "etchbi"
    assert unblind("A", {"A": "sol", "B": "etchbi"}) == "sol"
    assert unblind("B", {"A": "sol", "B": "etchbi"}) == "etchbi"
    assert unblind("equal", {"A": "sol", "B": "etchbi"}) == "equal"


def _capture(drew: int, total: int = 10) -> dict[str, Any]:
    return {
        f"q{n:02d}": {
            "etchbi": {"captured": True},
            "sol": {
                "captured": True,
                "visual_drawn": n <= drew,
                "script_errors": [],
            },
        }
        for n in range(1, total + 1)
    }


def _shows(count: int) -> dict[str, Any]:
    return {
        f"q{n:02d}": {
            "verdict": "equal",
            "reason": "r",
            "sol_visual_shows_numbers": True,
        }
        for n in range(1, count + 1)
    }


def test_spike_two_keeps_free_form_html_at_eight_of_ten() -> None:
    questions = [f"q{n:02d}" for n in range(1, 11)]
    at_rule = spike2_outcome(questions, _capture(drew=8), _shows(10))
    assert at_rule["good"] == 8
    assert at_rule["keep_free_form"] is True

    below = spike2_outcome(questions, _capture(drew=10), _shows(7))
    assert below["good"] == 7
    assert below["keep_free_form"] is False


def test_a_script_error_means_the_visual_did_not_draw() -> None:
    capture = _capture(drew=10)
    capture["q01"]["sol"]["script_errors"] = ["ReferenceError: Chart is not defined"]
    outcome = spike2_outcome(["q01"], capture, _shows(1))
    assert outcome["drew"] == 0


def test_the_summary_unblinds_tallies_and_lists_what_is_missing() -> None:
    manifest = {
        "items": [
            {"id": "q01", "kind": "question"},
            {"id": "q02", "kind": "question"},
            {"id": "r01", "kind": "report"},
        ]
    }
    pairs = {
        "seed": 3,
        "items": {
            "q01": {"A": "etchbi", "B": "sol"},
            "q02": {"A": "sol", "B": "etchbi"},
            "r01": {"A": "etchbi", "B": "sol"},
        },
    }
    verdicts = {
        "q01": {"verdict": "A", "reason": "Cleaner | simpler", "at": NOW},
        "q02": {"verdict": "A", "reason": "Has a chart", "at": NOW},
    }
    takeaways = {
        "r01": {"seconds": 9.0, "takeaway": "Aug was best", "reader": "R", "at": NOW}
    }
    capture = {
        "q01": {"etchbi": {"captured": True}, "sol": {"captured": True}},
        "q02": {"etchbi": {"captured": False, "error": "timeout"}, "sol": {}},
    }
    run = {
        "label": "baseline",
        "date": "2026-10-07",
        "model": "m",
        "harness_commit": "abc",
    }

    text = summarize(
        manifest=manifest,
        pairs=pairs,
        verdicts=verdicts,
        takeaways=takeaways,
        capture=capture,
        run=run,
    )

    assert "| q01 | EtchBI better | Cleaner \\| simpler |" in text
    assert "| q02 | Direct Sol better | Has a chart |" in text
    assert "| r01 | not reviewed | |" in text
    assert "EtchBI better 1, equal 0, direct Sol better 1" in text
    assert "**r01:** 9.0 s, R: “Aug was best”" in text
    assert "**q02**, EtchBI: timeout." in text
    assert "**r01:** not captured." in text
    assert "Harness commit:** `abc`" in text
    assert "not decided: the rule needs all 10 questions" in text


def test_the_visual_check_comes_only_after_the_verdict() -> None:
    pairs = make_pairs(IDS, seed=1)
    with pytest.raises(VerdictError):
        apply_sol_check({}, {"item": "q01", "sol_visual_shows_numbers": True})

    verdicts = apply_verdict({}, _verdict(), pairs=pairs, now=NOW)
    checked = apply_sol_check(
        verdicts, {"item": "q01", "sol_visual_shows_numbers": True}
    )
    assert checked["q01"]["sol_visual_shows_numbers"] is True
    assert checked["q01"]["verdict"] == "A"

    with pytest.raises(VerdictError):
        apply_sol_check(verdicts, {"item": "q01", "sol_visual_shows_numbers": None})


def test_spike_two_decides_only_on_all_ten_questions() -> None:
    nine = [f"q{n:02d}" for n in range(1, 10)]
    assert spike2_outcome(nine, _capture(drew=9), _shows(9))["decided"] is False
    ten = [f"q{n:02d}" for n in range(1, 11)]
    assert spike2_outcome(ten, _capture(drew=10), _shows(10))["decided"] is True
