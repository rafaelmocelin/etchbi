from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

import httpx
import pytest

from backend.agents.configurator import build_configurator_client
from backend.agents.model_client import FakeInsightClient, build_insight_client
from backend.agents.openai_compat_client import CompatCompletion, CompatInsightClient
from backend.agents.opper_client import (
    OPPER_CHAT_URL,
    OpperChatClient,
    OpperConfiguratorClient,
    OpperInsightClient,
)
from backend.agents.runtime import (
    FUNCTION_NAMES,
    PUBLIC_MODEL_ERROR,
    AgentRole,
    llm_backend,
    parse_retry_after,
    retry_delay_seconds,
    strip_reasoning_blocks,
)
from backend.agents.tests.doubles import SAMPLE_TOOL_CONFIG as TOOL_CONFIG
from backend.observability.cost_tracker import OPPER_GLM_53_FLASH_MODEL_ID
from backend.shared.config import get_settings
from backend.shared.errors import ModelRateLimitError, ModelTransientError


def _opper_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ETCHBI_MODEL_FAKE", "0")
    monkeypatch.setenv("ETCHBI_LLM_PROVIDER", "opper")
    monkeypatch.setenv("OPPER_API_KEY", "op_test_key")
    monkeypatch.setenv("OPPER_PROJECT_ID", "11111111-1111-1111-1111-111111111111")
    monkeypatch.setenv("ETCHBI_OPPER_MODEL_ID", OPPER_GLM_53_FLASH_MODEL_ID)
    monkeypatch.setenv("ETCHBI_OPPER_FAST_MODEL_ID", OPPER_GLM_53_FLASH_MODEL_ID)
    get_settings.cache_clear()


def _sse(*events: dict[str, Any] | str) -> bytes:
    parts: list[str] = []
    for event in events:
        if event == "[DONE]":
            parts.append("data: [DONE]\n\n")
        else:
            parts.append(f"data: {json.dumps(event)}\n\n")
    return "".join(parts).encode()


