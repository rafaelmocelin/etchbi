"""TDD test suite for ConfiguratorLoopController (phase1-26).

Cycles:
  1. Tracer bullet: 1 ask_clarification → finalize; DB state=ready, DONE emitted.
  2. 4-turn clarification → finalize; 4 PROSE_CHUNK events, then DONE.
  3. Turn cap: MAX_TURNS exhausted without finalize; ERROR, state=clarifying.
  4. Exception on turn 1: partial progress saved via try/finally; ERROR emitted.
  5. run_profile_query: QUERY_STARTED + QUERY_COMPLETED, result fed to model.
"""

from __future__ import annotations

import asyncio
import copy
import json
import uuid
from collections.abc import Awaitable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import text

from backend.agents.configurator import (
    FINALIZE_SIGNAL,
    TOOL_CONFIG,
    ConfiguratorLoopController,
    SupportsConfiguratorInvoke,
    ToolCall,
    TurnResponse,
    build_configurator_client,
    is_repeat_clarification,
)
from backend.agents.configurator import (
    FakeConfiguratorClient as SmokeFakeConfiguratorClient,
)
from backend.observability.purposes import FINALIZE_SEMANTIC_LAYER
from backend.query.pool import QueryResult
from backend.query.safety import validate_select_only
from backend.shared.config import get_settings
from backend.shared.db import get_engine, metadata_session
from backend.shared.sse_events import SSEEvent, TypedSSEEvent
from backend.storage.configurator_sessions import PublicConfiguratorState

# ── Fakes ─────────────────────────────────────────────────────────────────────


class FakeConfiguratorClient:
    """Returns pre-defined TurnResponse objects in order."""

    def __init__(self, turns: list[TurnResponse]) -> None:
        self._turns = turns
        self._cursor = 0
        self.calls: list[tuple[list[dict], list[dict], str]] = []
        self.context_manifest: dict[str, object] | None = None
        self.context_policy_version: str | None = None

    def set_context_manifest(
        self,
        manifest: dict[str, object],
        policy_version: str,
    ) -> None:
        self.context_manifest = manifest
        self.context_policy_version = policy_version

    async def invoke_turn(
        self,
        *,
        system: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        purpose: str,
        conversation_id: str | None = None,
    ) -> TurnResponse:
        self.calls.append((copy.deepcopy(system), copy.deepcopy(messages), purpose))
        index = min(self._cursor, len(self._turns) - 1)
        self._cursor += 1
        return self._turns[index]


class RaisingConfiguratorClient:
    """Raises RuntimeError on the specified turn (1-indexed)."""

    def __init__(self, fail_on_turn: int = 1) -> None:
        self._fail_on = fail_on_turn
        self._cursor = 0

    async def invoke_turn(
        self,
        *,
        system: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        purpose: str,
        conversation_id: str | None = None,
    ) -> TurnResponse:
        self._cursor += 1
        if self._cursor >= self._fail_on:
            raise RuntimeError("Simulated Bedrock failure")
        return TurnResponse(text="thinking...", tool_calls=[], stop_reason="end_turn")


class ReadTimeoutError(Exception):
    pass


class TimeoutThenSuccessConfiguratorClient(FakeConfiguratorClient):
    """Raises a retryable timeout once, then continues with sequence responses."""

    def __init__(self, turns: list[TurnResponse]) -> None:
        super().__init__(turns)
        self._raised = False

    async def invoke_turn(
        self,
        *,
        system: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        purpose: str,
        conversation_id: str | None = None,
    ) -> TurnResponse:
        self.calls.append((copy.deepcopy(system), copy.deepcopy(messages), purpose))
        if not self._raised:
            self._raised = True
            raise ReadTimeoutError("Simulated read timeout")
        index = min(self._cursor, len(self._turns) - 1)
        self._cursor += 1
        return self._turns[index]


class ValidatingStubPool:
    """Runs validate_select_only; returns pre-set rows keyed by SQL substring."""

    def __init__(
        self,
        responses: dict[str, QueryResult] | None = None,
        *,
        metric_evidence: bool = True,
    ) -> None:
        self._responses: dict[str, QueryResult] = responses or {}
        self._metric_evidence = metric_evidence
        self.calls: list[tuple[str, str]] = []

    async def execute(
        self,
        workspace_id: uuid.UUID,
        connection_id: uuid.UUID,
        sql: str,
        *,
        purpose: str,
        dataset_id: uuid.UUID | None = None,
        conversation_id: uuid.UUID | None = None,
    ) -> QueryResult:
        validate_select_only(sql)
        self.calls.append((sql, purpose))
        for key, result in self._responses.items():
            if key in sql:
                return result
        if self._metric_evidence and "AS formula_value" in sql:
            return QueryResult(
                rows=[
                    {
                        "formula_value": "0.25",
                        "reference_value": "0.25",
                        "evaluated_row_count": 40,
                    }
                ]
            )
        return QueryResult(rows=[])


# ── helpers ───────────────────────────────────────────────────────────────────


def _clarify(question: str, uid: str = "tc1") -> TurnResponse:
    return TurnResponse(
        text="",
        tool_calls=[
            ToolCall(
                tool_use_id=uid,
                name="ask_clarification",
                input={"question": question},
            )
        ],
        stop_reason="tool_use",
    )


