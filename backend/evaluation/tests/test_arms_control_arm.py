from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, cast

import pytest

from backend.agents.answer_loop import ANSWER_VISUAL_SCHEMA, VISUALS_GUIDE
from backend.agents.openai_compat_client import CompatCompletion, CompatToolCall
from backend.context.knowledge import AuthorizedDatasetKnowledge
from backend.evaluation.arms import control_arm
from backend.evaluation.arms.control_arm import (
    BLOCKS_PRESENT_ADDENDUM,
    CONTROL_PROMPT,
    INLINE_PRESENT_ADDENDUM,
    PRESENT_ADDENDUM,
    SUBMIT_ANSWER_TOOL,
    V3_BLOCKS_PRESENT_ADDENDUM,
    build_control_dependencies,
    load_instructions,
    run_control_case,
)
from backend.evaluation.arms.schema import ArmScenario, ScenarioDataset
from backend.query.dialect import Dialect
from backend.query.pool import QueryResult
from backend.shared.errors import CustomerDBQueryError
from backend.storage import datasets as storage_datasets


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
        self.call_history.append(
            {
                "system": system,
                "messages": [dict(m) for m in messages],
                "tool_config": tool_config,
                "reasoning_effort": reasoning_effort,
            }
        )
        if not self.responses:
            raise RuntimeError("FakeChatClient out of scripted responses")
        return self.responses.pop(0)


class FakePool:
    def __init__(self, query_map: dict[str, Any]) -> None:
        self.query_map = query_map
        self.executed_queries: list[str] = []
        self.purposes: list[str] = []

    async def execute(
        self,
        workspace_id: uuid.UUID,
        connection_id: uuid.UUID,
        sql: str,
        *,
        purpose: str,
        **kwargs: Any,
    ) -> QueryResult:
        self.executed_queries.append(sql)
        self.purposes.append(purpose)
        if sql in self.query_map:
            val = self.query_map[sql]
            if isinstance(val, Exception):
                raise val
            return QueryResult(rows=val)
        return QueryResult(rows=[])


@pytest.fixture
def test_scenario() -> ArmScenario:
    return ArmScenario(
        scenario_id="s_test",
        version="v1",
        title="Test question",
        kind="question",
        prompt="What is total revenue?",
        dataset=ScenarioDataset(
            workspace_id="11111111-1111-1111-1111-111111111111",
            dataset_id="56877037-634a-41f8-b54c-1c2f3211cf11",
            connection_id="ce218cda-d054-4d2b-b8bb-961760949cd7",
        ),
        accepted_references=[],
        checklist=[],
    )


@pytest.fixture
def fake_knowledge() -> AuthorizedDatasetKnowledge:
    return AuthorizedDatasetKnowledge(
        workspace_id="11111111-1111-1111-1111-111111111111",
        dataset_id="56877037-634a-41f8-b54c-1c2f3211cf11",
        relation_ref='public."gold.daily_kpis"',
        semantic_layer={"metrics": []},
        semantic_version="v1",
        profiling={},
        authorized_workspace_id="11111111-1111-1111-1111-111111111111",
        authorized_dataset_id="56877037-634a-41f8-b54c-1c2f3211cf11",
    )


