from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest

from backend.evaluation.arms.etchbi_arm import EtchBIApiDriver, run_etchbi_case
from backend.evaluation.arms.schema import ArmScenario, ScenarioDataset


class FakeEtchBIReader:
    def __init__(
        self,
        *,
        turns: dict[uuid.UUID, dict[str, Any]] | None = None,
        views: dict[uuid.UUID, list[dict[str, str]]] | None = None,
        controls: dict[uuid.UUID, int] | None = None,
        llm: dict[uuid.UUID, dict[str, Any]] | None = None,
    ) -> None:
        self.turns = turns or {}
        self.views = views or {}
        self.controls = controls or {}
        self.llm = llm or {}

    async def context_facts(self, workspace_id, dataset_id):
        return {}

    async def latest_turn(self, conversation_id: uuid.UUID) -> dict[str, Any] | None:
        return self.turns.get(conversation_id)

    async def report_views(self, conversation_id: uuid.UUID) -> list[dict[str, str]]:
        return self.views.get(conversation_id, [])

    async def control_count(self, conversation_id: uuid.UUID) -> int:
        return self.controls.get(conversation_id, 0)

    async def llm_totals(self, conversation_id: uuid.UUID) -> dict[str, Any]:
        return self.llm.get(
            conversation_id,
            {
                "model_calls": 2,
                "reported_cost_usd": 0.002,
                "input_tokens": 500,
                "output_tokens": 100,
                "cache_read_tokens": 200,
                "unknown_cost_calls": 0,
            },
        )


def make_mock_transport(conversation_id: str) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        url_path = request.url.path
        if url_path == "/api/auth/login":
            return httpx.Response(
                200,
                json={"status": "ok"},
                headers={"set-cookie": "etchbi_session=test_cookie; Path=/"},
            )
        if url_path.endswith("/conversations"):
            return httpx.Response(201, json={"id": conversation_id})
        if "/messages" in url_path:
            # SSE stream
            body = "event: thinking\ndata: {}\n\nevent: done\ndata: {}\n\n"
            return httpx.Response(
                200,
                content=body.encode("utf-8"),
                headers={"content-type": "text/event-stream"},
            )
        return httpx.Response(404)

    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_etchbi_arm_question_case() -> None:
    conv_id = uuid.uuid4()
    transport = make_mock_transport(str(conv_id))
    async with httpx.AsyncClient(transport=transport) as http_client:
        driver = EtchBIApiDriver(
            "http://127.0.0.1:8002", "e2e@example.com", "pass", http=http_client
        )
        reader = FakeEtchBIReader(
            turns={
                conv_id: {
                    "content": "August revenue was $4.78M.",
                    "sql_runs": [
                        {
                            "sql": "SELECT 4780605.46",
                            "error_code": None,
                            "contract_validation": {"status": "pass"},
                        },
                        {"sql": "SELECT 123", "error_code": None},
                    ],
                    "widget_spec": {"type": "kpi"},
                }
            }
        )

        scenario = ArmScenario(
            scenario_id="s_q",
            version="v1",
            title="Question",
            kind="question",
            prompt="What was revenue?",
            dataset=ScenarioDataset(
                workspace_id=str(uuid.uuid4()),
                dataset_id=str(uuid.uuid4()),
                connection_id=str(uuid.uuid4()),
            ),
        )

        obs = await run_etchbi_case(scenario, driver, reader, rep=1)
        assert obs.completed
        assert obs.answer_text == "August revenue was $4.78M."
        assert obs.designated_sql == ["SELECT 4780605.46"]
        assert not obs.asked_question
        assert obs.telemetry.model_calls == 2