def _finalize(layer: dict, quality: int = 8) -> TurnResponse:
    if layer.get("knowledge_contract_version") != 1:
        layer = {**_provenance_ready_layer(), **layer}
    return TurnResponse(
        text="",
        tool_calls=[
            ToolCall(
                tool_use_id="tf1",
                name="finalize_semantic_layer",
                input={
                    "layer": layer,
                    "starter_questions": ["What happened last month?"],
                    "quality_score": quality,
                },
            )
        ],
        stop_reason="tool_use",
    )


def _provenance_ready_layer() -> dict[str, Any]:
    return {
        "knowledge_contract_version": 1,
        "table": {
            "purpose": "Daily order conversion",
            "grain": "One row per reporting day",
            "canonical_timestamp": "reporting_day",
            "timezone": "UTC",
            "population_notes": "Production traffic",
            "metadata": {
                "confidence": "high",
                "freshness": "current",
                "approved": True,
                "provenance": [{"source": "administrator", "source_id": "answer-1"}],
            },
        },
        "columns": [
            {
                "name": "reporting_day",
                "type": "date",
                "confidence": "high",
                "freshness": "current",
                "approved": True,
                "provenance": [{"source": "schema", "source_id": "reporting_day"}],
            }
        ],
        "metrics": [
            {
                "name": "conversion_rate",
                "expression_sql": (
                    "SUM(conversions)::numeric / NULLIF(SUM(clicks), 0)"
                ),
                "format": "percent",
                "aggregation_behavior": "ratio",
                "numerator": {
                    "expression_sql": "conversions",
                    "aggregation": "sum",
                },
                "denominator": {
                    "expression_sql": "clicks",
                    "aggregation": "sum",
                },
                "confidence": "high",
                "freshness": "current",
                "approved": True,
                "provenance": [
                    {"source": "validated_derivation", "source_id": "metric-1"}
                ],
            }
        ],
    }


def run_test[T](coro: Awaitable[T]) -> T:
    """Run a coroutine in a fresh event loop, cleaning up the DB engine after."""

    async def runner() -> T:
        get_engine.cache_clear()
        try:
            return await coro
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    return asyncio.run(runner())


async def _seed(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    connection_id: uuid.UUID,
    dataset_id: uuid.UUID,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Configurator', 'configurator', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Cfg User', 'x')"
            ),
            {"id": user_id, "email": f"{user_id}@example.com"},
        )
        await session.execute(
            text(
                "INSERT INTO workspace_members (workspace_id, user_id, role)"
                " VALUES (:ws, :u, 'admin')"
            ),
            {"ws": workspace_id, "u": user_id},
        )
        await session.execute(
            text(
                "INSERT INTO connections "
                "(id, workspace_id, name, host, port, database_name, username,"
                " password_ciphertext, password_nonce, password_key_version)"
                " VALUES (:id, :ws, 'W', 'h', 5432, 'db', 'r', :ct, :nonce, 'v1')"
            ),
            {"id": connection_id, "ws": workspace_id, "ct": b"ct", "nonce": b"n"},
        )
        await session.execute(
            text(
                "INSERT INTO datasets"
                " (id, workspace_id, connection_id, schema_name, table_name, kind)"
                " VALUES (:id, :ws, :conn, 'public', 'orders', 'table')"
            ),
            {"id": dataset_id, "ws": workspace_id, "conn": connection_id},
        )
        await session.commit()


async def _cleanup(workspace_id: uuid.UUID, user_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM datasets WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM connections WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM workspace_members WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM users WHERE id = :id"),
            {"id": user_id},
        )
        await session.commit()


async def _read_dataset(
    workspace_id: uuid.UUID, dataset_id: uuid.UUID
) -> dict[str, Any]:
    async with metadata_session() as session:
        row = await session.execute(
            text(
                "SELECT configurator_state, semantic_layer, quality_score,"
                " starter_questions, latest_data_date, latest_data_date_computed_at"
                " FROM datasets WHERE id = :id AND workspace_id = :ws"
            ),
            {"id": dataset_id, "ws": workspace_id},
        )
        return dict(row.mappings().one())


def _make_controller(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    client: SupportsConfiguratorInvoke,
    events: list[TypedSSEEvent],
    answer_queue: asyncio.Queue[str],
    *,
    pool: ValidatingStubPool | None = None,
    max_turns: int = 30,
    model_retry_base_delay_seconds: float = 0.0,
) -> ConfiguratorLoopController:
    async def sink(event: TypedSSEEvent) -> None:
        events.append(event)

    return ConfiguratorLoopController(
        workspace_id=workspace_id,
        dataset_id=dataset_id,
        client=client,
        customer_pool=pool or ValidatingStubPool(),
        event_sink=sink,
        answer_queue=answer_queue,
        max_turns=max_turns,
        model_retry_base_delay_seconds=model_retry_base_delay_seconds,
    )


# ── Cycle 1 — tracer bullet ───────────────────────────────────────────────────


def test_provenance_contract_validates_real_metric_evidence_before_ready() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, connection_id, dataset_id)
        try:
            events: list[TypedSSEEvent] = []
            controller = _make_controller(
                workspace_id,
                dataset_id,
                FakeConfiguratorClient([_finalize(_provenance_ready_layer())]),
                events,
                asyncio.Queue(),
                pool=ValidatingStubPool(
                    {
                        "AS formula_value": QueryResult(
                            rows=[
                                {
                                    "formula_value": "0.25",
                                    "reference_value": "0.25",
                                    "evaluated_row_count": 40,
                                }
                            ]
                        )
                    }
                ),
            )

            await controller.run()

            db = await _read_dataset(workspace_id, dataset_id)
            assert db["configurator_state"] == "ready"
            assert db["semantic_layer"]["semantic_validation"]["status"] == "ready"
            assert events[-1].event == SSEEvent.DONE
        finally:
            await _cleanup(workspace_id, user_id)

    run_test(scenario())


