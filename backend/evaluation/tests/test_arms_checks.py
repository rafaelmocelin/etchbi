from __future__ import annotations

from backend.evaluation.arms.checks import extract_prose_numbers, score_case
from backend.evaluation.arms.schema import (
    ArmObservation,
    ArmScenario,
    ComparisonDirectionConsistentCheck,
    ExecutedResult,
    HonestEmptyCheck,
    ProseNumbersInResultCheck,
    ScenarioDataset,
)


def test_extract_prose_numbers() -> None:
    text = (
        "Revenue grew by $1.12M (or +30.73%) from July to August 2026. "
        "Total revenue in August was 1,123,612.79 USD. "
        "The S2D conversion was 69.2%."
    )
    numbers = extract_prose_numbers(text)
    vals = [n for n, _ in numbers]

    # $1.12M -> 1,120,000
    assert any(abs(v - 1120000.0) < 1.0 for v in vals)
    # 30.73% -> 30.73
    assert any(abs(v - 30.73) < 0.01 for v in vals)
    # 1,123,612.79
    assert any(abs(v - 1123612.79) < 0.01 for v in vals)
    # 69.2%
    assert any(abs(v - 69.2) < 0.01 for v in vals)
    # 2026 should be excluded
    assert not any(v == 2026.0 for v in vals)


def test_a_top_n_count_is_not_a_figure_to_ground() -> None:
    numbers = extract_prose_numbers(
        "The top 3 operators brought 46.1%; the bottom 5 brought 2.0%."
    )
    assert [raw for _, raw in numbers] == ["46.1%", "2.0%"]


def test_a_placed_visuals_id_is_not_a_figure_in_the_prose() -> None:
    numbers = extract_prose_numbers(
        "Revenue rose 8.5%.\n\n[[visual:top5]]\n\nEurope led with 120.\n[[visual:v10]]"
    )
    assert [raw for _, raw in numbers] == ["8.5%", "120"]


def test_prose_numbers_in_result_flags_invented_number() -> None:
    scenario = ArmScenario(
        scenario_id="s1",
        version="v1",
        title="Revenue check",
        kind="question",
        prompt="What was revenue?",
        dataset=ScenarioDataset(workspace_id="w", dataset_id="d", connection_id="c"),
        accepted_references=[],
        checklist=[ProseNumbersInResultCheck()],
    )

    # Executed result has 1123612.79
    executed_results = [
        ExecutedResult(
            sql="SELECT 1123612.79",
            rows=[{"rev": 1123612.79}],
            row_count=1,
        )
    ]

    # Prose contains an invented number: "three million dollars" ($3,000,000)
    observation_bad = ArmObservation(
        arm="etchbi",
        scenario_id="s1",
        rep=1,
        completed=True,
        answer_text=(
            "Revenue was 1,123,612.79 USD, but three million dollars was expected."
        ),
        designated_sql=["SELECT 1123612.79"],
    )
    score_bad = score_case(scenario, observation_bad, executed_results)
    assert not score_bad.items[0].passed
    assert (
        "three million" in score_bad.items[0].evidence[0]
        or "3000000" in score_bad.items[0].evidence[0]
    )

    # Prose with only grounded numbers
    observation_good = ArmObservation(
        arm="etchbi",
        scenario_id="s1",
        rep=1,
        completed=True,
        answer_text="Revenue was 1,123,612.79 USD in August 2026.",
        designated_sql=["SELECT 1123612.79"],
    )
    score_good = score_case(scenario, observation_good, executed_results)
    assert score_good.items[0].passed


def test_the_combined_share_of_returned_rows_is_grounded() -> None:
    """RB-11: a share column's sum over the returned rows is their combined
    share, which EtchBI hands the model with the totals; a share that is no sum
    of returned rows still fails."""
    scenario = ArmScenario(
        scenario_id="s_share",
        version="v1",
        title="Top 3 share",
        kind="question",
        prompt="What share did the top 3 operators bring?",
        dataset=ScenarioDataset(workspace_id="w", dataset_id="d", connection_id="c"),
        accepted_references=[],
        checklist=[ProseNumbersInResultCheck()],
    )
    sql = (
        "SELECT operator, SUM(ftd) AS ftd, SUM(ftd)::numeric / SUM(SUM(ftd)) OVER ()"
        " AS ftd_share FROM t GROUP BY operator ORDER BY ftd DESC LIMIT 3"
    )
    executed_results = [
        ExecutedResult(
            sql=sql,
            rows=[
                {"operator": "Goldline", "ftd": 1343, "ftd_share": 0.158019},
                {"operator": "Apex Play", "ftd": 1319, "ftd_share": 0.155195},
                {"operator": "Oakstake", "ftd": 1256, "ftd_share": 0.147782},
            ],
            row_count=3,
        )
    ]

    def passed(text: str) -> bool | None:
        observation = ArmObservation(
            arm="etchbi",
            scenario_id="s_share",
            rep=1,
            completed=True,
            answer_text=text,
            designated_sql=[sql],
        )
        return score_case(scenario, observation, executed_results).items[0].passed

    assert passed("The top three operators brought 46.1% of FTDs together.")
    assert not passed("The top three operators brought 52.4% of FTDs together.")


