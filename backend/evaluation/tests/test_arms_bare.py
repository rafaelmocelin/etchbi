from __future__ import annotations

import dataclasses
import uuid
from pathlib import Path
from typing import Any, cast

import pytest

from backend.agents.openai_compat_client import CompatCompletion, CompatToolCall
from backend.context.knowledge import AuthorizedDatasetKnowledge
from backend.evaluation.arms.control_arm import (
    BARE_PROMPT_VERSION,
    bare_dataset_section,
    run_control_case,
)
from backend.evaluation.arms.observation import arm_label
from backend.evaluation.arms.runner import run_comparison
from backend.evaluation.arms.schema import (
    ArmObservation,
    ArmScenario,
    ScenarioDataset,
)
from backend.query.pool import QueryResult

WORKSPACE_ID = "11111111-1111-1111-1111-111111111111"
DATASET_ID = "56877037-634a-41f8-b54c-1c2f3211cf11"
CONNECTION_ID = "ce218cda-d054-4d2b-b8bb-961760949cd7"

GLOSSARY_TERM = "Contribution margin means revenue after variable cost"
TABLE_PURPOSE = "Daily performance KPIs for the regional network"
METRIC_EXPRESSION = "SUM(revenue) FILTER (WHERE is_final)"
COLUMN_DESCRIPTION = "Net of refunds, booked in local currency"


class FakeChatClient:
    def __init__(self, responses: list[CompatCompletion]) -> None:
        self.responses = list(responses)
        self.call_history: list[dict[str, Any]] = []

    @property
    def model_id(self) -> str:
        return "glm-5.3-flash"

    async def complete(
        self,
        *,
        system: Any,
        messages: Any,
        tool_config: Any,
        reasoning_effort: str,
        session_id: str,
        **kwargs: Any,
    ) -> CompatCompletion:
        self.call_history.append({"system": system, "messages": list(messages)})
        if not self.responses:
            raise RuntimeError("FakeChatClient out of scripted responses")
        return self.responses.pop(0)


class FakePool:
    async def execute(
        self,
        workspace_id: uuid.UUID,
        connection_id: uuid.UUID,
        sql: str,
        *,
        purpose: str,
        **kwargs: Any,
    ) -> QueryResult:
        return QueryResult(rows=[{"revenue": 100}])


def _submit(tool_use_id: str, **inputs: Any) -> CompatCompletion:
    return CompatCompletion(
        text="",
        tool_calls=(
            CompatToolCall(tool_use_id=tool_use_id, name="submit_answer", input=inputs),
        ),
        stop_reason="tool_use",
        tokens={"input": 10, "output": 5},
    )


def _scenario(scenario_id: str = "s_test") -> ArmScenario:
    return ArmScenario(
        scenario_id=scenario_id,
        version="v1",
        title="Test question",
        kind="question",
        prompt="What is total revenue?",
        dataset=ScenarioDataset(
            workspace_id=WORKSPACE_ID,
            dataset_id=DATASET_ID,
            connection_id=CONNECTION_ID,
        ),
        accepted_references=[],
        checklist=[],
    )


@pytest.fixture
def knowledge() -> AuthorizedDatasetKnowledge:
    """A Dataset with profiling and a semantic layer that both carry content."""
    return AuthorizedDatasetKnowledge(
        workspace_id=WORKSPACE_ID,
        dataset_id=DATASET_ID,
        relation_ref='public."gold.daily_kpis"',
        semantic_layer={
            "table": {"purpose": TABLE_PURPOSE},
            "columns": [
                {
                    "name": "revenue",
                    "type": "numeric",
                    "description": COLUMN_DESCRIPTION,
                },
                {"name": "kpi_date", "type": "date", "description": "Day"},
            ],
            "metrics": [
                {
                    "name": "net_revenue",
                    "expression_sql": METRIC_EXPRESSION,
                    "description": "Revenue after refunds",
                }
            ],
            "glossary": {"contribution margin": GLOSSARY_TERM},
        },
        semantic_version="v1",
        profiling={
            "row_count": 10,
            "columns": [
                {
                    "name": "revenue",
                    "data_type": "numeric",
                    "nullable_fraction": 0.0,
                    "n_distinct": 7,
                    "top_values": ["SECRET_TOP_VALUE"],
                    "min_value": "1",
                    "max_value": "999",
                },
                {
                    "name": "kpi_date",
                    "data_type": "date",
                    "top_values": [],
                    "min_value": "2025-01-01",
                    "max_value": "2025-12-31",
                },
            ],
        },
        authorized_workspace_id=WORKSPACE_ID,
        authorized_dataset_id=DATASET_ID,
    )


def test_bare_section_lists_every_column_name_and_type_and_nothing_else(
    knowledge: AuthorizedDatasetKnowledge,
) -> None:
    section = bare_dataset_section(knowledge)

    assert section == (
        'Table: public."gold.daily_kpis"\n'
        "Columns:\n"
        "- revenue (numeric)\n"
        "- kpi_date (date)"
    )
    for extra in ("SECRET_TOP_VALUE", "min_value", "top_values", "n_distinct"):
        assert extra not in section


def test_bare_section_falls_back_to_semantic_layer_names_and_types(
    knowledge: AuthorizedDatasetKnowledge,
) -> None:
    fallback = dataclasses.replace(knowledge, profiling={})

    section = bare_dataset_section(fallback)

    assert section == (
        'Table: public."gold.daily_kpis"\n'
        "Columns:\n"
        "- revenue (numeric)\n"
        "- kpi_date (date)"
    )
    assert COLUMN_DESCRIPTION not in section