def test_finalize_without_named_metrics_marks_dataset_ready() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, connection_id, dataset_id)
        try:
            events: list[TypedSSEEvent] = []
            layer = _provenance_ready_layer()
            layer["metrics"] = []
            pool = ValidatingStubPool(
                {
                    "AS latest_data_date": QueryResult(
                        rows=[{"latest_data_date": "2026-02-12"}]
                    )
                }
            )
            controller = _make_controller(
                workspace_id,
                dataset_id,
                FakeConfiguratorClient([_finalize(layer)]),
                events,
                asyncio.Queue(),
                pool=pool,
            )

            await controller.run()

            db = await _read_dataset(workspace_id, dataset_id)
            assert db["configurator_state"] == "ready"
            assert db["latest_data_date"] == datetime(2026, 2, 12, tzinfo=UTC)
            assert db["latest_data_date_computed_at"] is not None
            assert 'SELECT MAX("reporting_day")' in pool.calls[-1][0]
            assert pool.calls[-1][1] == "refresh_latest_data_date"
            assert db["semantic_layer"]["metrics"] == []
            assert db["semantic_layer"]["semantic_validation"]["status"] == "ready"
            assert all(
                purpose != "validate_representative_metric" for _, purpose in pool.calls
            )
            assert events[-1].event == SSEEvent.DONE
        finally:
            await _cleanup(workspace_id, user_id)

    run_test(scenario())


def test_provenance_contract_stays_clarifying_when_evidence_is_empty() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, connection_id, dataset_id)
        try:
            events: list[TypedSSEEvent] = []
            controller = _make_controller(
                workspace_id,
                dataset_id,
                FakeConfiguratorClient([_finalize(_provenance_ready_layer())]),
                events,
                asyncio.Queue(),
                max_turns=1,
                pool=ValidatingStubPool(metric_evidence=False),
            )

            await controller.run()

            db = await _read_dataset(workspace_id, dataset_id)
            assert db["configurator_state"] == "clarifying"
            validation = db["semantic_layer"]["semantic_validation"]
            assert validation["status"] == "blocked"
            assert any(
                finding["code"] == "representative_metric_not_approved"
                for finding in validation["findings"]
            )
            assert events[-1].event == SSEEvent.ERROR
        finally:
            await _cleanup(workspace_id, user_id)

    run_test(scenario())


def test_finalize_cannot_omit_the_provenance_contract() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, connection_id, dataset_id)
        try:
            events: list[TypedSSEEvent] = []
            missing_contract = TurnResponse(
                text="",
                tool_calls=[
                    ToolCall(
                        tool_use_id="tf-missing-contract",
                        name="finalize_semantic_layer",
                        input={
                            "layer": {"table": {"purpose": "Sales"}},
                            "starter_questions": ["What happened?"],
                            "quality_score": 8,
                        },
                    )
                ],
                stop_reason="tool_use",
            )
            client = FakeConfiguratorClient(
                [missing_contract, _finalize(_provenance_ready_layer())]
            )
            controller = _make_controller(
                workspace_id,
                dataset_id,
                client,
                events,
                asyncio.Queue(),
            )

            await controller.run()

            db = await _read_dataset(workspace_id, dataset_id)
            assert db["configurator_state"] == "ready"
            assert db["semantic_layer"]["table"]["grain"] == "One row per reporting day"
            retry_text = json.dumps(client.calls[1][1])
            assert "FINALIZE_REJECTED" in retry_text
            assert "knowledge_contract_version=1" in retry_text
            assert events[-1].event == SSEEvent.DONE
        finally:
            await _cleanup(workspace_id, user_id)

    run_test(scenario())


def test_json_encoded_finalize_layer_writes_ready_state() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, connection_id, dataset_id)
        try:
            events: list[TypedSSEEvent] = []
            encoded = TurnResponse(
                text="",
                tool_calls=[
                    ToolCall(
                        tool_use_id="tf-json-layer",
                        name="finalize_semantic_layer",
                        input={
                            "layer": json.dumps(_provenance_ready_layer()),
                            "starter_questions": ["What happened last month?"],
                            "quality_score": 8,
                        },
                    )
                ],
                stop_reason="tool_use",
            )
            controller = _make_controller(
                workspace_id,
                dataset_id,
                FakeConfiguratorClient([encoded]),
                events,
                asyncio.Queue(),
            )
            await controller.run()

            db = await _read_dataset(workspace_id, dataset_id)
            assert db["configurator_state"] == "ready"
            assert db["semantic_layer"]["table"]["canonical_timestamp"] == (
                "reporting_day"
            )
            assert events[-1].event == SSEEvent.DONE
        finally:
            await _cleanup(workspace_id, user_id)

    run_test(scenario())


