from __future__ import annotations

from pathlib import Path

from backend.evaluation.arms.checks import score_case
from backend.evaluation.arms.references import load_scenarios_from_dir
from backend.evaluation.arms.schema import ArmObservation, ExecutedResult

SCENARIOS_DIR = Path(__file__).resolve().parents[1] / "scenarios" / "daily_kpis"


def test_empty_answer_fails_prose_numbers_in_result() -> None:
    scenarios, _ = load_scenarios_from_dir(SCENARIOS_DIR)
    scenario = next(s for s in scenarios if s.scenario_id == "s2d-by-squad-aug")

    # Rep 1 from MF-5-1b live run had full prose and passes
    obs_rep1 = ArmObservation(
        arm="etchbi",
        scenario_id="s2d-by-squad-aug",
        rep=1,
        completed=True,
        answer_text=(
            "Core Growth leads with an S2D of **69.2%** "
            "(2,113 FTDs from 3,053 signups), edging out South Hub at 68.0% "
            "and New Markets at 67.0%. North Hub trails at 64.7%, but it is "
            "also the highest-volume squad with 4,989 signups — nearly half of "
            "all August signups — so its lower rate still produced the most "
            "FTDs overall (3,227).\n\n"
            "The spread across the four squads is narrow: just 4.5 percentage "
            "points separate the best from the worst, so no squad is a clear "
            "outlier. Note that August 2026 has 31 days but the data covers "
            "through September 4; August is fully complete here.\n\n"
            "> Rates are total-over-total (SUM FTDs ÷ SUM signups), not averages "
            "of daily rates, and manual rows are excluded."
        ),
        designated_sql=[
            "SELECT squad,\n       SUM(signups) AS signups,\n       SUM(ftd) AS ftds,\n"
            "       SUM(ftd)::numeric / NULLIF(SUM(signups), 0) AS s2d\n"
            'FROM "public"."gold.daily_kpis"\nWHERE date >= \'2026-08-01\'::date\n'
            "  AND date <= '2026-08-31'::date\n  AND is_manual = false\n"
            "GROUP BY squad\nORDER BY s2d DESC"
        ],
    )
    results_rep1 = [
        ExecutedResult(
            sql=obs_rep1.designated_sql[0],
            rows=[
                {
                    "squad": "Core Growth",
                    "signups": 3053,
                    "ftds": 2113,
                    "s2d": 0.69210612512283,
                },
                {
                    "squad": "South Hub",
                    "signups": 2546,
                    "ftds": 1732,
                    "s2d": 0.6802827965435978,
                },
                {
                    "squad": "New Markets",
                    "signups": 2129,
                    "ftds": 1427,
                    "s2d": 0.6702677313292625,
                },
                {
                    "squad": "North Hub",
                    "signups": 4989,
                    "ftds": 3227,
                    "s2d": 0.6468230106233714,
                },
            ],
            row_count=4,
        )
    ]
    score_rep1 = score_case(scenario, obs_rep1, results_rep1)
    # The window check needs a recorded windowed re-run; it is tested on its own.
    assert all(
        item.passed for item in score_rep1.items if item.type != "views_within_period"
    )
    prose_check_rep1 = next(
        item for item in score_rep1.items if item.type == "prose_numbers_in_result"
    )
    assert prose_check_rep1.passed

    # Rep 2 from MF-5-1b live run had empty answer_text and must fail
    obs_rep2 = ArmObservation(
        arm="etchbi",
        scenario_id="s2d-by-squad-aug",
        rep=2,
        completed=True,
        answer_text="",
        designated_sql=[
            "SELECT squad,\n       SUM(signups) AS signups,\n       SUM(ftd) AS ftd,\n"
            "       SUM(ftd)::numeric / NULLIF(SUM(signups), 0) AS s2d\n"
            'FROM "public"."gold.daily_kpis"\nWHERE date >= DATE \'2026-08-01\' '
            "AND date <= DATE '2026-08-31'\n  AND is_manual = false\n"
            "GROUP BY squad\nORDER BY s2d DESC"
        ],
    )
    results_rep2 = [
        ExecutedResult(
            sql=obs_rep2.designated_sql[0],
            rows=[
                {
                    "squad": "Core Growth",
                    "signups": 3053,
                    "ftd": 2113,
                    "s2d": 0.69210612512283,
                },
                {
                    "squad": "South Hub",
                    "signups": 2546,
                    "ftd": 1732,
                    "s2d": 0.6802827965435978,
                },
                {
                    "squad": "New Markets",
                    "signups": 2129,
                    "ftd": 1427,
                    "s2d": 0.6702677313292625,
                },
                {
                    "squad": "North Hub",
                    "signups": 4989,
                    "ftd": 3227,
                    "s2d": 0.6468230106233714,
                },
            ],
            row_count=4,
        )
    ]
    score_rep2 = score_case(scenario, obs_rep2, results_rep2)
    prose_check_rep2 = next(
        item for item in score_rep2.items if item.type == "prose_numbers_in_result"
    )
    assert not prose_check_rep2.passed
    assert (
        "empty answer: the response carried no answer text" in prose_check_rep2.evidence
    )