@pytest.mark.asyncio
async def test_etchbi_arm_reads_the_report_the_turn_built() -> None:
    conv_id = uuid.uuid4()
    transport = make_mock_transport(str(conv_id))
    async with httpx.AsyncClient(transport=transport) as http_client:
        driver = EtchBIApiDriver(
            "http://127.0.0.1:8002", "e2e@example.com", "pass", http=http_client
        )
        reader = FakeEtchBIReader(
            views={
                conv_id: [
                    {
                        "title": "View 1",
                        "sql": "SELECT {{period_start}}",
                        "executed_sql": "SELECT DATE '2026-08-01'",
                        "reading": "Signups rose 10%.",
                    },
                    {
                        "title": "View 2",
                        "sql": "SELECT 2",
                        "executed_sql": "SELECT 2",
                        "reading": "",
                    },
                ]
            },
            turns={conv_id: {"content": "Your report is ready.", "state": "complete"}},
            controls={conv_id: 0},
        )

        scenario = ArmScenario(
            scenario_id="s_rep",
            version="v1",
            title="Report",
            kind="report",
            prompt="Build a report with 2 views.",
            dataset=ScenarioDataset(
                workspace_id=str(uuid.uuid4()),
                dataset_id=str(uuid.uuid4()),
                connection_id=str(uuid.uuid4()),
            ),
        )

        obs = await run_etchbi_case(scenario, driver, reader, rep=1)

    assert obs.completed
    assert not obs.waited_for_agreement
    # Each view's default-period run (slots filled), in layout order.
    assert obs.designated_sql == ["SELECT DATE '2026-08-01'", "SELECT 2"]
    assert obs.view_titles == ["View 1", "View 2"]
    # The message plus each Reading is the text the answer is scored on.
    assert obs.answer_text == "Your report is ready.\n\nSignups rose 10%."
    assert obs.controls_created == 0


@pytest.mark.asyncio
async def test_etchbi_arm_report_asking_question_instead_of_building() -> None:
    conv_id = uuid.uuid4()
    transport = make_mock_transport(str(conv_id))
    async with httpx.AsyncClient(transport=transport) as http_client:
        driver = EtchBIApiDriver(
            "http://127.0.0.1:8002", "e2e@example.com", "pass", http=http_client
        )
        reader = FakeEtchBIReader(
            turns={
                conv_id: {
                    "content": "Would you like me to include daily rows as well?",
                    "state": "complete",
                }
            },
        )

        scenario = ArmScenario(
            scenario_id="s_rep_ask",
            version="v1",
            title="Report question",
            kind="report",
            prompt="Build a report.",
            dataset=ScenarioDataset(
                workspace_id=str(uuid.uuid4()),
                dataset_id=str(uuid.uuid4()),
                connection_id=str(uuid.uuid4()),
            ),
        )

        obs = await run_etchbi_case(scenario, driver, reader, rep=1)

    assert not obs.completed
    assert obs.asked_question
    assert obs.answer_text == "Would you like me to include daily rows as well?"


def test_executed_sql_fills_the_default_period_and_leaves_slotless_views_alone() -> (
    None
):
    from datetime import UTC, datetime

    from backend.evaluation.arms.etchbi_arm import _executed_sql

    sql = "SELECT * FROM t WHERE d >= {{period_start}} AND d < {{previous_end}}"
    august = {"kind": "fixed", "start": "2026-08-01", "end": "2026-09-01"}
    assert _executed_sql(sql, august, None) == (
        "SELECT * FROM t WHERE d >= DATE '2026-08-01' AND d < DATE '2026-08-01'"
    )
    preset = {"kind": "preset", "preset": "last_month"}
    anchor = datetime(2026, 9, 14, tzinfo=UTC)
    assert "DATE '2026-08-01'" in _executed_sql(sql, preset, anchor)
    assert _executed_sql("SELECT 1 FROM t", august, None) == "SELECT 1 FROM t"
    # A period it cannot resolve leaves the SQL as written rather than guessing.
    assert _executed_sql(sql, None, None) == sql


class MultiTurnReader(FakeEtchBIReader):
    """Answers each turn in order, as the stored conversation would."""

    def __init__(self, answers: list[dict[str, Any]], *, totals: list[dict[str, Any]]):
        super().__init__()
        self._answers = answers
        self._totals = totals
        self._latest_calls = 0
        self._llm_calls = 0

    async def latest_turn(self, conversation_id: uuid.UUID) -> dict[str, Any] | None:
        index = min(self._latest_calls, len(self._answers) - 1)
        self._latest_calls += 1
        return self._answers[index]

    async def llm_totals(self, conversation_id: uuid.UUID) -> dict[str, Any]:
        index = min(self._llm_calls, len(self._totals) - 1)
        self._llm_calls += 1
        return self._totals[index]