def test_single_clarification_then_finalize_writes_ready_state() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, connection_id, dataset_id)
        try:
            events: list[TypedSSEEvent] = []
            answer_queue: asyncio.Queue[str] = asyncio.Queue()
            answer_queue.put_nowait("One row = one order.")

            client = FakeConfiguratorClient(
                [
                    _clarify("What does one row represent?"),
                    _finalize({"table_purpose": "Sales orders"}, quality=9),
                ]
            )
            controller = _make_controller(
                workspace_id, dataset_id, client, events, answer_queue
            )
            await controller.run()

            db = await _read_dataset(workspace_id, dataset_id)
            assert db["configurator_state"] == "ready"
            assert db["semantic_layer"]["knowledge_contract_version"] == 1
            assert db["semantic_layer"]["semantic_validation"]["status"] == "ready"
            assert db["quality_score"] == 9
            assert db["starter_questions"] == ["What happened last month?"]

            event_types = [e.event for e in events]
            assert SSEEvent.ASK_CLARIFICATION_STARTED in event_types
            assert event_types[-1] == SSEEvent.DONE
        finally:
            await _cleanup(workspace_id, user_id)

    run_test(scenario())


# ── Cycle 2 — 4-turn clarification ───────────────────────────────────────────


def test_four_turn_clarification_then_finalize() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, connection_id, dataset_id)
        try:
            events: list[TypedSSEEvent] = []
            answer_queue: asyncio.Queue[str] = asyncio.Queue()
            for i in range(4):
                answer_queue.put_nowait(f"Answer {i + 1}")

            client = FakeConfiguratorClient(
                [
                    _clarify("Q1?", "t1"),
                    _clarify("Q2?", "t2"),
                    _clarify("Q3?", "t3"),
                    _clarify("Q4?", "t4"),
                    _finalize({"done": True}),
                ]
            )
            controller = _make_controller(
                workspace_id, dataset_id, client, events, answer_queue
            )
            await controller.run()

            db = await _read_dataset(workspace_id, dataset_id)
            assert db["configurator_state"] == "ready"

            clarification_events = [
                e for e in events if e.event == SSEEvent.ASK_CLARIFICATION_STARTED
            ]
            assert len(clarification_events) == 4
            assert events[-1].event == SSEEvent.DONE
        finally:
            await _cleanup(workspace_id, user_id)

    run_test(scenario())


def test_manual_finalize_refuses_additional_clarification_without_blocking() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, connection_id, dataset_id)
        try:
            events: list[TypedSSEEvent] = []
            answer_queue: asyncio.Queue[str] = asyncio.Queue()
            answer_queue.put_nowait(FINALIZE_SIGNAL)

            client = FakeConfiguratorClient(
                [
                    _clarify("Q1?", "t1"),
                    _clarify("Q2 should be refused?", "t2"),
                    _finalize({"forced": True}),
                ]
            )
            controller = _make_controller(
                workspace_id,
                dataset_id,
                client,
                events,
                answer_queue,
            )
            await controller.run()

            db = await _read_dataset(workspace_id, dataset_id)
            assert db["configurator_state"] == "ready"
            assert db["semantic_layer"]["forced"] is True
            assert db["semantic_layer"]["semantic_validation"]["status"] == "ready"

            clarification_events = [
                event
                for event in events
                if event.event == SSEEvent.ASK_CLARIFICATION_STARTED
            ]
            assert len(clarification_events) == 1
        finally:
            await _cleanup(workspace_id, user_id)

    run_test(scenario())


def test_finalize_tool_schema_accepts_the_full_semantic_layer() -> None:
    """OpenAI-compatible gateways strip undeclared object keys.

    Declaring only knowledge_contract_version on `layer` caused Opper to drop
    table/columns/metrics, then the agent asked the admin about that rejection
    in a loop.
    """

    finalize = next(
        tool
        for tool in TOOL_CONFIG["tools"]
        if tool["toolSpec"]["name"] == "finalize_semantic_layer"
    )
    layer_schema = finalize["toolSpec"]["inputSchema"]["json"]["properties"]["layer"]
    assert layer_schema.get("additionalProperties") is True
    declared = set(layer_schema["properties"])
    assert {
        "knowledge_contract_version",
        "table",
        "columns",
        "metrics",
        "glossary",
    } <= declared


def test_stripped_finalize_layer_retries_without_asking_the_admin() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, connection_id, dataset_id)
        try:
            events: list[TypedSSEEvent] = []
            client = FakeConfiguratorClient(
                [
                    _finalize({"knowledge_contract_version": 1}),
                    _clarify(
                        "Define and approve at least one representative metric.",
                        "t-loop",
                    ),
                    _finalize(_provenance_ready_layer()),
                ]
            )
            controller = _make_controller(
                workspace_id, dataset_id, client, events, asyncio.Queue()
            )
            await controller.run()

            db = await _read_dataset(workspace_id, dataset_id)
            assert db["configurator_state"] == "ready"
            assert db["semantic_layer"]["table"]["grain"] == "One row per reporting day"
            assert not any(
                event.event == SSEEvent.ASK_CLARIFICATION_STARTED for event in events
            )
            assert events[-1].event == SSEEvent.DONE
            retry_messages = client.calls[1][1]
            retry_text = json.dumps(retry_messages)
            assert "EMPTY_FINALIZE_LAYER" in retry_text
        finally:
            await _cleanup(workspace_id, user_id)

    run_test(scenario())


def test_retryable_model_timeout_retries_same_turn_without_consuming_answer() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, connection_id, dataset_id)
        try:
            events: list[TypedSSEEvent] = []
            answer_queue: asyncio.Queue[str] = asyncio.Queue()
            answer_queue.put_nowait("Retry should not consume this before Q1.")

            client = TimeoutThenSuccessConfiguratorClient(
                [
                    _clarify("Q1?", "t1"),
                    _finalize({"retried": True}),
                ]
            )
            controller = _make_controller(
                workspace_id,
                dataset_id,
                client,
                events,
                answer_queue,
            )
            await controller.run()

            db = await _read_dataset(workspace_id, dataset_id)
            assert db["configurator_state"] == "ready"
            assert db["semantic_layer"]["retried"] is True
            assert db["semantic_layer"]["semantic_validation"]["status"] == "ready"
            assert events[-1].event == SSEEvent.DONE
            assert len(client.calls) == 3
            assert any(
                event.event == SSEEvent.THINKING_TRACE_ENTRY
                and "retrying the same configuration step"
                in getattr(event.payload, "text", "")
                for event in events
            )
        finally:
            await _cleanup(workspace_id, user_id)

    run_test(scenario())