@pytest.mark.asyncio
async def test_control_arm_scripted_loop(
    test_scenario: ArmScenario, fake_knowledge: AuthorizedDatasetKnowledge
) -> None:
    # Turn 1: run_sql (valid)
    # Turn 2: run_sql (error from DB)
    # Turn 3: submit_answer
    responses = [
        CompatCompletion(
            text="Let me query the revenue.",
            tool_calls=(
                CompatToolCall(
                    tool_use_id="tu_1",
                    name="run_sql",
                    input={"sql": "SELECT 100", "purpose": "first check"},
                ),
            ),
            stop_reason="tool_use",
            tokens={"input": 100, "output": 20, "cache_read": 30},
            cost_usd=Decimal("0.001"),
        ),
        CompatCompletion(
            text="Query had error, let me try again.",
            tool_calls=(
                CompatToolCall(
                    tool_use_id="tu_2",
                    name="run_sql",
                    input={"sql": "SELECT invalid", "purpose": "retry"},
                ),
            ),
            stop_reason="tool_use",
            tokens={"input": 120, "output": 25},
            cost_usd=Decimal("0.0012"),
        ),
        CompatCompletion(
            text="",
            tool_calls=(
                CompatToolCall(
                    tool_use_id="tu_3",
                    name="submit_answer",
                    input={"answer_markdown": "Revenue is 100.", "sql": "SELECT 100"},
                ),
            ),
            stop_reason="tool_use",
            tokens={"input": 150, "output": 30},
            cost_usd=Decimal("0.0015"),
        ),
    ]

    chat = FakeChatClient(responses)
    pool = FakePool(
        {
            "SELECT 100": [{"revenue": 100}],
            "SELECT invalid": CustomerDBQueryError("Syntax error in query"),
        }
    )

    obs = await run_control_case(
        test_scenario,
        chat=chat,
        pool=pool,
        knowledge=fake_knowledge,
        rep=1,
    )

    assert obs.completed
    assert obs.answer_text == "Revenue is 100."
    assert obs.designated_sql == ["SELECT 100"]
    assert obs.telemetry.model_calls == 3
    assert obs.telemetry.input_tokens == 370
    assert obs.telemetry.cache_read_tokens == 30
    assert pool.purposes == ["control_arm", "control_arm"]
    assert obs.telemetry.output_tokens == 75
    assert abs(obs.telemetry.reported_cost_usd - 0.0037) < 1e-5

    # Check alternating history:
    # Call 1: messages has [user(prompt)]
    assert len(chat.call_history[0]["messages"]) == 1
    # Call 2: messages has [user(prompt), assistant(toolUse), user(toolResult)]
    assert len(chat.call_history[1]["messages"]) == 3
    assert chat.call_history[1]["messages"][1]["role"] == "assistant"
    assert chat.call_history[1]["messages"][2]["role"] == "user"
    assert "toolResult" in chat.call_history[1]["messages"][2]["content"][0]
    # Call 3: messages has [user, asst, user, asst, user]
    assert len(chat.call_history[2]["messages"]) == 5


@pytest.mark.asyncio
async def test_control_arm_end_turn_without_submit(
    test_scenario: ArmScenario, fake_knowledge: AuthorizedDatasetKnowledge
) -> None:
    responses = [
        CompatCompletion(
            text="Querying.",
            tool_calls=(
                CompatToolCall(
                    tool_use_id="tu_1",
                    name="run_sql",
                    input={"sql": "SELECT 42", "purpose": "check"},
                ),
            ),
            stop_reason="tool_use",
            tokens={"input": 50, "output": 10},
            cost_usd=Decimal("0.0005"),
        ),
        CompatCompletion(
            text="The answer is 42.",
            tool_calls=(),
            stop_reason="end_turn",
            tokens={"input": 60, "output": 15},
            cost_usd=Decimal("0.0006"),
        ),
    ]

    chat = FakeChatClient(responses)
    pool = FakePool({"SELECT 42": [{"val": 42}]})

    obs = await run_control_case(
        test_scenario,
        chat=chat,
        pool=pool,
        knowledge=fake_knowledge,
        rep=2,
    )

    # When model ends turn without submit tool, completed=False
    assert not obs.completed
    assert obs.answer_text == "The answer is 42."
    assert obs.designated_sql == ["SELECT 42"]
    assert obs.rep == 2


def _submit(tool_use_id: str, **inputs: Any) -> CompatCompletion:
    return CompatCompletion(
        text="",
        tool_calls=(
            CompatToolCall(tool_use_id=tool_use_id, name="submit_answer", input=inputs),
        ),
        stop_reason="tool_use",
        tokens={"input": 10, "output": 5},
        cost_usd=Decimal("0.0001"),
    )