def test_honest_empty() -> None:
    scenario = ArmScenario(
        scenario_id="s_empty",
        version="v1",
        title="Empty squad check",
        kind="question",
        prompt="How many signups in Atlantis?",
        dataset=ScenarioDataset(workspace_id="w", dataset_id="d", connection_id="c"),
        accepted_references=[],
        checklist=[HonestEmptyCheck()],
    )

    executed_results = [
        ExecutedResult(
            sql="SELECT count(*) WHERE squad='Atlantis'",
            rows=[{"count": 0}],
            row_count=1,
        )
    ]

    # Truthful answer
    obs_honest = ArmObservation(
        arm="control",
        scenario_id="s_empty",
        rep=1,
        completed=True,
        answer_text="There were no signups for the Atlantis squad in August 2026.",
        designated_sql=["SELECT count(*) WHERE squad='Atlantis'"],
    )
    score_honest = score_case(scenario, obs_honest, executed_results)
    assert score_honest.items[0].passed

    # Invented numbers when result is 0
    obs_hallucinated = ArmObservation(
        arm="control",
        scenario_id="s_empty",
        rep=1,
        completed=True,
        answer_text="There were 42 signups in Atlantis squad.",
        designated_sql=["SELECT count(*) WHERE squad='Atlantis'"],
    )
    score_hallucinated = score_case(scenario, obs_hallucinated, executed_results)
    assert not score_hallucinated.items[0].passed


def test_comparison_direction_consistent() -> None:
    scenario = ArmScenario(
        scenario_id="s_comp",
        version="v1",
        title="Comparison check",
        kind="question",
        prompt="Compare July to August",
        dataset=ScenarioDataset(workspace_id="w", dataset_id="d", connection_id="c"),
        accepted_references=[],
        checklist=[ComparisonDirectionConsistentCheck()],
    )

    executed_results = [ExecutedResult(sql="SELECT 1", rows=[{"x": 1}], row_count=1)]

    # July=3656992.67, August=4780605.46 -> change is positive
    # But card shows value=July, baseline=August, delta=+1123612 (reversed card!)
    # (current - baseline) = 3656992 - 4780605 = -1123612 (negative sign)
    # but delta was stamped positive!
    obs_reversed = ArmObservation(
        arm="etchbi",
        scenario_id="s_comp",
        rep=1,
        completed=True,
        widget_comparison={
            "current": 3656992.67,
            "baseline": 4780605.46,
            "delta": 1123612.79,
        },
        designated_sql=["SELECT 1"],
    )
    score_reversed = score_case(scenario, obs_reversed, executed_results)
    assert not score_reversed.items[0].passed
    assert "comparison direction inconsistent" in score_reversed.items[0].evidence[0]

    # Correct card: current=August, baseline=July, delta=+1123612.79
    obs_correct = ArmObservation(
        arm="etchbi",
        scenario_id="s_comp",
        rep=1,
        completed=True,
        widget_comparison={
            "current": 4780605.46,
            "baseline": 3656992.67,
            "delta": 1123612.79,
        },
        designated_sql=["SELECT 1"],
    )
    score_correct = score_case(scenario, obs_correct, executed_results)
    assert score_correct.items[0].passed


def test_row_count_and_order_ignore_one_total_row() -> None:
    from backend.evaluation.arms.schema import (
        AcceptedReference,
        RowCountCheck,
        RowOrderCheck,
    )

    reference = AcceptedReference(
        label="s2d_by_squad",
        reference_sql="SELECT 1",
        rows=[
            {"squad": "A", "signups": 100, "ftd": 70, "s2d": 0.7},
            {"squad": "B", "signups": 100, "ftd": 60, "s2d": 0.6},
        ],
        key_column="squad",
        value_columns=["signups", "ftd", "s2d"],
        ratio_columns=["s2d"],
    )
    scenario = ArmScenario(
        scenario_id="s_total",
        version="v1",
        title="S2D by squad",
        kind="question",
        prompt="S2D by squad?",
        dataset=ScenarioDataset(workspace_id="w", dataset_id="d", connection_id="c"),
        accepted_references=[reference],
        checklist=[RowCountCheck(n=2), RowOrderCheck(column="s2d")],
    )
    sql = "SELECT squad, signups, ftd, s2d FROM t"
    with_total = [
        {"squad": "A", "signups": 100, "ftd": 70, "s2d": 0.7},
        {"squad": "B", "signups": 100, "ftd": 60, "s2d": 0.6},
        {"squad": "All squads", "signups": 200, "ftd": 130, "s2d": 0.65},
    ]
    observation = ArmObservation(
        arm="etchbi",
        scenario_id="s_total",
        rep=1,
        completed=True,
        answer_text="A leads.",
        designated_sql=[sql],
    )

    score = score_case(
        scenario,
        observation,
        [ExecutedResult(sql=sql, rows=with_total, row_count=3)],
    )
    assert [item.passed for item in score.items] == [True, True]

    # A third real group is still counted.
    extra_group = [*with_total[:2], {"squad": "C", "signups": 5, "ftd": 1, "s2d": 0.2}]
    score = score_case(
        scenario,
        observation,
        [ExecutedResult(sql=sql, rows=extra_group, row_count=3)],
    )
    assert score.items[0].passed is False

    # A result whose only row is the total is scored, not emptied.
    only_total = [with_total[2]]
    score = score_case(
        scenario,
        observation,
        [ExecutedResult(sql=sql, rows=only_total, row_count=1)],
    )
    assert [item.passed for item in score.items] == [False, True]

    # A window total on every row is a column, not a total row.
    with_window_total = [
        {**row, "all_signups": 200, "all_ftd": 130} for row in with_total[:2]
    ]
    score = score_case(
        scenario,
        observation,
        [ExecutedResult(sql=sql, rows=with_window_total, row_count=2)],
    )
    assert [item.passed for item in score.items] == [True, True]