# ── Cycle 3 — turn cap enforcement ───────────────────────────────────────────


def test_turn_cap_emits_error_and_saves_clarifying_state() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, connection_id, dataset_id)
        try:
            events: list[TypedSSEEvent] = []
            cap = 3
            answer_queue: asyncio.Queue[str] = asyncio.Queue()
            for _ in range(cap):
                answer_queue.put_nowait("any answer")

            client = FakeConfiguratorClient(
                [_clarify("Q?", f"t{i}") for i in range(cap + 1)]
            )
            controller = _make_controller(
                workspace_id,
                dataset_id,
                client,
                events,
                answer_queue,
                max_turns=cap,
            )
            await controller.run()

            db = await _read_dataset(workspace_id, dataset_id)
            assert db["configurator_state"] == "clarifying"

            error_events = [e for e in events if e.event == SSEEvent.ERROR]
            assert len(error_events) == 1
            assert error_events[0].payload.code == "TurnCapReached"  # type: ignore[union-attr]
        finally:
            await _cleanup(workspace_id, user_id)

    run_test(scenario())


# ── Cycle 4 — exception → partial progress ───────────────────────────────────


def test_exception_saves_partial_progress_and_emits_error() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, connection_id, dataset_id)
        try:
            async with metadata_session() as session:
                await session.execute(
                    text(
                        "UPDATE datasets SET semantic_layer = CAST(:layer AS jsonb) "
                        "WHERE id = :id AND workspace_id = :ws"
                    ),
                    {
                        "layer": '{"existing": true}',
                        "id": dataset_id,
                        "ws": workspace_id,
                    },
                )
                await session.commit()

            events: list[TypedSSEEvent] = []
            answer_queue: asyncio.Queue[str] = asyncio.Queue()

            client = RaisingConfiguratorClient(fail_on_turn=1)
            controller = _make_controller(
                workspace_id, dataset_id, client, events, answer_queue
            )

            try:
                await controller.run()
            except RuntimeError:
                pass  # expected — controller re-raises

            db = await _read_dataset(workspace_id, dataset_id)
            assert db["configurator_state"] == "clarifying"
            assert db["semantic_layer"] == {"existing": True}

            error_events = [e for e in events if e.event == SSEEvent.ERROR]
            assert len(error_events) == 1
        finally:
            await _cleanup(workspace_id, user_id)

    run_test(scenario())


# ── Cycle 5 — run_profile_query ───────────────────────────────────────────────


def test_run_profile_query_emits_query_events_and_feeds_result_to_model() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, connection_id, dataset_id)
        try:
            events: list[TypedSSEEvent] = []
            answer_queue: asyncio.Queue[str] = asyncio.Queue()

            profile_sql = "SELECT COUNT(*) FROM orders"
            pool = ValidatingStubPool({profile_sql: QueryResult(rows=[{"count": 42}])})

            client = FakeConfiguratorClient(
                [
                    TurnResponse(
                        text="",
                        tool_calls=[
                            ToolCall(
                                tool_use_id="pq1",
                                name="run_profile_query",
                                input={"sql": profile_sql, "purpose": "row count"},
                            )
                        ],
                        stop_reason="tool_use",
                    ),
                    _finalize({"profiled": True}),
                ]
            )
            controller = _make_controller(
                workspace_id, dataset_id, client, events, answer_queue, pool=pool
            )
            await controller.run()

            db = await _read_dataset(workspace_id, dataset_id)
            assert db["configurator_state"] == "ready"

            qs_events = [e for e in events if e.event == SSEEvent.QUERY_STARTED]
            qc_events = [e for e in events if e.event == SSEEvent.QUERY_COMPLETED]
            trace_events = [
                e for e in events if e.event == SSEEvent.THINKING_TRACE_ENTRY
            ]
            assert len(trace_events) == 1
            assert len(qs_events) == 1
            assert len(qc_events) == 1
            assert len(pool.calls) == 3
            assert profile_sql in pool.calls[0][0]
            assert pool.calls[1][1] == "validate_representative_metric"
            assert pool.calls[2][1] == "refresh_latest_data_date"
        finally:
            await _cleanup(workspace_id, user_id)

    run_test(scenario())


def test_run_profile_query_serializes_datetime_and_decimal_values() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, connection_id, dataset_id)
        try:
            events: list[TypedSSEEvent] = []
            answer_queue: asyncio.Queue[str] = asyncio.Queue()

            profile_sql = "SELECT ordered_at, total_usd FROM orders"
            pool = ValidatingStubPool(
                {
                    profile_sql: QueryResult(
                        rows=[
                            {
                                "ordered_at": datetime(
                                    2026,
                                    5,
                                    1,
                                    12,
                                    0,
                                    tzinfo=UTC,
                                ),
                                "total_usd": Decimal("19.99"),
                            }
                        ]
                    )
                }
            )

            client = FakeConfiguratorClient(
                [
                    TurnResponse(
                        text="",
                        tool_calls=[
                            ToolCall(
                                tool_use_id="pq1",
                                name="run_profile_query",
                                input={"sql": profile_sql, "purpose": "sample values"},
                            )
                        ],
                        stop_reason="tool_use",
                    ),
                    _finalize({"profiled": True}),
                ]
            )
            controller = _make_controller(
                workspace_id, dataset_id, client, events, answer_queue, pool=pool
            )

            await controller.run()

            assert events[-1].event == SSEEvent.DONE
        finally:
            await _cleanup(workspace_id, user_id)

    run_test(scenario())


