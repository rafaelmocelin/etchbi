"""OpenAI-compatible HTTP client: presets, auth, strictness, cost, retries.

Every request goes through httpx.MockTransport. No network.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from dataclasses import replace
from decimal import Decimal
from typing import Any

import httpx
import pytest

from backend.agents.chat_clients import build_chat_client_for
from backend.agents.model_config import ModelConfig
from backend.agents.openai_compat_client import (
    openai_messages_from_converse,
    openai_tools_from_converse,
    strict_tool_schema,
)
from backend.agents.openai_http_client import AuthStyle, OpenAICompatHttpClient
from backend.agents.opper_client import OPPER_CHAT_URL, OpperChatClient
from backend.agents.runtime import AgentRole
from backend.agents.tests.doubles import SAMPLE_TOOL_CONFIG as OPPER_TOOL_CONFIG
from backend.shared.config import get_settings
from backend.shared.errors import ModelConfigurationError, ModelRequestRejected

MODEL = "vendor/chat-model"
SYSTEM: list[dict[str, Any]] = [{"text": "probe"}]
MESSAGES: list[dict[str, Any]] = [{"role": "user", "content": [{"text": "hi"}]}]

# One tool with an optional field, so strict and non-strict schemas differ.
LOOKUP_TOOL_CONFIG: dict[str, Any] = {
    "tools": [
        {
            "toolSpec": {
                "name": "lookup",
                "description": "Find a city.",
                "inputSchema": {
                    "json": {
                        "type": "object",
                        "properties": {
                            "city": {"type": "string"},
                            "limit": {"type": "integer"},
                        },
                        "required": ["city"],
                    }
                },
            }
        }
    ]
}

TEXT_EVENTS = (
    {"choices": [{"delta": {"content": "pong"}, "finish_reason": "stop"}]},
    {"choices": [], "usage": {"prompt_tokens": 4, "completion_tokens": 1}},
)


def _sse(*events: Any) -> bytes:
    lines = [f"data: {json.dumps(event)}\n\n".encode() for event in events]
    return b"".join(lines) + b"data: [DONE]\n\n"


def _ok(*events: Any) -> httpx.Response:
    return httpx.Response(
        200,
        headers={"content-type": "text/event-stream"},
        content=_sse(*events),
    )


class _Recorder:
    """Captures every request and answers with the scripted responses in turn."""

    def __init__(self, *responses: httpx.Response) -> None:
        self._responses = list(responses)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if len(self._responses) > 1:
            return self._responses.pop(0)
        return self._responses[0]

    def body(self, index: int = -1) -> dict[str, Any]:
        return json.loads(self.requests[index].content.decode())

    def header(self, name: str, index: int = -1) -> str | None:
        return self.requests[index].headers.get(name)


async def _no_sleep(_seconds: float) -> None:
    return None


@pytest.fixture
def opper_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("ETCHBI_MODEL_FAKE", "0")
    monkeypatch.setenv("ETCHBI_LLM_PROVIDER", "opper")
    monkeypatch.setenv("OPPER_API_KEY", "op_test_key")
    monkeypatch.setenv("OPPER_PROJECT_ID", "11111111-1111-1111-1111-111111111111")
    monkeypatch.setenv("ETCHBI_OPPER_MODEL_ID", "openai/opper-model")
    monkeypatch.setenv("ETCHBI_OPPER_REASONING_EFFORT", "high")
    get_settings.cache_clear()
    try:
        yield
    finally:
        get_settings.cache_clear()


def _generic(
    transport: httpx.MockTransport,
    *,
    url: str = "https://api.example.test/v1/chat/completions",
    api_key: str | None = "key-123",
    auth_style: AuthStyle = "bearer",
    strict_tools: bool = True,
    extra_body: dict[str, Any] | None = None,
    max_tokens: int = 2048,
    sleep: Any = _no_sleep,
) -> OpenAICompatHttpClient:
    return OpenAICompatHttpClient(
        model_id=MODEL,
        url=url,
        max_tokens=max_tokens,
        api_key=api_key,
        auth_style=auth_style,
        strict_tools=strict_tools,
        extra_body=extra_body,
        transport=transport,
        sleep=sleep,
    )


def _complete(
    client: Any,
    *,
    tool_config: dict[str, Any] | None = LOOKUP_TOOL_CONFIG,
    reasoning_effort: str | None = "none",
    **kwargs: Any,
) -> Any:
    return client.complete(
        system=SYSTEM,
        messages=MESSAGES,
        tool_config=tool_config,
        reasoning_effort=reasoning_effort,
        session_id="conversation-1",
        **kwargs,
    )


# --- Opper preset -----------------------------------------------------------


def test_opper_preset_sends_the_wire_format_it_always_has(
    opper_env: None,
) -> None:
    recorder = _Recorder(_ok(*TEXT_EVENTS))
    client = OpperChatClient(transport=httpx.MockTransport(recorder))

    async def scenario() -> None:
        completion = await _complete(
            client,
            tool_config=OPPER_TOOL_CONFIG,
            reasoning_effort="high",
            function_name=None,
            parent_span_id="span-1",
            tags={"workspace": "ws-1", "purpose": "answer"},
            idempotency_key="idem-1",
        )
        assert completion.text == "pong"

    asyncio.run(scenario())

    request = recorder.requests[0]
    assert str(request.url) == OPPER_CHAT_URL
    assert recorder.header("authorization") == "Bearer op_test_key"
    assert recorder.header("content-type") == "application/json"
    assert recorder.header("accept") == "text/event-stream"
    assert recorder.header("x-opper-name") == "etchbi.insight"
    assert recorder.header("x-opper-tags") == (
        "project:11111111-1111-1111-1111-111111111111,"
        "workspace:ws-1,purpose:answer,role:insight"
    )
    assert recorder.header("x-opper-parent-span-id") == "span-1"
    assert recorder.header("idempotency-key") == "idem-1"
    assert recorder.body() == {
        "model": "openai/opper-model",
        "messages": openai_messages_from_converse(SYSTEM, MESSAGES),
        "max_tokens": 32768,
        "stream": True,
        "stream_options": {"include_usage": True},
        "reasoning_effort": "high",
        "tools": openai_tools_from_converse(OPPER_TOOL_CONFIG),
        "tool_choice": "auto",
    }


def test_opper_preset_without_effort_or_tools_omits_them(opper_env: None) -> None:
    recorder = _Recorder(_ok(*TEXT_EVENTS))
    client = OpperChatClient(transport=httpx.MockTransport(recorder))

    async def scenario() -> None:
        await _complete(client, tool_config=None, reasoning_effort="none")

    asyncio.run(scenario())

    body = recorder.body()
    assert "reasoning_effort" not in body
    assert "tools" not in body
    assert "tool_choice" not in body


# --- plain OpenAI -----------------------------------------------------------


def test_plain_openai_uses_bearer_and_no_opper_headers() -> None:
    recorder = _Recorder(_ok(*TEXT_EVENTS))
    client = _generic(
        httpx.MockTransport(recorder),
        url="https://api.openai.test/v1/chat/completions",
        api_key="sk-openai",
        max_tokens=1234,
    )

    asyncio.run(_complete(client, reasoning_effort="low"))

    request = recorder.requests[0]
    assert str(request.url) == "https://api.openai.test/v1/chat/completions"
    assert recorder.header("authorization") == "Bearer sk-openai"
    assert recorder.header("api-key") is None
    for name in ("x-opper-name", "x-opper-tags", "x-opper-parent-span-id"):
        assert recorder.header(name) is None
    assert recorder.header("idempotency-key") is None
    body = recorder.body()
    assert body["max_tokens"] == 1234
    assert body["reasoning_effort"] == "low"
    assert body["stream"] is True
    # Strict is the default: optional fields become nullable on the wire.
    assert body["tools"][0]["function"]["parameters"] == strict_tool_schema(
        LOOKUP_TOOL_CONFIG["tools"][0]["toolSpec"]["inputSchema"]["json"]
    )


@pytest.mark.parametrize("effort", ["none", None, ""])
def test_reasoning_effort_is_omitted_for_none_and_unset(effort: str | None) -> None:
    recorder = _Recorder(_ok(*TEXT_EVENTS))
    client = _generic(httpx.MockTransport(recorder))

    asyncio.run(_complete(client, reasoning_effort=effort))

    assert "reasoning_effort" not in recorder.body()


def test_strict_tool_call_nulls_are_restored_to_absent() -> None:
    call = {
        "choices": [
            {
                "delta": {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "call-1",
                            "function": {
                                "name": "lookup",
                                "arguments": '{"city":"Paris","limit":null}',
                            },
                        }
                    ]
                },
                "finish_reason": "tool_calls",
            }
        ]
    }
    client = _generic(httpx.MockTransport(_Recorder(_ok(call))), strict_tools=True)

    completion = asyncio.run(_complete(client))

    assert completion.tool_calls[0].input == {"city": "Paris"}


# --- Azure ------------------------------------------------------------------


def test_azure_uses_the_api_key_header_and_the_base_url() -> None:
    recorder = _Recorder(_ok(*TEXT_EVENTS))
    client = _generic(
        httpx.MockTransport(recorder),
        url="https://resource.openai.azure.test/openai/v1/chat/completions",
        api_key="az-key",
        auth_style="api-key",
    )

    asyncio.run(_complete(client))

    request = recorder.requests[0]
    assert str(request.url) == (
        "https://resource.openai.azure.test/openai/v1/chat/completions"
    )
    assert recorder.header("api-key") == "az-key"
    assert recorder.header("authorization") is None


# --- Ollama / vLLM ----------------------------------------------------------


def test_ollama_sends_no_auth_and_original_tool_schemas() -> None:
    recorder = _Recorder(
        _ok(
            {"choices": [{"delta": {"content": "pong"}}]},
            {"choices": [{"delta": {}, "finish_reason": "stop"}]},
        )
    )
    client = _generic(
        httpx.MockTransport(recorder),
        url="http://localhost:11434/v1/chat/completions",
        api_key=None,
        auth_style="none",
        strict_tools=False,
    )

    completion = asyncio.run(_complete(client))

    assert recorder.header("authorization") is None
    assert recorder.header("api-key") is None
    original = LOOKUP_TOOL_CONFIG["tools"][0]["toolSpec"]["inputSchema"]["json"]
    assert recorder.body()["tools"][0]["function"]["parameters"] == original
    # A stream with no usage chunk still completes, with zero tokens.
    assert completion.text == "pong"
    assert completion.stop_reason == "end_turn"
    assert completion.tokens == {
        "input": 0,
        "output": 0,
        "cache_read": 0,
        "cache_write": 0,
    }


def test_non_strict_tool_call_keeps_what_the_model_sent() -> None:
    call = {
        "choices": [
            {
                "delta": {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "call-1",
                            "function": {
                                "name": "lookup",
                                "arguments": '{"city":"Paris","limit":null}',
                            },
                        }
                    ]
                },
                "finish_reason": "tool_calls",
            }
        ]
    }
    client = _generic(
        httpx.MockTransport(_Recorder(_ok(call))),
        auth_style="none",
        api_key=None,
        strict_tools=False,
    )

    completion = asyncio.run(_complete(client))

    assert completion.tool_calls[0].input == {"city": "Paris", "limit": None}


# --- OpenRouter -------------------------------------------------------------


def test_usage_cost_in_the_final_chunk_becomes_cost_usd() -> None:
    recorder = _Recorder(
        _ok(
            {"choices": [{"delta": {"content": "pong"}, "finish_reason": "stop"}]},
            {
                "choices": [],
                "usage": {
                    "prompt_tokens": 4,
                    "completion_tokens": 1,
                    "cost": 0.00012,
                },
            },
        )
    )
    client = _generic(
        httpx.MockTransport(recorder),
        url="https://openrouter.test/api/v1/chat/completions",
    )

    completion = asyncio.run(_complete(client))

    assert completion.cost_usd == Decimal("0.00012")
    assert completion.tokens["input"] == 4
    assert completion.tokens["output"] == 1


def test_opper_only_cost_and_trace_fields_are_ignored_for_other_providers() -> None:
    event = {
        "choices": [{"delta": {"content": "pong"}, "finish_reason": "stop"}],
        "cost": 9,
        "meta": {"trace_uuid": "trace-1", "guards": [{"name": "g"}]},
    }
    recorder = _Recorder(
        httpx.Response(
            200,
            headers={"content-type": "text/event-stream", "x-opper-cost": "7"},
            content=_sse(event),
        )
    )
    client = _generic(httpx.MockTransport(recorder))

    completion = asyncio.run(_complete(client))

    assert completion.cost_usd is None
    assert completion.trace_uuid is None
    assert completion.guards == ()


def test_opper_chunk_cost_and_trace_are_read_for_the_opper_preset(
    opper_env: None,
) -> None:
    event = {
        "choices": [{"delta": {"content": "pong"}, "finish_reason": "stop"}],
        "cost": 0.5,
        "meta": {"trace_uuid": "trace-1", "guards": [{"name": "g"}]},
    }
    recorder = _Recorder(_ok(event))
    client = OpperChatClient(transport=httpx.MockTransport(recorder))

    completion = asyncio.run(_complete(client))

    assert completion.cost_usd == Decimal("0.5")
    assert completion.trace_uuid == "trace-1"
    assert completion.guards == ({"name": "g"},)


# --- stream_options ---------------------------------------------------------


def test_a_rejected_stream_options_is_retried_once_without_it_and_remembered() -> None:
    rejected = httpx.Response(
        400,
        content=(
            b'{"error":{"message":"Unrecognized request argument: stream_options"}}'
        ),
    )
    recorder = _Recorder(rejected, _ok(*TEXT_EVENTS))
    sleeps: list[float] = []

    async def record_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    client = _generic(httpx.MockTransport(recorder), sleep=record_sleep)

    async def scenario() -> None:
        first = await _complete(client)
        assert first.text == "pong"
        second = await _complete(client)
        assert second.text == "pong"

    asyncio.run(scenario())

    assert len(recorder.requests) == 3
    assert "stream_options" in recorder.body(0)
    assert "stream_options" not in recorder.body(1)
    # The rejection is remembered for this instance: no retry the next time.
    assert "stream_options" not in recorder.body(2)
    assert sleeps == []


def test_a_400_that_does_not_name_stream_options_is_not_retried() -> None:
    recorder = _Recorder(httpx.Response(400, content=b'{"error":"bad model"}'))
    client = _generic(httpx.MockTransport(recorder))

    with pytest.raises(ModelRequestRejected, match="bad model"):
        asyncio.run(_complete(client))

    assert len(recorder.requests) == 1


# --- extra_body -------------------------------------------------------------


def test_extra_body_is_merged_but_cannot_override_the_adapter_owned_fields() -> None:
    recorder = _Recorder(_ok(*TEXT_EVENTS))
    client = _generic(
        httpx.MockTransport(recorder),
        extra_body={
            "top_p": 0.9,
            "seed": 7,
            "model": "attacker/model",
            "messages": [],
            "tools": [],
            "stream": False,
        },
    )

    asyncio.run(_complete(client))

    body = recorder.body()
    assert body["top_p"] == 0.9
    assert body["seed"] == 7
    assert body["model"] == MODEL
    assert body["messages"] == openai_messages_from_converse(SYSTEM, MESSAGES)
    assert body["stream"] is True
    assert body["tools"] == openai_tools_from_converse(LOOKUP_TOOL_CONFIG)


# --- auth guard -------------------------------------------------------------


def test_a_bearer_provider_without_a_key_refuses_to_call() -> None:
    recorder = _Recorder(_ok(*TEXT_EVENTS))
    client = _generic(httpx.MockTransport(recorder), api_key=None)

    with pytest.raises(ModelConfigurationError):
        asyncio.run(_complete(client))

    assert recorder.requests == []


def _build(
    config: ModelConfig, role: AgentRole = AgentRole.INSIGHT
) -> OpenAICompatHttpClient:
    """Build through the provider switch and narrow to the HTTP client type."""
    chat = build_chat_client_for(config, role)
    assert isinstance(chat, OpenAICompatHttpClient)
    return chat


# --- build_chat_client_for presets ------------------------------------------


def _config(**overrides: Any) -> ModelConfig:
    base = ModelConfig(
        source="workspace",
        kind="openai_compatible",
        preset="openai",
        base_url="https://api.openai.test/v1",
        region=None,
        auth_mode="api_key",
        model_id=MODEL,
        reasoning_effort="low",
        max_output_tokens=4000,
        strict_tools=True,
        cache_points=False,
        extra_request_fields=None,
        price_input_per_mtok=None,
        price_cached_input_per_mtok=None,
        price_output_per_mtok=None,
        version=1,
        secret="sk-workspace",
    )
    return replace(base, **overrides)


@pytest.fixture
def _settings_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("ETCHBI_MODEL_FAKE", "0")
    monkeypatch.setenv("OPPER_PROJECT_ID", "11111111-1111-1111-1111-111111111111")
    get_settings.cache_clear()
    try:
        yield
    finally:
        get_settings.cache_clear()


def test_openai_preset_builds_a_bearer_client_for_its_base_url(
    _settings_env: None,
) -> None:
    chat = _build(_config(), AgentRole.INSIGHT)

    assert isinstance(chat, OpenAICompatHttpClient)
    assert not isinstance(chat, OpperChatClient)
    assert chat._url == "https://api.openai.test/v1/chat/completions"
    assert chat._auth_style == "bearer"
    assert chat._token == "sk-workspace"
    assert chat._max_tokens == 4000
    assert chat._strict_tools is True
    assert chat._opper is False


@pytest.mark.parametrize(
    ("preset", "base_url"),
    [
        ("anthropic", "https://api.anthropic.com/v1"),
        ("gemini", "https://generativelanguage.googleapis.com/v1beta/openai"),
    ],
)
def test_compatible_presets_send_bearer_to_chat_completions(
    _settings_env: None, preset: str, base_url: str
) -> None:
    chat = _build(_config(preset=preset, base_url=base_url, strict_tools=False))
    recorder = _Recorder(_ok(*TEXT_EVENTS))
    chat._transport = httpx.MockTransport(recorder)

    asyncio.run(_complete(chat, reasoning_effort=None))

    assert str(recorder.requests[0].url) == f"{base_url}/chat/completions"
    assert recorder.header("authorization") == "Bearer sk-workspace"
    assert recorder.header("api-key") is None
    assert recorder.body()["tools"][0]["function"].get("strict") is not True


def test_base_url_trailing_slash_is_not_doubled(_settings_env: None) -> None:
    chat = _build(_config(base_url="https://api.openai.test/v1/"), AgentRole.INSIGHT)

    assert chat._url == "https://api.openai.test/v1/chat/completions"


def test_azure_preset_uses_the_api_key_header(_settings_env: None) -> None:
    chat = _build(
        _config(
            preset="azure_openai",
            base_url="https://resource.openai.azure.test/openai/v1",
            secret="az-key",
        ),
        AgentRole.INSIGHT,
    )

    assert isinstance(chat, OpenAICompatHttpClient)
    assert chat._url == (
        "https://resource.openai.azure.test/openai/v1/chat/completions"
    )
    assert chat._auth_style == "api-key"
    assert chat._token == "az-key"


def test_openrouter_preset_uses_bearer(_settings_env: None) -> None:
    chat = _build(
        _config(preset="openrouter", base_url="https://openrouter.test/api/v1"),
        AgentRole.INSIGHT,
    )

    assert chat._url == "https://openrouter.test/api/v1/chat/completions"
    assert chat._auth_style == "bearer"


def test_ollama_preset_with_no_auth_is_non_strict_and_keyless(
    _settings_env: None,
) -> None:
    chat = _build(
        _config(
            preset="ollama",
            base_url="http://localhost:11434/v1",
            auth_mode="none",
            secret=None,
            strict_tools=False,
            extra_request_fields={"options": {"num_ctx": 8192}},
        ),
        AgentRole.INSIGHT,
    )

    assert chat._url == "http://localhost:11434/v1/chat/completions"
    assert chat._auth_style == "none"
    assert chat._token == ""
    assert chat._strict_tools is False
    assert chat._extra_body == {"options": {"num_ctx": 8192}}


def test_custom_preset_with_no_auth_builds_without_a_key(
    _settings_env: None,
) -> None:
    chat = _build(
        _config(
            preset="custom",
            base_url="http://vllm.internal:8000/v1",
            auth_mode="none",
            secret=None,
        ),
        AgentRole.INSIGHT,
    )

    assert chat._url == "http://vllm.internal:8000/v1/chat/completions"
    assert chat._auth_style == "none"


def test_opper_preset_still_builds_the_opper_client(_settings_env: None) -> None:
    chat = _build(
        _config(
            preset="opper",
            base_url="https://api.opper.example/v2",
            model_id="openai/workspace-model",
            secret="op-workspace",
        ),
        AgentRole.CONFIGURATOR,
    )

    assert isinstance(chat, OpperChatClient)
    assert chat._url == OPPER_CHAT_URL
    assert chat._auth_style == "bearer"
    assert chat._token == "op-workspace"
    assert chat._opper is True
    assert chat._project_id == "11111111-1111-1111-1111-111111111111"


@pytest.mark.parametrize("preset", ["openai", "custom", "ollama", None])
def test_a_non_opper_config_without_a_base_url_is_a_configuration_error(
    _settings_env: None, preset: str | None
) -> None:
    with pytest.raises(ModelConfigurationError):
        build_chat_client_for(_config(preset=preset, base_url=None), AgentRole.INSIGHT)