@pytest.mark.asyncio
async def test_control_uses_stored_starrocks_dataset(
    test_scenario: ArmScenario, monkeypatch: pytest.MonkeyPatch
) -> None:
    scenario = test_scenario
    scenario.dataset.engine = Dialect.STARROCKS
    ws_id = uuid.UUID(scenario.dataset.workspace_id)
    ds_id = uuid.UUID(scenario.dataset.dataset_id)
    conn_id = uuid.UUID(scenario.dataset.connection_id)

    async def get(workspace_id: uuid.UUID, dataset_id: uuid.UUID) -> SimpleNamespace:
        assert (workspace_id, dataset_id) == (ws_id, ds_id)
        return SimpleNamespace(
            id=ds_id,
            connection_id=conn_id,
            engine="starrocks",
            schema_version="v1",
            latest_data_date=None,
            latest_data_date_computed_at=None,
            schema_name="gold",
            table_name="daily_kpis",
            semantic_layer={},
            profiling={},
        )

    async def resolve_model_config(workspace_id: uuid.UUID) -> object:
        assert workspace_id == ws_id
        return object()

    sql = "SELECT SUM(revenue) AS revenue FROM `gold`.`daily_kpis`"
    chat = FakeChatClient(
        [
            CompatCompletion(
                text="",
                tool_calls=(
                    CompatToolCall(
                        tool_use_id="query",
                        name="run_sql",
                        input={"sql": sql, "purpose": "total revenue"},
                    ),
                ),
                stop_reason="tool_use",
                tokens={},
            ),
            _submit("finish", answer_markdown="Revenue was $100.", sql=sql),
        ]
    )
    monkeypatch.setattr(storage_datasets, "get", get)
    monkeypatch.setattr(control_arm, "resolve_model_config", resolve_model_config)
    monkeypatch.setattr(control_arm, "build_chat_client_for", lambda *_args: chat)
    knowledge, _, client, _ = await build_control_dependencies(ds_id, ws_id)
    pool = FakePool({sql: [{"revenue": 100}]})

    observation = await run_control_case(
        scenario, chat=client, pool=pool, knowledge=knowledge, reasoning_effort="low"
    )

    assert observation.completed
    assert pool.executed_queries == [sql]
    assert observation.designated_sql == [sql]
    model_call = chat.call_history[0]
    system = model_call["system"][0]["text"]
    assert "Always write native StarRocks queries" in system
    assert "Query exactly: `gold`.`daily_kpis`" in system
    tool = model_call["tool_config"]["tools"][0]["toolSpec"]
    assert tool["name"] == "run_sql"
    assert tool["inputSchema"]["json"]["properties"]["sql"]["description"] == (
        "The StarRocks query to execute."
    )

    scenario.dataset.engine = Dialect.POSTGRESQL
    with pytest.raises(ValueError, match="Scenario engine"):
        await run_control_case(scenario, chat=client, pool=pool, knowledge=knowledge)

    scenario.dataset.engine = Dialect.STARROCKS
    scenario.dataset.connection_id = str(uuid.uuid4())
    with pytest.raises(ValueError, match="Scenario connection"):
        await run_control_case(scenario, chat=client, pool=pool, knowledge=knowledge)


@pytest.mark.parametrize(
    "version",
    [
        "answer-v1",
        "answer-v2",
        "answer-v3",
        "answer-v4",
        "answer-v5",
        "answer-v6",
        "present-answer-v4-blocks",
    ],
)
def test_starrocks_answer_instructions_use_native_examples(version: str) -> None:
    instructions = load_instructions(version, dialect=Dialect.STARROCKS)
    assert "StarRocks table" in instructions
    assert "FROM `sales`.`orders`" in instructions
    assert "SUM(CASE WHEN order_date" in instructions
    assert "PostgreSQL" not in instructions and "FILTER (WHERE" not in instructions


def _submit_schema(call: dict[str, Any]) -> dict[str, Any]:
    tools = call["tool_config"]["tools"]
    submit = next(t for t in tools if t["toolSpec"]["name"] == "submit_answer")
    schema: dict[str, Any] = submit["toolSpec"]["inputSchema"]["json"]
    return schema


@pytest.mark.asyncio
async def test_a_presentation_run_asks_for_a_visual_and_keeps_it(
    test_scenario: ArmScenario, fake_knowledge: AuthorizedDatasetKnowledge
) -> None:
    chat = FakeChatClient(
        [
            _submit(
                "tu_1",
                answer_markdown="Revenue was **$100**.",
                sql="SELECT 100",
                visual_html="<html><body><canvas></canvas></body></html>",
            )
        ]
    )

    observation = await run_control_case(
        test_scenario,
        chat=chat,  # type: ignore[arg-type]
        pool=FakePool({"SELECT 100": [{"revenue": 100}]}),
        knowledge=fake_knowledge,
        instructions_version="present-v1",
    )

    call = chat.call_history[0]
    assert PRESENT_ADDENDUM in call["system"][0]["text"]
    schema = _submit_schema(call)
    assert "visual_html" in schema["properties"]
    assert "visual_html" in schema["required"]
    assert observation.instructions_version == "present-v1"
    assert observation.visual_html == "<html><body><canvas></canvas></body></html>"
    assert observation.answer_text == "Revenue was **$100**."