def _dataset() -> ScenarioDataset:
    return ScenarioDataset(
        workspace_id=str(uuid.uuid4()),
        dataset_id=str(uuid.uuid4()),
        connection_id=str(uuid.uuid4()),
    )


@pytest.mark.asyncio
async def test_etchbi_arm_reads_the_designated_run_and_what_the_model_saw() -> None:
    conv_id = uuid.uuid4()
    async with httpx.AsyncClient(
        transport=make_mock_transport(str(conv_id))
    ) as http_client:
        driver = EtchBIApiDriver(
            "http://127.0.0.1:8002", "e2e@example.com", "pass", http=http_client
        )
        reader = FakeEtchBIReader(
            turns={
                conv_id: {
                    "content": "Europe led with 120.",
                    "state": "complete",
                    "sql_runs": [
                        {
                            "sql": "SELECT region, revenue FROM t",
                            "row_count": 2,
                            "result_sample": [
                                {"region": "Europe", "revenue": 120},
                                {"region": "Asia", "revenue": 80},
                            ],
                            "designated": True,
                        },
                        {
                            "sql": "SELECT 1 AS diagnostic",
                            "row_count": 1,
                            "result_sample": [{"diagnostic": 1}],
                        },
                        {"sql": "SELECT broken", "error_code": "SafetyHarnessError"},
                    ],
                }
            }
        )
        scenario = ArmScenario(
            scenario_id="s_designated",
            version="v1",
            title="Designated",
            kind="question",
            prompt="Revenue by region?",
            dataset=_dataset(),
        )

        obs = await run_etchbi_case(scenario, driver, reader)

    assert obs.completed
    # The designated run, not the later diagnostic.
    assert obs.designated_sql == ["SELECT region, revenue FROM t"]
    assert [result.sql for result in obs.explored_results] == [
        "SELECT region, revenue FROM t",
        "SELECT 1 AS diagnostic",
    ]
    assert obs.explored_results[0].rows[0] == {"region": "Europe", "revenue": 120}
    assert obs.turn_telemetry == []


@pytest.mark.asyncio
async def test_etchbi_arm_reads_the_turns_visuals_like_the_direct_models_blocks() -> (
    None
):
    conv_id = uuid.uuid4()
    async with httpx.AsyncClient(
        transport=make_mock_transport(str(conv_id))
    ) as http_client:
        driver = EtchBIApiDriver(
            "http://127.0.0.1:8002", "e2e@example.com", "pass", http=http_client
        )
        reader = FakeEtchBIReader(
            turns={
                conv_id: {
                    "content": "Europe led.\n\n[[visual:answer]]",
                    "state": "complete",
                    "sql_runs": [
                        {"sql": "SELECT region FROM t", "designated": True},
                    ],
                    "widget_spec": {"widget": "ranked_breakdown"},
                    "visuals": [
                        {
                            "id": "answer",
                            "title": "Revenue",
                            "sql": "SELECT region FROM t",
                            "chart": {"type": "bar"},
                            "query_id": "q-1",
                            "widget_spec": {"widget": "ranked_breakdown"},
                        }
                    ],
                }
            }
        )
        scenario = ArmScenario(
            scenario_id="s_visuals",
            version="v1",
            title="Visuals",
            kind="question",
            prompt="Revenue by region?",
            dataset=_dataset(),
        )

        obs = await run_etchbi_case(scenario, driver, reader)

    assert obs.visuals == [
        {
            "id": "answer",
            "title": "Revenue",
            "sql": "SELECT region FROM t",
            "chart": {"type": "bar"},
            "spec": {"widget": "ranked_breakdown"},
        }
    ]
    assert obs.answer_text == "Europe led.\n\n[[visual:answer]]"


