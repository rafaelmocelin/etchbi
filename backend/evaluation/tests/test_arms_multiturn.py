"""Multi-turn scenarios, the shared history rendering, and the instructions option."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner
from pydantic import ValidationError

from backend.agents.openai_compat_client import CompatCompletion, CompatToolCall
from backend.cli import cli
from backend.context.history import (
    HISTORY_ROW_CAP,
    HistorySql,
    HistoryTurn,
    render_answer,
    render_history_messages,
)
from backend.context.knowledge import AuthorizedDatasetKnowledge
from backend.evaluation.arms.control_arm import (
    CONTROL_PROMPT,
    InstructionsError,
    load_instructions,
    run_control_case,
)
from backend.evaluation.arms.observation import arm_label
from backend.evaluation.arms.references import load_scenarios_from_dir
from backend.evaluation.arms.schema import ArmScenario, ScenarioDataset
from backend.evaluation.tests.test_arms_control_arm import FakeChatClient, FakePool

SCENARIOS = Path(__file__).parents[1] / "scenarios/daily_kpis"
DATASET = ScenarioDataset(
    workspace_id="11111111-1111-1111-1111-111111111111",
    dataset_id="56877037-634a-41f8-b54c-1c2f3211cf11",
    connection_id="ce218cda-d054-4d2b-b8bb-961760949cd7",
)


def scenario_data(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "scenario_id": "multi",
        "version": "v1",
        "title": "multi",
        "kind": "question",
        "dataset": DATASET.model_dump(),
    }
    data.update(overrides)
    return data


@pytest.fixture
def knowledge() -> AuthorizedDatasetKnowledge:
    return AuthorizedDatasetKnowledge(
        workspace_id=DATASET.workspace_id,
        dataset_id=DATASET.dataset_id,
        relation_ref='public."gold.daily_kpis"',
        semantic_layer={"metrics": []},
        semantic_version="v1",
        profiling={},
        authorized_workspace_id=DATASET.workspace_id,
        authorized_dataset_id=DATASET.dataset_id,
    )


def call(name: str, tool_input: dict[str, Any], tool_id: str) -> CompatCompletion:
    return CompatCompletion(
        text="",
        tool_calls=(CompatToolCall(tool_use_id=tool_id, name=name, input=tool_input),),
        stop_reason="tool_use",
        tokens={"input": 10, "output": 5},
        cost_usd=Decimal("0.001"),
    )


# --- scenario validation -----------------------------------------------------


def test_prompt_xor_turns() -> None:
    single = ArmScenario.model_validate(scenario_data(prompt="one question"))
    assert single.all_turns == ["one question"]
    assert single.final_prompt == "one question"

    multi = ArmScenario.model_validate(scenario_data(turns=["first", "second"]))
    assert multi.all_turns == ["first", "second"]
    assert multi.final_prompt == "second"
    assert multi.kinds_by_turn == ["question", "question"]


@pytest.mark.parametrize(
    "overrides",
    [
        {},
        {"prompt": "a", "turns": ["a", "b"]},
        {"prompt": "  "},
        {"turns": ["only one"]},
        {"turns": ["a", " "]},
    ],
)
def test_prompt_and_turns_must_be_exactly_one(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ArmScenario.model_validate(scenario_data(**overrides))


def test_turn_kinds_must_match_turns_and_end_on_kind() -> None:
    with pytest.raises(ValidationError):
        ArmScenario.model_validate(
            scenario_data(turns=["a", "b"], turn_kinds=["question"])
        )
    with pytest.raises(ValidationError):
        ArmScenario.model_validate(
            scenario_data(
                kind="report", turns=["a", "b"], turn_kinds=["report", "question"]
            )
        )
    ok = ArmScenario.model_validate(
        scenario_data(
            kind="report", turns=["a", "b"], turn_kinds=["question", "report"]
        )
    )
    assert ok.kinds_by_turn == ["question", "report"]


def test_single_turn_prompt_refuses_multi_turn() -> None:
    multi = ArmScenario.model_validate(scenario_data(turns=["a", "b"]))
    with pytest.raises(ValueError, match="multi-turn"):
        multi.single_turn_prompt()


def test_every_stored_scenario_loads_and_round_trips() -> None:
    scenarios, _ = load_scenarios_from_dir(SCENARIOS)
    assert len(scenarios) == 21
    for scenario in scenarios:
        dumped = scenario.to_json_dict()
        assert ArmScenario.model_validate(dumped) == scenario
        if not scenario.turns:
            assert "turns" not in dumped and dumped["prompt"] == scenario.prompt


def test_new_multi_turn_scenarios_are_declared() -> None:
    scenarios, _ = load_scenarios_from_dir(SCENARIOS)
    by_id = {s.scenario_id: s for s in scenarios}
    followup = by_id["followup-why-north-hub-lower"]
    assert len(followup.turns) == 2 and "North Hub" in followup.turns[-1]
    edit = by_id["report-edit-weekly-and-drop"]
    assert edit.kind == "report" and len(edit.turns) == 2
    add = by_id["add-to-report-then-july"]
    assert add.kinds_by_turn == ["question", "report", "report"]
    assert add.period is not None and add.period.start.isoformat() == "2026-07-01"
    filtered = by_id["report-comparison-filtered-squads"]
    assert not filtered.turns and filtered.previous is not None


# --- history rendering -------------------------------------------------------


def test_history_renders_question_then_answer_with_sql_and_rows() -> None:
    turn = HistoryTurn(
        question="Revenue by month?",
        answer_markdown="Revenue rose 30.73%.",
        queries=[
            HistorySql(
                sql="SELECT month, revenue FROM t",
                rows=[
                    {"month": "2026-07", "revenue": 10},
                    {"month": "2026-08", "revenue": 13},
                ],
                row_count=2,
            )
        ],
    )
    messages = render_history_messages([turn])
    assert [m["role"] for m in messages] == ["user", "assistant"]
    assert messages[0]["content"] == [{"text": "Revenue by month?"}]
    text = messages[1]["content"][0]["text"]
    assert text.startswith("Revenue rose 30.73%.")
    assert "SELECT month, revenue FROM t" in text
    assert "Result (2 rows):" in text
    assert '{"month": "2026-07", "revenue": 10}' in text
    # Plain text only: no tool blocks in history.
    assert all(set(block) == {"text"} for m in messages for block in m["content"])


def test_history_caps_rows_and_says_how_many_exist() -> None:
    rows = [{"n": i} for i in range(120)]
    turn = HistoryTurn(
        question="q",
        answer_markdown="a",
        queries=[HistorySql(sql="SELECT n", rows=rows, row_count=120)],
    )
    text = render_answer(turn)
    assert f"first {HISTORY_ROW_CAP} of 120 rows" in text
    assert f'"n": {HISTORY_ROW_CAP - 1}' in text
    assert f'"n": {HISTORY_ROW_CAP}}}' not in text


def test_history_report_turn_renders_each_view() -> None:
    turn = HistoryTurn(
        question="Build the report",
        queries=[
            HistorySql(
                sql="SELECT 1 AS a",
                rows=[{"a": 1}],
                row_count=1,
                title="Revenue",
                reading="Revenue is 1.",
            ),
            HistorySql(
                sql="SELECT 2 AS b", title="Squads", reading="Two squads.", error="boom"
            ),
        ],
    )
    text = render_answer(turn)
    assert "### Revenue\nRevenue is 1." in text
    assert "### Squads\nTwo squads." in text
    assert "failed when re-run (boom)" in text
    assert text.index("### Revenue") < text.index("### Squads")


def test_history_is_empty_without_earlier_turns() -> None:
    assert render_history_messages([]) == []


# --- control arm, multi turn -------------------------------------------------


@pytest.mark.asyncio
async def test_control_arm_carries_history_not_tool_calls(
    knowledge: AuthorizedDatasetKnowledge,
) -> None:
    scenario = ArmScenario.model_validate(
        scenario_data(turns=["First question?", "Why is that?"])
    )
    chat = FakeChatClient(
        [
            call("run_sql", {"sql": "SELECT 1 AS n", "purpose": "p"}, "t1"),
            call(
                "submit_answer",
                {"answer_markdown": "It is one.", "sql": "SELECT 1 AS n"},
                "t2",
            ),
            call("run_sql", {"sql": "SELECT 2 AS n", "purpose": "p"}, "t3"),
            call(
                "submit_answer",
                {"answer_markdown": "Because two.", "sql": "SELECT 2 AS n"},
                "t4",
            ),
        ]
    )
    pool = FakePool({"SELECT 1 AS n": [{"n": 1}], "SELECT 2 AS n": [{"n": 2}]})

    obs = await run_control_case(scenario, chat=chat, pool=pool, knowledge=knowledge)

    assert obs.completed and obs.instructions_version == "control-v1"
    assert obs.answer_text == "Because two." and obs.designated_sql == ["SELECT 2 AS n"]
    # Telemetry sums across turns and is also kept per turn.
    assert obs.telemetry.model_calls == 4
    assert [t.model_calls for t in obs.turn_telemetry] == [2, 2]
    assert sum(t.input_tokens for t in obs.turn_telemetry) == obs.telemetry.input_tokens
    # Turn 1 sees only its question; turn 2 starts with plain history.
    first = chat.call_history[0]["messages"]
    assert len(first) == 1 and first[0]["content"] == [{"text": "First question?"}]
    second = chat.call_history[2]["messages"]
    assert [m["role"] for m in second] == ["user", "assistant", "user"]
    assert second[0]["content"] == [{"text": "First question?"}]
    answer_text = second[1]["content"][0]["text"]
    assert "It is one." in answer_text and "SELECT 1 AS n" in answer_text
    assert '{"n": 1}' in answer_text
    assert second[2]["content"] == [{"text": "Why is that?"}]
    # No tool calls or intermediate results from turn 1 carry over.
    assert all(
        "toolUse" not in b and "toolResult" not in b
        for m in second
        for b in m["content"]
    )
    # The designated SQL is re-run through the same pool for the history rows.
    assert pool.purposes.count("control_arm_history") == 1


@pytest.mark.asyncio
async def test_control_arm_history_carries_no_totals_even_for_grouped_results(
    knowledge: AuthorizedDatasetKnowledge,
) -> None:
    """Totals are an EtchBI addition; the direct model's history is unchanged."""
    grouped = "SELECT squad, SUM(r) AS r FROM t GROUP BY squad"
    scenario = ArmScenario.model_validate(scenario_data(turns=["Revenue?", "Why?"]))
    chat = FakeChatClient(
        [
            call("run_sql", {"sql": grouped, "purpose": "p"}, "t1"),
            call("submit_answer", {"answer_markdown": "A.", "sql": grouped}, "t2"),
            call("run_sql", {"sql": grouped, "purpose": "p"}, "t3"),
            call("submit_answer", {"answer_markdown": "B.", "sql": grouped}, "t4"),
        ]
    )
    pool = FakePool({grouped: [{"squad": "N", "r": 1}, {"squad": "S", "r": 2}]})

    await run_control_case(scenario, chat=chat, pool=pool, knowledge=knowledge)

    history = chat.call_history[2]["messages"][1]["content"][0]["text"]
    assert '{"squad": "S", "r": 2}' in history
    assert "Totals of all rows" not in history
    assert "totals_of_all_rows" not in json.dumps(chat.call_history[1]["messages"])