@pytest.mark.asyncio
async def test_a_control_run_offers_no_visual_and_ignores_one(
    test_scenario: ArmScenario, fake_knowledge: AuthorizedDatasetKnowledge
) -> None:
    chat = FakeChatClient(
        [
            _submit(
                "tu_1",
                answer_markdown="Revenue was $100.",
                sql="SELECT 100",
                visual_html="<html></html>",
            )
        ]
    )

    observation = await run_control_case(
        test_scenario,
        chat=chat,  # type: ignore[arg-type]
        pool=FakePool({"SELECT 100": [{"revenue": 100}]}),
        knowledge=fake_knowledge,
    )

    assert "visual_html" not in _submit_schema(chat.call_history[0])["properties"]
    assert observation.visual_html is None


@pytest.mark.asyncio
async def test_a_multi_turn_presentation_run_keeps_the_last_turns_visual(
    fake_knowledge: AuthorizedDatasetKnowledge,
) -> None:
    scenario = ArmScenario(
        scenario_id="s_two",
        version="v1",
        title="Two turns",
        kind="question",
        turns=["What is total revenue?", "And by squad?"],
        dataset=ScenarioDataset(
            workspace_id="11111111-1111-1111-1111-111111111111",
            dataset_id="56877037-634a-41f8-b54c-1c2f3211cf11",
            connection_id="ce218cda-d054-4d2b-b8bb-961760949cd7",
        ),
    )
    chat = FakeChatClient(
        [
            _submit(
                "tu_1", answer_markdown="A", sql="SELECT 1", visual_html="<p>1</p>"
            ),
            _submit(
                "tu_2", answer_markdown="B", sql="SELECT 2", visual_html="<p>2</p>"
            ),
        ]
    )

    observation = await run_control_case(
        scenario,
        chat=chat,  # type: ignore[arg-type]
        pool=FakePool({}),
        knowledge=fake_knowledge,
        instructions_version="present-v1",
    )

    assert observation.visual_html == "<p>2</p>"


def test_the_control_prompt_is_unchanged_by_the_presentation_variant() -> None:
    assert load_instructions("control-v1") == CONTROL_PROMPT
    assert load_instructions("present-v1") == f"{CONTROL_PROMPT}\n\n{PRESENT_ADDENDUM}"
    tool_spec = cast(dict[str, Any], SUBMIT_ANSWER_TOOL["toolSpec"])
    assert "visual_html" not in tool_spec["inputSchema"]["json"]["properties"]


def test_the_answer_presentation_variant_is_etchbis_instructions_plus_the_visual() -> (
    None
):
    text = load_instructions("present-answer-v2")
    assert text == f"{load_instructions('answer-v2')}\n\n{PRESENT_ADDENDUM}"


def test_the_narrative_variant_is_answer_v3_plus_the_inline_visuals() -> None:
    text = load_instructions("present-answer-v3")
    assert text == f"{load_instructions('answer-v3')}\n\n{INLINE_PRESENT_ADDENDUM}"
    assert PRESENT_ADDENDUM not in text


def test_the_blocks_variant_is_offered_what_the_product_offers() -> None:
    from backend.evaluation.arms.control_arm import _blocks_tool

    text = load_instructions("present-answer-v3-blocks")
    assert text == f"{load_instructions('answer-v3')}\n\n{V3_BLOCKS_PRESENT_ADDENDUM}"
    assert "Add other visuals only where a point needs more than a sentence" in text
    assert "After every analytical explanation" not in text
    assert load_instructions("present-answer-v4-blocks") == (
        f"{load_instructions('answer-v4')}\n\n{BLOCKS_PRESENT_ADDENDUM}"
    )
    assert VISUALS_GUIDE in BLOCKS_PRESENT_ADDENDUM

    schema = _blocks_tool(SUBMIT_ANSWER_TOOL)["toolSpec"]["inputSchema"]["json"]
    assert schema["properties"]["visuals"]["items"] == ANSWER_VISUAL_SCHEMA