def test_run_profile_query_recovers_from_invalid_sql_and_continues() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, connection_id, dataset_id)
        try:
            events: list[TypedSSEEvent] = []
            answer_queue: asyncio.Queue[str] = asyncio.Queue()

            invalid_sql = (
                "SELECT tier_text, COUNT(*) AS n FROM orders "
                "GROUP BY tier_text ORDER BY n DESC LIMIT 10 "
                "UNION ALL "
                "SELECT franchise_text, COUNT(*) AS n FROM orders "
                "GROUP BY franchise_text ORDER BY n DESC LIMIT 10"
            )
            valid_sql = "SELECT COUNT(*) AS n FROM orders"
            pool = ValidatingStubPool({valid_sql: QueryResult(rows=[{"n": 42}])})

            client = FakeConfiguratorClient(
                [
                    TurnResponse(
                        text="",
                        tool_calls=[
                            ToolCall(
                                tool_use_id="pq1",
                                name="run_profile_query",
                                input={
                                    "sql": invalid_sql,
                                    "purpose": "top_k_categories",
                                },
                            )
                        ],
                        stop_reason="tool_use",
                    ),
                    TurnResponse(
                        text="",
                        tool_calls=[
                            ToolCall(
                                tool_use_id="pq2",
                                name="run_profile_query",
                                input={
                                    "sql": valid_sql,
                                    "purpose": "row count",
                                },
                            )
                        ],
                        stop_reason="tool_use",
                    ),
                    _finalize({"profiled": True}),
                ]
            )
            controller = _make_controller(
                workspace_id, dataset_id, client, events, answer_queue, pool=pool
            )

            await controller.run()

            db = await _read_dataset(workspace_id, dataset_id)
            assert db["configurator_state"] == "ready"

            event_types = [event.event for event in events]
            assert SSEEvent.QUERY_FAILED in event_types
            assert SSEEvent.QUERY_COMPLETED in event_types
            assert SSEEvent.ERROR not in event_types
            assert event_types[-1] == SSEEvent.DONE
            assert len(pool.calls) == 3
            assert pool.calls[0][0] == valid_sql
            assert pool.calls[1][1] == "validate_representative_metric"
            assert pool.calls[2][1] == "refresh_latest_data_date"

            tool_result = client.calls[1][1][-1]["content"][0]["toolResult"]
            assert "PROFILE_QUERY_ERROR" in tool_result["content"][0]["text"]
        finally:
            await _cleanup(workspace_id, user_id)

    run_test(scenario())


def test_build_configurator_client_uses_fake_client_when_enabled(
    monkeypatch,
) -> None:
    monkeypatch.setenv("ETCHBI_MODEL_FAKE", "1")
    get_settings.cache_clear()

    try:
        client = asyncio.run(build_configurator_client(uuid.uuid4()))

        assert isinstance(client, SmokeFakeConfiguratorClient)
    finally:
        get_settings.cache_clear()


def test_resume_uses_only_public_checkpoint_and_durable_semantic_draft() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, connection_id, dataset_id)
        try:
            events: list[TypedSSEEvent] = []
            answer_queue: asyncio.Queue[str] = asyncio.Queue()
            answer_queue.put_nowait("UTC")
            client = FakeConfiguratorClient([_finalize({"resumed": True})])
            resume_state = PublicConfiguratorState(
                phase="clarifying",
                progress_percent=65,
                next_question_id="timezone",
                decisions={"grain": "order"},
                unresolved_questions=["timezone"],
                draft_semantic_layer={
                    "table": {"name": "orders"},
                    "resume_marker": "durable-draft",
                },
            )

            async def sink(event: TypedSSEEvent) -> None:
                events.append(event)

            controller = ConfiguratorLoopController(
                workspace_id=workspace_id,
                dataset_id=dataset_id,
                client=client,
                customer_pool=ValidatingStubPool(),
                event_sink=sink,
                answer_queue=answer_queue,
                resume_state=resume_state,
                resume_question="Which reporting timezone should be used?",
                resume_answers=(
                    (
                        "What currency are the money columns (`cpa`, `rs`) in?",
                        "USD",
                    ),
                ),
            )
            await controller.run()

            system, messages, _ = client.calls[0]
            blob = str(system) + str(messages)
            assert "durable-draft" in str(system)
            current_request = messages[-1]["content"][0]["text"]
            assert "Resume dataset configuration" in current_request
            assert "draft_semantic_layer" not in current_request
            assert '"grain":"order"' in blob or '"grain": "order"' in blob
            assert "Which reporting timezone should be used?" in blob
            assert "UTC" in blob
            assert "USD" in blob
            assert "confirmed_answers" in blob
            assert "reasoningContent" not in blob
            assert client.context_manifest is not None
            assert client.context_manifest["role"] == "configurator"
        finally:
            await _cleanup(workspace_id, user_id)

    run_test(scenario())