def test_history_prints_totals_after_the_rows_only_when_it_has_them() -> None:
    rows = [{"n": 1, "total": 10}, {"n": 2, "total": 5}]
    sql = "SELECT n, SUM(x) AS total FROM t GROUP BY n"
    plain = HistoryTurn(
        question="q", answer_markdown="a", queries=[HistorySql(sql=sql, rows=rows)]
    )
    with_totals = HistoryTurn(
        question="q",
        answer_markdown="a",
        queries=[HistorySql(sql=sql, rows=rows, totals={"total": 15})],
    )
    assert "Totals" not in render_answer(plain)
    text = render_answer(with_totals)
    assert text == render_answer(plain) + '\nTotals of all rows: {"total": 15}'


@pytest.mark.asyncio
async def test_control_arm_report_turn_history_uses_views(
    knowledge: AuthorizedDatasetKnowledge,
) -> None:
    scenario = ArmScenario.model_validate(
        scenario_data(
            kind="report",
            turns=["Build a report", "Drop the revenue view"],
            turn_kinds=["report", "report"],
        )
    )
    chat = FakeChatClient(
        [
            call(
                "submit_report",
                {
                    "views": [
                        {
                            "title": "Revenue",
                            "sql": "SELECT 10 AS r",
                            "reading": "Ten.",
                        },
                        {
                            "title": "Squads",
                            "sql": "SELECT 'a' AS s",
                            "reading": "One squad.",
                        },
                    ]
                },
                "t1",
            ),
            call(
                "submit_report",
                {
                    "views": [
                        {"title": "Squads", "sql": "SELECT 'a' AS s", "reading": "One."}
                    ]
                },
                "t2",
            ),
        ]
    )
    pool = FakePool({"SELECT 10 AS r": [{"r": 10}], "SELECT 'a' AS s": [{"s": "a"}]})

    obs = await run_control_case(scenario, chat=chat, pool=pool, knowledge=knowledge)

    assert obs.completed and obs.designated_sql == ["SELECT 'a' AS s"]
    assert obs.view_titles == ["Squads"]
    history = chat.call_history[1]["messages"][1]["content"][0]["text"]
    assert "### Revenue\nTen." in history and "### Squads\nOne squad." in history
    assert '{"r": 10}' in history
    # Both turns used the report tool.
    names = [
        t["toolSpec"]["name"] for t in chat.call_history[1]["tool_config"]["tools"]
    ]
    assert "submit_report" in names and "submit_answer" not in names


