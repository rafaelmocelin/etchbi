from __future__ import annotations

from pathlib import Path

from backend.evaluation.arms.references import load_scenarios_from_dir

PROOF_DIR = Path(__file__).resolve().parents[1] / "scenarios" / "proof_visuals"

PROOF_IDS = {
    "q01-revenue-august",
    "q02-revenue-june",
    "q03-daily-revenue-summer",
    "q04-weekly-signups-aug-vs-jul",
    "q05-operators-ftd-growth",
    "q06-top-sites-august",
    "q07-conversion-by-squad",
    "q08-signup-sources-no-comparison",
    "q09-why-north-hub-lower",
    "q10-september-so-far",
    "r01-performance",
    "r02-manager-august",
}


def test_the_proof_set_is_the_twelve_items_of_the_proof_doc() -> None:
    scenarios, _paths = load_scenarios_from_dir(PROOF_DIR)
    assert {scenario.scenario_id for scenario in scenarios} == PROOF_IDS


def test_every_proof_item_is_judged_by_a_person_not_a_checklist() -> None:
    scenarios, _paths = load_scenarios_from_dir(PROOF_DIR)
    for scenario in scenarios:
        assert scenario.human_scored, scenario.scenario_id
        assert scenario.checklist == [], scenario.scenario_id
        assert scenario.notes.startswith("What a great"), scenario.scenario_id


def test_the_follow_up_and_the_period_switch_are_multi_turn() -> None:
    scenarios, _paths = load_scenarios_from_dir(PROOF_DIR)
    by_id = {scenario.scenario_id: scenario for scenario in scenarios}

    why = by_id["q09-why-north-hub-lower"]
    assert why.all_turns == [
        by_id["q07-conversion-by-squad"].final_prompt,
        "Why is North Hub's conversion lower than the other squads'?",
    ]

    manager = by_id["r02-manager-august"]
    assert manager.kinds_by_turn == ["report", "report"]
    assert manager.final_prompt == "Show it for July instead."


def test_both_reports_carry_their_period() -> None:
    scenarios, _paths = load_scenarios_from_dir(PROOF_DIR)
    reports = [scenario for scenario in scenarios if scenario.kind == "report"]
    assert {scenario.scenario_id for scenario in reports} == {
        "r01-performance",
        "r02-manager-august",
    }
    for scenario in reports:
        assert scenario.period is not None, scenario.scenario_id


def test_the_explicit_no_comparison_requests_are_kept_verbatim() -> None:
    scenarios, _paths = load_scenarios_from_dir(PROOF_DIR)
    by_id = {scenario.scenario_id: scenario for scenario in scenarios}
    sources = by_id["q08-signup-sources-no-comparison"]
    assert "No comparison needed." in sources.final_prompt
    assert "No comparison or extra controls." in by_id["r01-performance"].final_prompt