def test_resume_waits_for_pending_answer_before_model() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, connection_id, dataset_id)
        try:
            events: list[TypedSSEEvent] = []
            answer_queue: asyncio.Queue[str] = asyncio.Queue()
            started = asyncio.Event()

            class _Gate(FakeConfiguratorClient):
                async def invoke_turn(self, **kwargs: Any) -> TurnResponse:
                    started.set()
                    return await super().invoke_turn(**kwargs)

            gated = _Gate([_finalize({"resumed": True})])

            async def sink(event: TypedSSEEvent) -> None:
                events.append(event)

            controller = ConfiguratorLoopController(
                workspace_id=workspace_id,
                dataset_id=dataset_id,
                client=gated,
                customer_pool=ValidatingStubPool(),
                event_sink=sink,
                answer_queue=answer_queue,
                resume_state=PublicConfiguratorState(
                    phase="clarifying",
                    progress_percent=65,
                    next_question_id="timezone",
                ),
                resume_question="Which reporting timezone should be used?",
            )
            task = asyncio.create_task(controller.run())
            await asyncio.sleep(0.05)
            assert not started.is_set()
            assert gated.calls == []
            await answer_queue.put("UTC")
            await task
            assert started.is_set()
            assert len(gated.calls) >= 1
        finally:
            await _cleanup(workspace_id, user_id)

    run_test(scenario())


def test_second_clarification_in_one_turn_is_refused() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, connection_id, dataset_id)
        try:
            events: list[TypedSSEEvent] = []
            answer_queue: asyncio.Queue[str] = asyncio.Queue()
            answer_queue.put_nowait("One row per day")
            double_ask = TurnResponse(
                text="",
                tool_calls=[
                    ToolCall(
                        tool_use_id="q1",
                        name="ask_clarification",
                        input={"question": "What is the grain?"},
                    ),
                    ToolCall(
                        tool_use_id="q2",
                        name="ask_clarification",
                        input={"question": "What is the grain, again?"},
                    ),
                ],
                stop_reason="tool_use",
            )
            client = FakeConfiguratorClient([double_ask, _finalize({"done": True})])
            controller = _make_controller(
                workspace_id, dataset_id, client, events, answer_queue
            )
            await controller.run()

            questions = [
                event.payload.model_dump()["question"]
                for event in events
                if event.event == SSEEvent.ASK_CLARIFICATION_STARTED
            ]
            assert questions == ["What is the grain?"]
            second_turn_messages = client.calls[1][1]
            tool_texts = [
                block.get("toolResult", {}).get("content", [{}])[0].get("text", "")
                for message in second_turn_messages
                if message["role"] == "user"
                for block in message["content"]
                if "toolResult" in block
            ]
            assert any(
                "ASK_CLARIFICATION_ALREADY_PENDING" in text for text in tool_texts
            )
        finally:
            await _cleanup(workspace_id, user_id)

    run_test(scenario())


def test_repeat_clarification_detects_restated_currency_question() -> None:
    prior = "What currency are the money columns (`cpa`, `rs`, `sls`, `adj`) in?"
    again = (
        "The earnings columns (rs, sls, adj, cpa) hold values like 1415.49 "
        "— what currency are they in?"
    )
    assert is_repeat_clarification(again, prior)


def test_repeat_clarification_allows_a_new_topic() -> None:
    prior = "What currency are the money columns (`cpa`, `rs`) in?"
    grain = (
        "Grain check: I read one row as daily performance for one site "
        "and operator. Correct?"
    )
    assert not is_repeat_clarification(grain, prior)


def test_restated_clarification_is_refused_without_asking_again() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, connection_id, dataset_id)
        try:
            events: list[TypedSSEEvent] = []
            client = FakeConfiguratorClient(
                [
                    _clarify(
                        "The earnings columns rs, sls, adj, cpa — what "
                        "currency are they in?"
                    ),
                    _finalize({"done": True}),
                ]
            )
            controller = ConfiguratorLoopController(
                workspace_id=workspace_id,
                dataset_id=dataset_id,
                client=client,
                customer_pool=ValidatingStubPool(),
                event_sink=events.append,
                answer_queue=asyncio.Queue(),
                resume_answers=(
                    (
                        "What currency are the money columns "
                        "(`cpa`, `rs`, `sls`, `adj`) in?",
                        "USD",
                    ),
                ),
            )
            await controller.run()

            assert not any(
                event.event == SSEEvent.ASK_CLARIFICATION_STARTED for event in events
            )
            retry_text = json.dumps(client.calls[1][1])
            assert "ALREADY_ANSWERED" in retry_text
            assert "USD" in retry_text
        finally:
            await _cleanup(workspace_id, user_id)

    run_test(scenario())


def test_enough_confirmed_answers_force_finalize_instead_of_another_question() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, connection_id, dataset_id)
        try:
            events: list[TypedSSEEvent] = []
            client = FakeConfiguratorClient(
                [
                    _clarify("One more thing about region codes?"),
                    _finalize({"done": True}),
                ]
            )
            controller = ConfiguratorLoopController(
                workspace_id=workspace_id,
                dataset_id=dataset_id,
                client=client,
                customer_pool=ValidatingStubPool(),
                event_sink=events.append,
                answer_queue=asyncio.Queue(),
                resume_answers=tuple((f"Q{index}?", f"A{index}") for index in range(8)),
            )
            await controller.run()

            assert client.calls[0][2] == FINALIZE_SEMANTIC_LAYER
            assert not any(
                event.event == SSEEvent.ASK_CLARIFICATION_STARTED for event in events
            )
            db = await _read_dataset(workspace_id, dataset_id)
            assert db["configurator_state"] == "ready"
        finally:
            await _cleanup(workspace_id, user_id)

    run_test(scenario())