@pytest.mark.asyncio
async def test_control_arm_per_turn_kinds_pick_the_tool(
    knowledge: AuthorizedDatasetKnowledge,
) -> None:
    scenario = ArmScenario.model_validate(
        scenario_data(
            kind="report",
            turns=["A question", "Make it a report"],
            turn_kinds=["question", "report"],
        )
    )
    chat = FakeChatClient(
        [
            call(
                "submit_answer",
                {"answer_markdown": "Answer.", "sql": "SELECT 1 AS n"},
                "t1",
            ),
            call(
                "submit_report",
                {"views": [{"title": "T", "sql": "SELECT 1 AS n", "reading": "R"}]},
                "t2",
            ),
        ]
    )
    pool = FakePool({"SELECT 1 AS n": [{"n": 1}]})
    obs = await run_control_case(scenario, chat=chat, pool=pool, knowledge=knowledge)
    assert obs.completed
    first_tools = [
        t["toolSpec"]["name"] for t in chat.call_history[0]["tool_config"]["tools"]
    ]
    second_tools = [
        t["toolSpec"]["name"] for t in chat.call_history[1]["tool_config"]["tools"]
    ]
    assert "submit_answer" in first_tools and "submit_report" in second_tools


@pytest.mark.asyncio
async def test_control_arm_stops_when_an_earlier_turn_does_not_complete(
    knowledge: AuthorizedDatasetKnowledge,
) -> None:
    scenario = ArmScenario.model_validate(scenario_data(turns=["First?", "Second?"]))
    chat = FakeChatClient(
        [
            CompatCompletion(
                text="I am not sure.", tool_calls=(), stop_reason="end_turn", tokens={}
            )
        ]
    )
    obs = await run_control_case(
        scenario, chat=chat, pool=FakePool({}), knowledge=knowledge
    )
    assert not obs.completed
    assert obs.error == "turn 1 of 2 did not complete"
    assert len(chat.call_history) == 1