def _pong_stream(*, extra: dict[str, Any] | None = None) -> bytes:
    chunk: dict[str, Any] = {
        "choices": [
            {
                "delta": {"content": "pong", "reasoning_content": "hidden"},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 4, "completion_tokens": 1, "total_tokens": 5},
        "cost": 0.0001,
        "meta": {"trace_uuid": "trace-1", "guards": [{"code": "ok"}]},
        "model": OPPER_GLM_53_FLASH_MODEL_ID,
    }
    if extra:
        chunk.update(extra)
    return _sse(chunk, "[DONE]")


def test_parse_retry_after_clamps() -> None:
    assert parse_retry_after(None) is None
    assert parse_retry_after("2") == 2.0
    assert parse_retry_after("45") == 30.0
    assert parse_retry_after("later") is None


def test_cancelled_insight_call_is_recorded(monkeypatch: pytest.MonkeyPatch) -> None:
    started = asyncio.Event()
    recorded: list[dict[str, Any]] = []

    class HangingChat:
        model_id = "test/model"

        async def complete(self, **kwargs: Any) -> CompatCompletion:
            timing = kwargs.get("timing")
            if timing is not None:
                timing.mark_byte()
            started.set()
            await asyncio.Event().wait()
            raise AssertionError("The hanging call should have been cancelled")

    async def record(**kwargs: Any) -> None:
        recorded.append(kwargs)

    async def scenario() -> None:
        client = CompatInsightClient(uuid.uuid4(), chat=HangingChat())
        monkeypatch.setattr(client, "_record", record)
        task = asyncio.create_task(
            client.invoke_turn(system=[], messages=[], purpose="build_dashboard_tile")
        )
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    assert len(recorded) == 1
    assert recorded[0]["error_code"] == "CancelledError"
    assert recorded[0]["reasoning_effort"] == "low"
    assert recorded[0]["timing"]["first_byte_ms"] is not None
    assert recorded[0]["timing"]["stream_end_ms"] is None


def test_retry_delay_respects_retry_after() -> None:
    assert retry_delay_seconds(0, retry_after=1.5) == 1.5


def test_strip_reasoning_blocks() -> None:
    cleaned = strip_reasoning_blocks(
        [
            {"reasoningContent": {"reasoningText": {"text": "plan"}}},
            {"text": "ask"},
            {"toolUse": {"name": "ask_clarification"}},
        ]
    )
    assert cleaned == [
        {"text": "ask"},
        {"toolUse": {"name": "ask_clarification"}},
    ]


def test_llm_backend_fake_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ETCHBI_MODEL_FAKE", "1")
    monkeypatch.setenv("ETCHBI_LLM_PROVIDER", "opper")
    monkeypatch.setenv("OPPER_API_KEY", "live-secret")
    get_settings.cache_clear()
    try:
        assert llm_backend() == "fake"
        assert isinstance(
            asyncio.run(build_insight_client(uuid.uuid4())), FakeInsightClient
        )
    finally:
        get_settings.cache_clear()


def test_stream_text_deltas_arrive_before_complete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _opper_env(monkeypatch)
    deltas: list[str] = []
    complete_after_first: list[bool] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == OPPER_CHAT_URL
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_sse(
                {"choices": [{"delta": {"content": "Hel"}}]},
                {
                    "choices": [
                        {
                            "delta": {"content": "lo", "reasoning_content": "secret"},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 2},
                },
                "[DONE]",
            ),
        )

    async def on_delta(text: str) -> None:
        deltas.append(text)
        complete_after_first.append(False)

    async def scenario() -> None:
        client = OpperChatClient(transport=httpx.MockTransport(handler))
        completion = await client.complete(
            system=[{"text": "probe"}],
            messages=[{"role": "user", "content": [{"text": "hi"}]}],
            tool_config=None,
            reasoning_effort="none",
            session_id="s1",
            on_text_delta=on_delta,
        )
        complete_after_first.append(True)
        assert deltas == ["Hel", "lo"]
        assert complete_after_first[0] is False
        assert completion.text == "Hello"
        assert completion.reasoning == ""

    try:
        asyncio.run(scenario())
    finally:
        get_settings.cache_clear()


def test_stream_discards_reasoning_and_records_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _opper_env(monkeypatch)
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["name"] = request.headers.get("x-opper-name")
        captured["parent"] = request.headers.get("x-opper-parent-span-id")
        captured["tags"] = request.headers.get("x-opper-tags")
        captured["idempotency"] = request.headers.get("idempotency-key")
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_pong_stream(),
        )

    async def scenario() -> None:
        client = OpperChatClient(
            transport=httpx.MockTransport(handler), role=AgentRole.INSIGHT
        )
        completion = await client.complete(
            system=[{"text": "probe"}],
            messages=[{"role": "user", "content": [{"text": "hi"}]}],
            tool_config=TOOL_CONFIG,
            reasoning_effort="none",
            session_id="s1",
            function_name="etchbi.insight",
            parent_span_id="turn-99",
            tags={"workspace": str(uuid.uuid4()), "purpose": "answer-question"},
        )
        assert captured["name"] == "etchbi.insight"
        assert captured["parent"] == "turn-99"
        assert "role:insight" in captured["tags"]
        assert completion.reasoning == ""
        assert completion.text == "pong"
        assert completion.trace_uuid == "trace-1"
        assert completion.cost_usd is not None
        assert completion.resolved_model == OPPER_GLM_53_FLASH_MODEL_ID
        assert completion.guards == ({"code": "ok"},)

    try:
        asyncio.run(scenario())
    finally:
        get_settings.cache_clear()


def test_retry_reuses_idempotency_key_and_retry_after(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _opper_env(monkeypatch)
    keys: list[str] = []
    slept: list[float] = []
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        keys.append(request.headers.get("idempotency-key") or "")
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(
                429,
                headers={"Retry-After": "2", "content-type": "application/json"},
                json={"error": "rate"},
            )
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_pong_stream(),
        )

    async def fake_sleep(seconds: float) -> None:
        slept.append(seconds)

    async def scenario() -> None:
        client = OpperChatClient(
            transport=httpx.MockTransport(handler),
            sleep=fake_sleep,
            rng=__import__("random").Random(0),
        )
        completion = await client.complete(
            system=[{"text": "probe"}],
            messages=[{"role": "user", "content": [{"text": "hi"}]}],
            tool_config=None,
            reasoning_effort="none",
            session_id="s1",
            idempotency_key="fixed-key",
        )
        assert completion.text == "pong"
        assert keys == ["fixed-key", "fixed-key"]
        assert slept == [2.0]

    try:
        asyncio.run(scenario())
    finally:
        get_settings.cache_clear()