def test_bare_section_raises_when_no_columns_are_known(
    knowledge: AuthorizedDatasetKnowledge,
) -> None:
    empty = dataclasses.replace(knowledge, profiling={}, semantic_layer={"columns": []})

    with pytest.raises(ValueError, match=DATASET_ID):
        bare_dataset_section(empty)


@pytest.mark.asyncio
async def test_a_bare_run_sees_only_table_columns_and_types(
    knowledge: AuthorizedDatasetKnowledge,
) -> None:
    chat = FakeChatClient([_submit("tu_1", answer_markdown="100", sql="SELECT 1")])

    observation = await run_control_case(
        _scenario(),
        chat=cast(Any, chat),
        pool=FakePool(),
        knowledge=knowledge,
        instructions_version=BARE_PROMPT_VERSION,
    )

    system_text = chat.call_history[0]["system"][0]["text"]
    assert 'Table: public."gold.daily_kpis"' in system_text
    assert "- revenue (numeric)" in system_text
    assert "- kpi_date (date)" in system_text
    assert TABLE_PURPOSE not in system_text
    assert GLOSSARY_TERM not in system_text
    assert METRIC_EXPRESSION not in system_text
    assert COLUMN_DESCRIPTION not in system_text
    assert "SECRET_TOP_VALUE" not in system_text
    assert observation.instructions_version == BARE_PROMPT_VERSION


@pytest.mark.asyncio
async def test_a_control_run_on_the_same_knowledge_carries_the_semantic_layer(
    knowledge: AuthorizedDatasetKnowledge,
) -> None:
    chat = FakeChatClient([_submit("tu_1", answer_markdown="100", sql="SELECT 1")])

    await run_control_case(
        _scenario(),
        chat=cast(Any, chat),
        pool=FakePool(),
        knowledge=knowledge,
        instructions_version="control-v1",
    )

    system_text = chat.call_history[0]["system"][0]["text"]
    assert TABLE_PURPOSE in system_text


def test_the_bare_observation_is_labelled_control_bare_v1() -> None:
    observation = ArmObservation(
        arm="control",
        instructions_version=BARE_PROMPT_VERSION,
        scenario_id="s_test",
        rep=1,
        completed=True,
    )

    assert observation.arm == "control"
    assert observation.instructions_version == "bare-v1"
    assert arm_label(observation.arm, observation.instructions_version) == (
        "control[bare-v1]"
    )


@pytest.mark.asyncio
async def test_a_failing_bare_runner_records_under_the_bare_label(
    tmp_path: Path,
) -> None:
    scenarios = [_scenario("case_1")]

    async def bare_runner(scenario: ArmScenario, rep: int) -> ArmObservation:
        raise RuntimeError("bare crashed")

    async def control_runner(scenario: ArmScenario, rep: int) -> ArmObservation:
        return ArmObservation(
            arm="control", scenario_id=scenario.scenario_id, rep=rep, completed=True
        )

    report = await run_comparison(
        scenarios,
        arms=("control-bare", "control"),
        reps=1,
        out_dir=tmp_path,
        control_runner=control_runner,
        arm_runners={"control-bare": bare_runner},
        arm_labels={"control-bare": "control[bare-v1]"},
        executor_pool=cast(Any, FakePool()),
    )

    bare = next(
        r for r in report.records if r.observation.instructions_version == "bare-v1"
    )
    assert bare.observation.arm == "control"
    assert "bare crashed" in str(bare.observation.error)
    assert not bare.observation.completed
    assert len(report.records) == 2


@pytest.mark.asyncio
async def test_resume_keeps_bare_and_plain_control_records_apart(
    tmp_path: Path,
) -> None:
    scenarios = [_scenario("case_1")]
    bare_calls: list[int] = []
    plain_calls: list[int] = []

    async def bare_runner(scenario: ArmScenario, rep: int) -> ArmObservation:
        bare_calls.append(rep)
        return ArmObservation(
            arm="control",
            instructions_version="bare-v1",
            scenario_id=scenario.scenario_id,
            rep=rep,
            completed=True,
        )

    async def plain_runner(scenario: ArmScenario, rep: int) -> ArmObservation:
        plain_calls.append(rep)
        return ArmObservation(
            arm="control",
            instructions_version="control-v1",
            scenario_id=scenario.scenario_id,
            rep=rep,
            completed=True,
        )

    labels = {"control-bare": "control[bare-v1]"}
    common: dict[str, Any] = {
        "arms": ("control-bare", "control"),
        "out_dir": tmp_path,
        "control_runner": plain_runner,
        "arm_runners": {"control-bare": bare_runner},
        "arm_labels": labels,
        "executor_pool": cast(Any, FakePool()),
    }

    await run_comparison(scenarios, reps=1, **common)
    assert bare_calls == [1]
    assert plain_calls == [1]

    # Resume with reps=2: only rep 2 runs for each arm; rep 1 is not shared.
    await run_comparison(scenarios, reps=2, **common)
    assert bare_calls == [1, 2]
    assert plain_calls == [1, 2]

    # A plain control record does not count as a finished bare record.
    plain_only = tmp_path / "plain"
    plain_only.mkdir()
    (plain_only / "records.jsonl").write_text(
        (tmp_path / "records.jsonl").read_text(encoding="utf-8").splitlines()[1] + "\n",
        encoding="utf-8",
    )
    bare_calls.clear()
    plain_calls.clear()
    await run_comparison(scenarios, reps=1, **{**common, "out_dir": plain_only})
    assert bare_calls == [1]
    assert plain_calls == []