@pytest.mark.asyncio
async def test_single_turn_scenario_is_unchanged(
    knowledge: AuthorizedDatasetKnowledge,
) -> None:
    scenario = ArmScenario.model_validate(scenario_data(prompt="Just one"))
    chat = FakeChatClient(
        [call("submit_answer", {"answer_markdown": "Done.", "sql": "SELECT 1"}, "t1")]
    )
    obs = await run_control_case(
        scenario,
        chat=chat,
        pool=FakePool({"SELECT 1": [{"x": 1}]}),
        knowledge=knowledge,
    )
    assert obs.completed and obs.turn_telemetry == []
    assert len(chat.call_history[0]["messages"]) == 1


# --- instructions option -----------------------------------------------------


def test_control_instructions_are_the_built_in_prompt() -> None:
    assert load_instructions("control-v1") == CONTROL_PROMPT


def test_answer_instructions_load_the_skill_file(tmp_path: Path) -> None:
    (tmp_path / "answer").mkdir()
    (tmp_path / "answer" / "v1.md").write_text(
        "  Write the answer.\n", encoding="utf-8"
    )
    assert load_instructions("answer-v1", skills_dir=tmp_path) == "Write the answer."


def test_answer_instructions_missing_file_is_a_clear_error(tmp_path: Path) -> None:
    with pytest.raises(InstructionsError, match=r"answer/v1\.md.*does not exist"):
        load_instructions("answer-v1", skills_dir=tmp_path)


