"""Unit and transport tests for CallTiming and tool_metadata_for."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from backend.agents.call_timing import (
    CallTiming,
    tool_metadata_for,
)
from backend.agents.opper_client import (
    OpperChatClient,
)
from backend.agents.tests.doubles import SAMPLE_TOOL_CONFIG as TOOL_CONFIG
from backend.shared.config import get_settings


def _opper_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ETCHBI_LLM_PROVIDER", "opper")
    monkeypatch.setenv("OPPER_API_KEY", "op_test_key")
    monkeypatch.setenv("OPPER_PROJECT_ID", "11111111-1111-1111-1111-111111111111")
    monkeypatch.delenv("ETCHBI_BEDROCK_FAKE", raising=False)
    get_settings.cache_clear()


def test_call_timing_recorder_with_fake_clock() -> None:
    current_time = 100.0

    def fake_clock() -> float:
        return current_time

    timing = CallTiming(clock=fake_clock)
    assert timing.attempts == 0
    assert timing.first_byte_ms is None

    timing.start_attempt()
    assert timing.attempts == 1

    current_time = 100.050  # +50ms
    timing.mark_byte()
    assert timing.first_byte_ms == 50

    # Idempotence: later mark_byte ignored
    current_time = 100.080
    timing.mark_byte()
    assert timing.first_byte_ms == 50

    current_time = 100.100  # +100ms
    timing.mark_reasoning()
    assert timing.first_reasoning_ms == 100

    current_time = 100.250  # +250ms
    timing.mark_content()
    assert timing.first_content_ms == 250

    current_time = 100.500  # +500ms
    timing.mark_end()
    assert timing.stream_end_ms == 500

    timing.set_reasoning_tokens(35)
    assert timing.reasoning_token_count == 35

    assert timing.as_record() == {
        "first_byte_ms": 50,
        "first_reasoning_ms": 100,
        "first_content_ms": 250,
        "stream_end_ms": 500,
    }

    # start_attempt resets marks
    current_time = 200.0
    timing.start_attempt()
    assert timing.attempts == 2
    assert timing.first_byte_ms is None
    assert timing.first_reasoning_ms is None
    assert timing.first_content_ms is None
    assert timing.stream_end_ms is None
    assert timing.reasoning_token_count is None

    current_time = 200.030
    timing.mark_byte()
    assert timing.first_byte_ms == 30


def test_tool_metadata_projection() -> None:
    # Non-planner tool
    sql_meta = tool_metadata_for("call-1", "run_sql", {"sql": "SELECT 1"})
    assert sql_meta == {"tool_use_id": "call-1", "name": "run_sql"}

    # Planner tool with full scope
    planner_args = {
        "goal": "Build revenue report for CEO",  # should be dropped
        "fields": [
            {
                "name": "metrics",
                "source": "specified",
                "value": "revenue, margins",  # should be dropped
                "high_risk": False,
            },
            {
                "name": "population",
                "source": "inferred",
                "value": "active accounts",  # should be dropped
                "high_risk": True,
            },
            {
                "name": "time",
                "source": "guessed",  # bad source -> should be 'invalid'
                "value": "2026-Q1",
            },
            {
                "name": "unknown_field",  # not in VALID_FIELD_NAMES -> dropped
                "source": "specified",
                "value": "foo",
            },
        ],
        "tiles": [
            {
                "title": "Revenue by Region",  # dropped
                "question": "What was regional revenue?",  # dropped
                "widget_type": "ranked_breakdown",
                "section": "Overview",
            },
            {
                "title": "Gross Margins",
                "question": "How did margins evolve?",
                "widget_type": "time_trend",
                "section": "Trends",
            },
        ],
        "contradictory": True,
        "stylistic_ambiguity": False,
        "brief_already_confirmed": True,
    }

    meta = tool_metadata_for("prop-1", "propose_report", planner_args)
    assert meta["tool_use_id"] == "prop-1"
    assert meta["name"] == "propose_report"
    assert "goal" not in meta
    assert "contradictory" not in meta
    assert meta["stylistic_ambiguity"] is False
    assert "brief_already_confirmed" not in meta
    assert meta["tile_count"] == 2
    assert meta["fields"] == [
        {"name": "metrics", "source": "specified"},
        {"name": "population", "source": "inferred"},
        {"name": "time", "source": "invalid"},
    ]

    # Malformed arguments survive without raising
    assert tool_metadata_for("prop-2", "propose_report", "not a json string") == {
        "tool_use_id": "prop-2",
        "name": "propose_report",
        "unreadable": True,
    }
    assert tool_metadata_for("prop-3", "propose_report", None) == {
        "tool_use_id": "prop-3",
        "name": "propose_report",
        "unreadable": True,
    }
    assert tool_metadata_for("prop-4", "propose_report", {"fields": "not-a-list"}) == {
        "tool_use_id": "prop-4",
        "name": "propose_report",
        "unreadable": True,
    }


def test_mock_transport_sse_timing_and_reasoning_tokens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _opper_env(monkeypatch)

    def handler(request: httpx.Request) -> httpx.Response:
        sse_lines = [
            b'data: {"choices":[{"delta":{"reasoning_content":"plan steps"}}]}\n\n',
            b'data: {"choices":[{"delta":{"content":"Hello"}}]}\n\n',
            (
                b'data: {"choices":[{"finish_reason":"stop"}],'
                b'"usage":{"prompt_tokens":10,"completion_tokens":5,'
                b'"completion_tokens_details":{"reasoning_tokens":42}}}\n\n'
            ),
            b"data: [DONE]\n\n",
        ]
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=b"".join(sse_lines),
        )

    async def scenario() -> None:
        client = OpperChatClient(transport=httpx.MockTransport(handler))
        timing = CallTiming()
        completion = await client.complete(
            system=[{"text": "probe"}],
            messages=[{"role": "user", "content": [{"text": "hi"}]}],
            tool_config=TOOL_CONFIG,
            reasoning_effort="high",
            session_id="s1",
            timing=timing,
        )
        assert completion.text == "Hello"
        assert timing.attempts == 1
        assert timing.first_byte_ms is not None
        assert timing.first_reasoning_ms is not None
        assert timing.first_content_ms is not None
        assert timing.stream_end_ms is not None
        assert (
            timing.first_byte_ms
            <= timing.first_reasoning_ms
            <= timing.first_content_ms
            <= timing.stream_end_ms
        )
        assert timing.reasoning_token_count == 42

    try:
        asyncio.run(scenario())
    finally:
        get_settings.cache_clear()


def test_mock_transport_retry_records_last_attempt_marks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _opper_env(monkeypatch)
    attempt_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempt_count
        attempt_count += 1
        if attempt_count == 1:
            return httpx.Response(503, content=b"temporarily unavailable")
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=(
                b'data: {"choices":[{"delta":{"content":"recovered"}}],'
                b'"finish_reason":"stop"}\n\n'
                b"data: [DONE]\n\n"
            ),
        )

    async def scenario() -> None:
        client = OpperChatClient(
            transport=httpx.MockTransport(handler),
            sleep=lambda _: asyncio.sleep(0),
        )
        timing = CallTiming()
        completion = await client.complete(
            system=[{"text": "probe"}],
            messages=[{"role": "user", "content": [{"text": "hi"}]}],
            tool_config=TOOL_CONFIG,
            reasoning_effort="medium",
            session_id="s1",
            timing=timing,
        )
        assert completion.text == "recovered"
        assert timing.attempts == 2
        assert timing.first_byte_ms is not None
        assert timing.first_content_ms is not None
        assert timing.stream_end_ms is not None

    try:
        asyncio.run(scenario())
    finally:
        get_settings.cache_clear()


def test_planner_scope_metadata_preserves_presence() -> None:
    absent = tool_metadata_for("p", "propose_report", {})
    assert not (
        {
            "has_scope",
            "scope_default_range",
            "tile_scope_overrides",
            "stylistic_ambiguity",
        }
        & absent.keys()
    )
    present = tool_metadata_for(
        "p",
        "propose_report",
        {
            "scope": {"time_range": {"start": "2026-08-01"}},
            "tiles": [{"time_range": {}}, {"filters": []}, {"title": "Secret title"}],
            "stylistic_ambiguity": False,
        },
    )
    assert present["has_scope"] is True
    assert present["scope_default_range"] is True
    assert present["tile_scope_overrides"] == 0
    assert present["stylistic_ambiguity"] is False