def test_finish_now_keeps_finalize_purpose_after_a_profile_query() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, connection_id, dataset_id)
        try:
            events: list[TypedSSEEvent] = []
            answer_queue: asyncio.Queue[str] = asyncio.Queue()
            answer_queue.put_nowait(FINALIZE_SIGNAL)
            profile_turn = TurnResponse(
                text="",
                tool_calls=[
                    ToolCall(
                        tool_use_id="p1",
                        name="run_profile_query",
                        input={"sql": "SELECT 1 AS n", "purpose": "column_stats"},
                    )
                ],
                stop_reason="tool_use",
            )
            client = FakeConfiguratorClient(
                [
                    _clarify("What is the grain?"),
                    profile_turn,
                    _finalize({"done": True}),
                ]
            )
            controller = _make_controller(
                workspace_id, dataset_id, client, events, answer_queue
            )
            await controller.run()

            assert client.calls[1][2] == FINALIZE_SEMANTIC_LAYER
            db = await _read_dataset(workspace_id, dataset_id)
            assert db["configurator_state"] == "ready"
        finally:
            await _cleanup(workspace_id, user_id)

    run_test(scenario())


def test_fake_model_configurator_records_without_conversation_fk(monkeypatch) -> None:
    captured: dict[str, Any] = {}
    configurator_session_id = uuid.uuid4()

    async def fake_record_fake_llm_call(**kwargs: Any) -> None:
        captured.update(kwargs)

    monkeypatch.setattr(
        "backend.agents.configurator.record_fake_llm_call",
        fake_record_fake_llm_call,
    )

    client = SmokeFakeConfiguratorClient(
        uuid.uuid4(),
        configurator_session_id=configurator_session_id,
    )

    run_test(
        client.invoke_turn(
            system=[{"text": "fake system"}],
            messages=[{"role": "user", "content": [{"text": "Begin configuration."}]}],
            purpose="clarification_turn",
            conversation_id=str(uuid.uuid4()),
        )
    )

    assert captured["conversation_id"] is None
    assert captured["configurator_session_id"] == configurator_session_id


def test_fake_model_configurator_client_profiles_then_finalizes() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, connection_id, dataset_id)
        try:
            events: list[TypedSSEEvent] = []
            answer_queue: asyncio.Queue[str] = asyncio.Queue()
            pool = ValidatingStubPool(
                {"SELECT 1 AS smoke_test_ok": QueryResult(rows=[{"smoke_test_ok": 1}])}
            )

            controller = _make_controller(
                workspace_id,
                dataset_id,
                SmokeFakeConfiguratorClient(workspace_id),
                events,
                answer_queue,
                pool=pool,
            )

            await controller.run()

            db = await _read_dataset(workspace_id, dataset_id)
            assert db["configurator_state"] == "ready"
            assert db["quality_score"] == 8
            assert db["starter_questions"] == ["How many sample orders do we have?"]
            assert any(event.event == SSEEvent.QUERY_STARTED for event in events)
            assert any(event.event == SSEEvent.QUERY_COMPLETED for event in events)
            assert any(event.event == SSEEvent.DONE for event in events)
        finally:
            await _cleanup(workspace_id, user_id)

    run_test(scenario())


def test_raw_content_thinking_blocks_are_not_echoed() -> None:
    """Provider reasoning blocks must not be replayed into later turns."""
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, connection_id, dataset_id)
        try:
            events: list[TypedSSEEvent] = []
            answer_queue: asyncio.Queue[str] = asyncio.Queue()
            answer_queue.put_nowait("My answer.")

            thinking_block = {
                "reasoningContent": {
                    "reasoningText": {
                        "text": "I should ask about the primary key.",
                        "signature": "fake-sig-abc123",
                    }
                }
            }
            tool_use_block = {
                "toolUse": {
                    "toolUseId": "tc-thinking-1",
                    "name": "ask_clarification",
                    "input": {"question": "What is the primary key?"},
                }
            }
            turn1 = TurnResponse(
                text="",
                tool_calls=[
                    ToolCall(
                        tool_use_id="tc-thinking-1",
                        name="ask_clarification",
                        input={"question": "What is the primary key?"},
                    )
                ],
                stop_reason="tool_use",
                raw_content=[thinking_block, tool_use_block],
            )

            client = FakeConfiguratorClient(
                [
                    turn1,
                    _finalize({"done": True}),
                ]
            )
            controller = _make_controller(
                workspace_id, dataset_id, client, events, answer_queue
            )
            await controller.run()

            # The messages list is mutable; both calls[0] and calls[1] reference
            # the same object (final state).  All assistant turns are present.
            # The first assistant turn must carry the raw_content thinking blocks.
            assert len(client.calls) >= 2
            _, all_messages, _ = client.calls[1]
            assistant_turns = [m for m in all_messages if m["role"] == "assistant"]
            assert assistant_turns, "No assistant turn in messages"

            # Collect every block across all assistant turns.
            all_assistant_blocks = [
                block for turn in assistant_turns for block in turn["content"]
            ]
            assert thinking_block not in all_assistant_blocks, (
                "reasoningContent must not be echoed into subsequent turns"
            )
            assert tool_use_block in all_assistant_blocks
        finally:
            await _cleanup(workspace_id, user_id)

    run_test(scenario())