def test_retryable_5xx_then_success(monkeypatch: pytest.MonkeyPatch) -> None:
    _opper_env(monkeypatch)
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        del request
        calls["n"] += 1
        if calls["n"] < 3:
            return httpx.Response(503, json={"error": "unavailable"})
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_pong_stream(),
        )

    async def fake_sleep(_seconds: float) -> None:
        return None

    async def scenario() -> None:
        client = OpperChatClient(
            transport=httpx.MockTransport(handler), sleep=fake_sleep
        )
        completion = await client.complete(
            system=[{"text": "probe"}],
            messages=[{"role": "user", "content": [{"text": "hi"}]}],
            tool_config=None,
            reasoning_effort="none",
            session_id="s1",
        )
        assert completion.text == "pong"
        assert calls["n"] == 3

    try:
        asyncio.run(scenario())
    finally:
        get_settings.cache_clear()


def test_timeout_becomes_model_transient(monkeypatch: pytest.MonkeyPatch) -> None:
    _opper_env(monkeypatch)

    def handler(request: httpx.Request) -> httpx.Response:
        del request
        raise httpx.TimeoutException("timed out")

    async def fake_sleep(_seconds: float) -> None:
        return None

    async def scenario() -> None:
        client = OpperChatClient(
            transport=httpx.MockTransport(handler), sleep=fake_sleep
        )
        with pytest.raises(ModelTransientError) as exc:
            await client.complete(
                system=[{"text": "probe"}],
                messages=[{"role": "user", "content": [{"text": "hi"}]}],
                tool_config=None,
                reasoning_effort="none",
                session_id="s1",
            )
        assert "EtchBI" in exc.value.user_message()
        assert "Opper" not in exc.value.user_message()

    try:
        asyncio.run(scenario())
    finally:
        get_settings.cache_clear()


def test_malformed_sse_is_transient(monkeypatch: pytest.MonkeyPatch) -> None:
    _opper_env(monkeypatch)

    def handler(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=b"data: {not-json}\n\n",
        )

    async def scenario() -> None:
        client = OpperChatClient(transport=httpx.MockTransport(handler))
        with pytest.raises(ModelTransientError, match="malformed"):
            await client.complete(
                system=[{"text": "probe"}],
                messages=[{"role": "user", "content": [{"text": "hi"}]}],
                tool_config=None,
                reasoning_effort="none",
                session_id="s1",
            )

    try:
        asyncio.run(scenario())
    finally:
        get_settings.cache_clear()


def test_429_is_rate_limit_after_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    _opper_env(monkeypatch)

    def handler(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(429, headers={"Retry-After": "0"}, json={"error": "rate"})

    async def fake_sleep(_seconds: float) -> None:
        return None

    async def scenario() -> None:
        client = OpperChatClient(
            transport=httpx.MockTransport(handler), sleep=fake_sleep
        )
        with pytest.raises(ModelRateLimitError):
            await client.complete(
                system=[{"text": "probe"}],
                messages=[{"role": "user", "content": [{"text": "hi"}]}],
                tool_config=None,
                reasoning_effort="none",
                session_id="s1",
            )

    try:
        asyncio.run(scenario())
    finally:
        get_settings.cache_clear()


def test_factory_inventory_is_glm_flash(monkeypatch: pytest.MonkeyPatch) -> None:
    _opper_env(monkeypatch)
    get_settings.cache_clear()
    workspace_id = uuid.uuid4()
    try:
        clients = [
            asyncio.run(build_insight_client(workspace_id)),
            asyncio.run(build_configurator_client(workspace_id)),
        ]

        def _client_model(client: Any) -> str:
            if hasattr(client, "model_id"):
                return str(client.model_id)
            return str(client._chat.model_id)

        assert all(
            _client_model(client) == OPPER_GLM_53_FLASH_MODEL_ID for client in clients
        )
        assert isinstance(clients[0], OpperInsightClient)
        assert isinstance(clients[1], OpperConfiguratorClient)
        assert set(FUNCTION_NAMES.values()) == {
            "etchbi.insight",
            "etchbi.configurator",
        }
        assert "Bedrock" not in PUBLIC_MODEL_ERROR
        assert "Opper" not in PUBLIC_MODEL_ERROR
        assert PUBLIC_MODEL_ERROR.startswith("EtchBI")
    finally:
        get_settings.cache_clear()
