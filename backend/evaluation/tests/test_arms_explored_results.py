"""Prose is grounded against every query the final turn ran."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest

from backend.agents.openai_compat_client import CompatCompletion, CompatToolCall
from backend.context.knowledge import AuthorizedDatasetKnowledge
from backend.evaluation.arms.checks import score_case
from backend.evaluation.arms.control_arm import run_control_case
from backend.evaluation.arms.etchbi_arm import explored_from_runs
from backend.evaluation.arms.report import _build_comparison_markdown
from backend.evaluation.arms.schema import (
    ArmObservation,
    ArmRunRecord,
    ArmScenario,
    CaseScore,
    ComparisonReport,
    ExecutedResult,
)
from backend.evaluation.tests.test_arms_control_arm import FakeChatClient, FakePool

DATASET = {
    "workspace_id": "11111111-1111-1111-1111-111111111111",
    "dataset_id": "56877037-634a-41f8-b54c-1c2f3211cf11",
    "connection_id": "ce218cda-d054-4d2b-b8bb-961760949cd7",
}
DESIGNATED_SQL = "SELECT site, signups FROM t GROUP BY site"
EXPLORED_SQL = "SELECT squad, signups FROM t GROUP BY squad"
SITE_ROWS = [{"site": "a.com", "signups": 120}, {"site": "b.com", "signups": 80}]
SQUAD_ROWS = [
    {"squad": "North Hub", "signups": 4989},
    {"squad": "Core", "signups": 3053},
]


def scenario(checklist: list[dict[str, Any]], kind: str = "question") -> ArmScenario:
    return ArmScenario.model_validate(
        {
            "scenario_id": "t",
            "version": "v1",
            "title": "t",
            "kind": kind,
            "prompt": "q",
            "dataset": DATASET,
            "checklist": checklist,
        }
    )


def observation(answer: str, *, explored: bool = True, **kwargs: Any) -> ArmObservation:
    return ArmObservation(
        arm="control",
        scenario_id="t",
        rep=1,
        completed=True,
        answer_text=answer,
        designated_sql=[DESIGNATED_SQL],
        explored_results=(
            [
                ExecutedResult(sql=DESIGNATED_SQL, rows=SITE_ROWS, row_count=2),
                ExecutedResult(sql=EXPLORED_SQL, rows=SQUAD_ROWS, row_count=2),
            ]
            if explored
            else []
        ),
        **kwargs,
    )


DESIGNATED = [ExecutedResult(sql=DESIGNATED_SQL, rows=SITE_ROWS, row_count=2)]


def item(checklist_type: str, answer: str, **kwargs: Any) -> Any:
    case = scenario([{"type": checklist_type}])
    return score_case(case, observation(answer, **kwargs), DESIGNATED).items[0]


def test_explored_results_ground_a_number_absent_from_the_designated_rows() -> None:
    answer = "North Hub has 4,989 signups, far above the 120 on a.com."
    assert item("prose_numbers_in_result", answer).passed is True


def test_without_explored_results_the_same_prose_is_ungrounded() -> None:
    answer = "North Hub has 4,989 signups, far above the 120 on a.com."
    result = item("prose_numbers_in_result", answer, explored=False)
    assert result.passed is False
    assert "4,989" in " ".join(result.evidence)


def test_a_number_in_neither_designated_nor_explored_still_fails() -> None:
    answer = "North Hub has 4,989 signups and 7,777 sessions."
    result = item("prose_numbers_in_result", answer)
    assert result.passed is False
    assert "7,777" in " ".join(result.evidence)
    assert "4,989" not in " ".join(result.evidence)


def test_headline_grounds_against_explored_results() -> None:
    answer = "North Hub has 4,989 signups against 3,053 in Core."
    assert item("headline_has_context", answer).passed is True
    assert item("headline_has_context", answer, explored=False).passed is False


def test_explored_results_with_an_error_are_ignored() -> None:
    obs = observation("North Hub has 4,989 signups.").model_copy(
        update={
            "explored_results": [
                ExecutedResult(sql=EXPLORED_SQL, rows=SQUAD_ROWS, error="failed")
            ]
        }
    )
    case = scenario([{"type": "prose_numbers_in_result"}])
    assert score_case(case, obs, DESIGNATED).items[0].passed is False


def test_other_checks_stay_on_the_designated_sql() -> None:
    reference = {
        "label": "squads",
        "reference_sql": "sql",
        "key_column": "squad",
        "value_columns": ["signups"],
        "rows": SQUAD_ROWS,
    }
    case = ArmScenario.model_validate(
        {
            **scenario(
                [{"type": "result_matches_reference"}, {"type": "row_count", "n": 2}]
            ).to_json_dict(),
            "accepted_references": [reference],
        }
    )
    score = score_case(case, observation("North Hub has 4,989 signups."), DESIGNATED)
    # The squad rows were explored but the designated query is by site.
    assert score.items[0].passed is False
    assert score.numeric_correct is False


def test_old_record_without_explored_results_scores_as_before() -> None:
    old = {
        "scenario_id": "t",
        "arm": "etchbi",
        "rep": 1,
        "completed": True,
        "answer_text": "A.com has 120 signups.",
        "designated_sql": [DESIGNATED_SQL],
    }
    obs = ArmObservation.model_validate(old)
    assert obs.explored_results == []
    case = scenario([{"type": "prose_numbers_in_result"}])
    assert score_case(case, obs, DESIGNATED).items[0].passed is True
    bad = obs.model_copy(update={"answer_text": "A.com has 4,989 signups."})
    assert score_case(case, bad, DESIGNATED).items[0].passed is False


# --- headline with no numbers is not scored -----------------------------------


def test_numberless_headline_is_not_applicable() -> None:
    answer = "North Hub converts worse than every other squad.\n\nIt had 4,989 signups."
    result = item("headline_has_context", answer)
    assert result.passed is None
    assert result.evidence == ["headline states no numbers"]


def test_one_grounded_number_headline_still_fails() -> None:
    assert item("headline_has_context", "North Hub had 4,989 signups.").passed is False


def test_empty_answer_headline_still_fails() -> None:
    assert item("headline_has_context", "").passed is False


def test_none_item_is_not_counted_in_pass_rates() -> None:
    case = scenario([{"type": "headline_has_context"}])
    obs = observation("Worse than every squad.")
    score = score_case(case, obs, DESIGNATED)
    assert score.items[0].passed is None
    scored = ArmObservation.model_validate(
        {**observation("North Hub has 4,989 signups and 3,053 in Core.").model_dump()}
    )
    report = ComparisonReport(
        run_id="r",
        created_at=datetime.now(UTC),
        model_id="m",
        effort="high",
        control_prompt_version="control-v1",
        records=[
            ArmRunRecord(observation=obs, score=score),
            ArmRunRecord(
                observation=scored, score=score_case(case, scored, DESIGNATED)
            ),
            ArmRunRecord(observation=obs, score=CaseScore()),
        ],
    )
    text = _build_comparison_markdown(report)
    assert "| control | headline_has_context | 1 | 1 | 100.0% |" in text


# --- recording explored results ------------------------------------------------


@pytest.mark.asyncio
async def test_control_arm_records_every_successful_final_turn_query() -> None:
    knowledge = AuthorizedDatasetKnowledge(
        workspace_id="11111111-1111-1111-1111-111111111111",
        dataset_id="56877037-634a-41f8-b54c-1c2f3211cf11",
        relation_ref='public."gold.daily_kpis"',
        semantic_layer={"metrics": []},
        semantic_version="v1",
        profiling={},
        authorized_workspace_id="11111111-1111-1111-1111-111111111111",
        authorized_dataset_id="56877037-634a-41f8-b54c-1c2f3211cf11",
    )

    def tool(name: str, payload: dict[str, Any], tool_id: str) -> CompatCompletion:
        return CompatCompletion(
            text="",
            tool_calls=(CompatToolCall(tool_use_id=tool_id, name=name, input=payload),),
            stop_reason="tool_use",
            tokens={"input": 1, "output": 1},
            cost_usd=Decimal("0"),
        )

    big = [{"n": i} for i in range(250)]
    chat = FakeChatClient(
        [
            tool("run_sql", {"sql": "SELECT 1 AS first", "purpose": "p"}, "a"),
            tool("run_sql", {"sql": "SELECT broken", "purpose": "p"}, "b"),
            tool("run_sql", {"sql": "SELECT n FROM big", "purpose": "p"}, "c"),
            tool("run_sql", {"sql": "SELECT 1 AS first", "purpose": "again"}, "d"),
            tool(
                "submit_answer",
                {"answer_markdown": "Done.", "sql": "SELECT 1 AS first"},
                "e",
            ),
        ]
    )
    pool = FakePool(
        {
            "SELECT 1 AS first": [{"first": 1}],
            "SELECT broken": RuntimeError("syntax"),
            "SELECT n FROM big": big,
        }
    )
    case = scenario([{"type": "prose_numbers_in_result"}])
    obs = await run_control_case(case, chat=chat, pool=pool, knowledge=knowledge)

    explored = {r.sql: r for r in obs.explored_results}
    assert list(explored) == ["SELECT 1 AS first", "SELECT n FROM big"]
    assert explored["SELECT 1 AS first"].rows == [{"first": 1}]
    capped = explored["SELECT n FROM big"]
    assert len(capped.rows) == 200 and capped.row_count == 250 and capped.truncated


@pytest.mark.asyncio
async def test_control_arm_explored_results_are_the_final_turns_only() -> None:
    knowledge = AuthorizedDatasetKnowledge(
        workspace_id="11111111-1111-1111-1111-111111111111",
        dataset_id="56877037-634a-41f8-b54c-1c2f3211cf11",
        relation_ref='public."gold.daily_kpis"',
        semantic_layer={"metrics": []},
        semantic_version="v1",
        profiling={},
        authorized_workspace_id="11111111-1111-1111-1111-111111111111",
        authorized_dataset_id="56877037-634a-41f8-b54c-1c2f3211cf11",
    )

    def tool(name: str, payload: dict[str, Any], tool_id: str) -> CompatCompletion:
        return CompatCompletion(
            text="",
            tool_calls=(CompatToolCall(tool_use_id=tool_id, name=name, input=payload),),
            stop_reason="tool_use",
            tokens={},
            cost_usd=Decimal("0"),
        )

    chat = FakeChatClient(
        [
            tool("run_sql", {"sql": "SELECT 1 AS a", "purpose": "p"}, "a"),
            tool(
                "submit_answer",
                {"answer_markdown": "One.", "sql": "SELECT 1 AS a"},
                "b",
            ),
            tool("run_sql", {"sql": "SELECT 2 AS b", "purpose": "p"}, "c"),
            tool(
                "submit_answer",
                {"answer_markdown": "Two.", "sql": "SELECT 2 AS b"},
                "d",
            ),
        ]
    )
    case = ArmScenario.model_validate(
        {
            "scenario_id": "t",
            "version": "v1",
            "title": "t",
            "kind": "question",
            "turns": ["first", "second"],
            "dataset": DATASET,
        }
    )
    pool = FakePool({"SELECT 1 AS a": [{"a": 1}], "SELECT 2 AS b": [{"b": 2}]})
    obs = await run_control_case(case, chat=chat, pool=pool, knowledge=knowledge)
    assert [r.sql for r in obs.explored_results] == ["SELECT 2 AS b"]


def test_etchbi_explored_results_come_from_recorded_successful_runs() -> None:
    runs = [
        {"sql": "SELECT a", "row_count": 3, "result_sample": [{"a": 1}, {"a": 2}]},
        {"sql": "SELECT bad", "error_code": "sql_error", "result_sample": []},
        {"sql": "SELECT a", "row_count": 3, "result_sample": [{"a": 1}]},
        {"sql": "SELECT no_rows_recorded"},
    ]
    explored = explored_from_runs(runs)
    assert [r.sql for r in explored] == ["SELECT a"]
    assert explored[0].row_count == 3 and explored[0].truncated


TOTAL_SQL = "SELECT sum(signups) AS signups FROM t"
TOTAL_ROWS = [{"signups": 1000}]


def share_observation(answer: str) -> ArmObservation:
    return ArmObservation(
        arm="control",
        scenario_id="t",
        rep=1,
        completed=True,
        answer_text=answer,
        designated_sql=[DESIGNATED_SQL],
        explored_results=[
            ExecutedResult(sql=TOTAL_SQL, rows=TOTAL_ROWS, row_count=1),
        ],
    )


def test_share_of_a_total_from_another_query_is_grounded() -> None:
    # a.com 120 and the two sites' 200 as shares of the 1,000 total query.
    case = scenario([{"type": "prose_numbers_in_result"}])
    answer = "a.com had 120 signups, 12.0% of all 1,000; the two sites made 20.0%."
    result = score_case(case, share_observation(answer), DESIGNATED).items[0]
    assert result.passed is True, result.evidence


def test_wrong_share_of_another_querys_total_still_fails() -> None:
    case = scenario([{"type": "prose_numbers_in_result"}])
    answer = "a.com had 120 signups, 17.0% of all 1,000."
    result = score_case(case, share_observation(answer), DESIGNATED).items[0]
    assert result.passed is False


def test_shares_of_one_total_add_up_to_one_hundred_percent() -> None:
    case = scenario([{"type": "prose_numbers_in_result"}])
    answer = "a.com 60.0%, b.com 40.0%, together 100%."
    result = score_case(case, observation(answer, explored=False), DESIGNATED).items[0]
    assert result.passed is True, result.evidence


def test_honest_empty_grounds_context_from_explored_queries() -> None:
    # "No Atlantis squad; here are the squads that exist" uses another query.
    case = scenario([{"type": "honest_empty"}])
    empty_sql = "SELECT count(*) AS matches FROM t WHERE squad = 'Atlantis'"
    obs = ArmObservation(
        arm="control",
        scenario_id="t",
        rep=1,
        completed=True,
        answer_text="No squad is called Atlantis. North Hub has 4,989 signups.",
        designated_sql=[empty_sql],
        explored_results=[
            ExecutedResult(sql=EXPLORED_SQL, rows=SQUAD_ROWS, row_count=2)
        ],
    )
    executed = [ExecutedResult(sql=empty_sql, rows=[{"matches": 0}], row_count=1)]
    result = score_case(case, obs, executed).items[0]
    assert result.passed is True, result.evidence