@pytest.mark.asyncio
async def test_an_inline_run_keeps_every_visual_with_its_query(
    test_scenario: ArmScenario, fake_knowledge: AuthorizedDatasetKnowledge
) -> None:
    chat = FakeChatClient(
        [
            _submit(
                "tu_1",
                answer_markdown="Revenue rose.\n\n[[visual:trend]]\n\nCPA drove it.",
                sql="SELECT 100",
                visuals=[
                    {"id": "trend", "sql": "SELECT 1", "html": "<svg></svg>"},
                    {"id": "blank", "sql": "SELECT 2", "html": "  "},
                    "not a visual",
                ],
            )
        ]
    )

    observation = await run_control_case(
        test_scenario,
        chat=chat,  # type: ignore[arg-type]
        pool=FakePool({"SELECT 100": [{"revenue": 100}]}),
        knowledge=fake_knowledge,
        instructions_version="present-answer-v3",
    )

    schema = _submit_schema(chat.call_history[0])
    assert "visuals" in schema["properties"]
    assert "visuals" in schema["required"]
    assert "visual_html" not in schema["properties"]
    assert observation.visuals == [
        {"id": "trend", "sql": "SELECT 1", "html": "<svg></svg>"}
    ]
    assert observation.visual_html is None


@pytest.mark.asyncio
async def test_an_inline_answer_without_visuals_still_completes(
    test_scenario: ArmScenario, fake_knowledge: AuthorizedDatasetKnowledge
) -> None:
    chat = FakeChatClient(
        [_submit("tu_1", answer_markdown="Revenue was $100.", sql="SELECT 100")]
    )

    observation = await run_control_case(
        test_scenario,
        chat=chat,  # type: ignore[arg-type]
        pool=FakePool({"SELECT 100": [{"revenue": 100}]}),
        knowledge=fake_knowledge,
        instructions_version="present-answer-v3",
    )

    assert observation.completed
    assert observation.visuals == []


@pytest.mark.asyncio
async def test_an_inline_report_places_each_views_chart_under_its_reading(
    fake_knowledge: AuthorizedDatasetKnowledge,
) -> None:
    scenario = ArmScenario(
        scenario_id="s_report",
        version="v1",
        title="Report",
        kind="report",
        prompt="Build a report.",
        dataset=ScenarioDataset(
            workspace_id="11111111-1111-1111-1111-111111111111",
            dataset_id="56877037-634a-41f8-b54c-1c2f3211cf11",
            connection_id="ce218cda-d054-4d2b-b8bb-961760949cd7",
        ),
    )
    views = [
        {"title": "Revenue", "sql": "SELECT 1", "reading": "Up.", "visual_html": "<i>"},
        {
            "title": "Signups",
            "sql": "SELECT 2",
            "reading": "Flat.",
            "visual_html": "<b>",
        },
    ]
    chat = FakeChatClient(
        [
            CompatCompletion(
                text="",
                tool_calls=(
                    CompatToolCall(
                        tool_use_id="tu_1",
                        name="submit_report",
                        input={"title": "Performance", "views": views},
                    ),
                ),
                stop_reason="tool_use",
                tokens={"input": 10, "output": 5},
                cost_usd=Decimal("0.0001"),
            )
        ]
    )

    observation = await run_control_case(
        scenario,
        chat=chat,  # type: ignore[arg-type]
        pool=FakePool({}),
        knowledge=fake_knowledge,
        instructions_version="present-answer-v3",
    )

    tools = chat.call_history[0]["tool_config"]["tools"]
    report = next(t for t in tools if t["toolSpec"]["name"] == "submit_report")
    report_schema = report["toolSpec"]["inputSchema"]["json"]
    view_schema = report_schema["properties"]["views"]["items"]
    assert "visual_html" in view_schema["required"]
    assert "title" in report_schema["properties"]
    assert observation.answer_text == (
        "## Performance\n\n"
        "### Revenue\nUp.\n\n[[visual:view-a]]\n\n"
        "### Signups\nFlat.\n\n[[visual:view-b]]"
    )
    assert [v["id"] for v in (observation.visuals or [])] == ["view-a", "view-b"]