@pytest.mark.asyncio
async def test_etchbi_arm_runs_a_multi_turn_scenario_in_one_conversation() -> None:
    conv_id = uuid.uuid4()
    sent: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/auth/login":
            return httpx.Response(200, json={"status": "ok"})
        if path.endswith("/conversations"):
            return httpx.Response(201, json={"id": str(conv_id)})
        if "/messages" in path:
            sent.append(f"{path.split('/')[-2]}:{request.content.decode()}")
            return httpx.Response(
                200,
                content=b"event: done\ndata: {}\n\n",
                headers={"content-type": "text/event-stream"},
            )
        return httpx.Response(404)

    reader = MultiTurnReader(
        answers=[
            {"content": "First.", "state": "complete", "sql_runs": []},
            {
                "content": "Second.",
                "state": "complete",
                "sql_runs": [
                    {"sql": "SELECT 2", "row_count": 1, "result_sample": [{"n": 2}]}
                ],
            },
        ],
        totals=[
            {"model_calls": 3, "input_tokens": 300},
            {"model_calls": 8, "input_tokens": 900},
        ],
    )
    scenario = ArmScenario(
        scenario_id="s_multi",
        version="v1",
        title="Multi",
        kind="question",
        turns=["First question?", "And the same for last month?"],
        dataset=_dataset(),
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        driver = EtchBIApiDriver(
            "http://127.0.0.1:8002", "e2e@example.com", "pass", http=http
        )
        obs = await run_etchbi_case(scenario, driver, reader)

    assert [message.split(":", 1)[0] for message in sent] == [str(conv_id)] * 2
    assert "First question?" in sent[0]
    assert "And the same for last month?" in sent[1]
    assert obs.answer_text == "Second."
    assert obs.completed
    assert obs.error is None
    assert [t.model_calls for t in obs.turn_telemetry] == [3, 5]
    assert obs.telemetry.model_calls == 8


@pytest.mark.asyncio
async def test_etchbi_arm_stops_when_an_earlier_turn_did_not_complete() -> None:
    conv_id = uuid.uuid4()
    async with httpx.AsyncClient(
        transport=make_mock_transport(str(conv_id))
    ) as http_client:
        driver = EtchBIApiDriver(
            "http://127.0.0.1:8002", "e2e@example.com", "pass", http=http_client
        )
        reader = FakeEtchBIReader(
            turns={conv_id: {"content": "I couldn't finish.", "state": "incomplete"}}
        )
        scenario = ArmScenario(
            scenario_id="s_multi_fail",
            version="v1",
            title="Multi failure",
            kind="question",
            turns=["First?", "Second?"],
            dataset=_dataset(),
        )

        obs = await run_etchbi_case(scenario, driver, reader)

    assert not obs.completed
    assert obs.error == "turn 1 of 2 did not complete"


def test_native_report_scoring_uses_both_defaults_and_never_guesses_the_anchor() -> (
    None
):
    from backend.evaluation.arms.etchbi_arm import _executed_sql
    from backend.query.dialect import Dialect

    sql = "SELECT {{breakdown}}, SUM(v) FROM t WHERE d >= {{period_start}} GROUP BY 1"
    august = {"kind": "fixed", "start": "2026-08-01", "end": "2026-09-01"}
    spec = {"options": [{"column": "name"}, {"column": "order"}], "default": "order"}
    for dialect, expected in [
        (Dialect.STARROCKS, "`order`"),
        (Dialect.POSTGRESQL, '"order"'),
    ]:
        assert _executed_sql(sql, august, None, breakdown=spec, dialect=dialect) == (
            f"SELECT {expected}, SUM(v) FROM t WHERE d >= DATE '2026-08-01' GROUP BY 1"
        )
        grouped_only = "SELECT {{breakdown}} FROM t"
        assert _executed_sql(
            grouped_only, None, None, breakdown=spec, dialect=dialect
        ) == (f"SELECT {expected} FROM t")
    assert (
        _executed_sql(
            sql, {"kind": "preset", "preset": "last_month"}, None, breakdown=spec
        )
        == sql
    )