def test_answer_v2_instructions_load_the_v2_skill_file(tmp_path: Path) -> None:
    (tmp_path / "answer").mkdir()
    (tmp_path / "answer" / "v2.md").write_text(
        "---\nname: answer\n---\n\nNo head arithmetic.\n", encoding="utf-8"
    )
    assert load_instructions("answer-v2", skills_dir=tmp_path) == (
        "No head arithmetic."
    )
    with pytest.raises(InstructionsError, match=r"answer/v1\.md.*does not exist"):
        load_instructions("answer-v1", skills_dir=tmp_path)


def test_the_shipped_answer_instructions_load_for_the_direct_model() -> None:
    from backend.context.answer_context import load_answer_skill

    # The direct model reads exactly the text the product reads.
    assert load_instructions("answer-v6") == load_answer_skill()
    assert load_instructions("answer-v5") != load_answer_skill()
    assert load_instructions("answer-v4") != load_answer_skill()
    assert "totals_of_all_rows" in load_instructions("answer-v2")
    assert "totals_of_all_rows" in load_instructions("answer-v3")
    assert "totals_of_all_rows" not in load_instructions("answer-v1")


def test_unknown_instructions_version_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(InstructionsError, match="Unknown instructions version"):
        load_instructions("answer-v9", skills_dir=tmp_path)


@pytest.mark.asyncio
async def test_run_uses_chosen_instructions_in_system_prompt(
    knowledge: AuthorizedDatasetKnowledge, tmp_path: Path
) -> None:
    (tmp_path / "answer").mkdir()
    (tmp_path / "answer" / "v1.md").write_text("ANSWER-V1-MARKER", encoding="utf-8")
    scenario = ArmScenario.model_validate(scenario_data(prompt="Q"))
    chat = FakeChatClient(
        [call("submit_answer", {"answer_markdown": "A.", "sql": "SELECT 1"}, "t1")]
    )
    obs = await run_control_case(
        scenario,
        chat=chat,
        pool=FakePool({"SELECT 1": [{"x": 1}]}),
        knowledge=knowledge,
        instructions_version="answer-v1",
        skills_dir=tmp_path,
    )
    system = chat.call_history[0]["system"][0]["text"]
    assert system.startswith("ANSWER-V1-MARKER")
    assert "# Dataset" in system and "public" in system
    assert CONTROL_PROMPT not in system
    assert obs.instructions_version == "answer-v1"
    # Tools stay the same.
    names = [
        t["toolSpec"]["name"] for t in chat.call_history[0]["tool_config"]["tools"]
    ]
    assert names == ["run_sql", "submit_answer"]


def test_cli_fails_early_when_answer_instructions_are_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        "backend.evaluation.arms.control_arm.SKILLS_DIR", tmp_path, raising=True
    )
    result = CliRunner().invoke(
        cli,
        ["control-arm", "run", "--arms", "control", "--instructions", "answer-v1"],
    )
    assert result.exit_code != 0
    assert "does not exist" in result.output


def test_arm_label_distinguishes_instructions() -> None:
    assert arm_label("control", None) == "control"
    assert arm_label("control", "control-v1") == "control"
    assert arm_label("control", "answer-v1") == "control[answer-v1]"
    assert arm_label("control", "answer-v2") == "control[answer-v2]"
    assert arm_label("etchbi", None) == "etchbi"


def test_report_names_each_control_instructions_separately() -> None:
    from datetime import UTC, datetime

    from backend.evaluation.arms.report import _build_comparison_markdown
    from backend.evaluation.arms.schema import (
        ArmObservation,
        ArmRunRecord,
        CaseScore,
        ComparisonReport,
    )

    def record(version: str | None, correct: bool) -> ArmRunRecord:
        return ArmRunRecord(
            observation=ArmObservation(
                arm="control",
                instructions_version=version,
                scenario_id="s",
                rep=1,
                completed=True,
            ),
            score=CaseScore(numeric_correct=correct),
        )

    report = ComparisonReport(
        run_id="r",
        created_at=datetime.now(UTC),
        model_id="m",
        effort="high",
        control_prompt_version="answer-v1",
        records=[record("control-v1", True), record("answer-v1", False)],
    )
    text = _build_comparison_markdown(report)
    assert "| control | 1 | 100.0% |" in text
    assert "| control[answer-v1] | 1 | 0.0% |" in text
    assert "Control Prompt Version**: answer-v1" in text
    json.dumps(report.model_dump(mode="json"))
