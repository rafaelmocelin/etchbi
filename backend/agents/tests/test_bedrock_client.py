"""Bedrock ConverseStream client: hermetic, with a fake runtime and no AWS."""

from __future__ import annotations

import asyncio
import copy
import random
import threading
from collections.abc import Iterator
from typing import Any

import boto3  # type: ignore[import-untyped]
import pytest
from botocore.exceptions import ClientError  # type: ignore[import-untyped]

from backend.agents import bedrock_client
from backend.agents.bedrock_client import BedrockChatClient
from backend.agents.call_timing import CallTiming
from backend.agents.runtime import MAX_ATTEMPTS
from backend.agents.tests.doubles import SAMPLE_TOOL_CONFIG as TOOL_CONFIG
from backend.shared.config import get_settings
from backend.shared.errors import (
    ContextLengthExceeded,
    ModelConfigurationError,
    ModelRateLimitError,
    ModelRequestRejected,
    ModelTransientError,
)

MODEL_ID = "us.anthropic.claude-sonnet-5-5-v1:0"
SYSTEM = [{"text": "You answer questions."}]
MESSAGES = [{"role": "user", "content": [{"text": "hi"}]}]


@pytest.fixture(autouse=True)
def _bedrock_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("ETCHBI_MODEL_FAKE", "0")
    monkeypatch.setenv("ETCHBI_LLM_PROVIDER", "bedrock")
    monkeypatch.setenv("ETCHBI_BEDROCK_MODEL_ID", MODEL_ID)
    monkeypatch.setenv("AWS_REGION", "eu-west-1")
    monkeypatch.delenv("ETCHBI_BEDROCK_ADDITIONAL_FIELDS", raising=False)
    monkeypatch.delenv("ETCHBI_BEDROCK_CACHE_POINTS", raising=False)
    monkeypatch.delenv("BEDROCK_ACCESS_KEY_ID", raising=False)
    monkeypatch.delenv("BEDROCK_SECRET_ACCESS_KEY", raising=False)
    monkeypatch.delenv("BEDROCK_SESSION_TOKEN", raising=False)
    monkeypatch.delenv("BEDROCK_RUNTIME_ENDPOINT", raising=False)
    get_settings.cache_clear()

    def no_aws(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("tests must not create a real boto3 client")

    monkeypatch.setattr(boto3, "client", no_aws)
    try:
        yield
    finally:
        get_settings.cache_clear()


class FakeRuntime:
    """Each attempt is a list of events, or an exception raised at call time.

    An exception inside an attempt's event list is raised while streaming.
    """

    def __init__(self, *attempts: Any) -> None:
        self._attempts = list(attempts)
        self.calls: list[dict[str, Any]] = []

    def converse_stream(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        attempt = self._attempts[min(len(self.calls), len(self._attempts)) - 1]
        if isinstance(attempt, BaseException):
            raise attempt
        return {"stream": _stream(attempt)}


def _stream(events: list[Any]) -> Iterator[dict[str, Any]]:
    for event in events:
        if isinstance(event, BaseException):
            raise event
        yield event


def _text(text: str, index: int = 0) -> dict[str, Any]:
    return {"contentBlockDelta": {"delta": {"text": text}, "contentBlockIndex": index}}


def _tool_start(index: int, tool_use_id: str, name: str) -> dict[str, Any]:
    return {
        "contentBlockStart": {
            "start": {"toolUse": {"toolUseId": tool_use_id, "name": name}},
            "contentBlockIndex": index,
        }
    }


def _tool_input(index: int, fragment: str) -> dict[str, Any]:
    return {
        "contentBlockDelta": {
            "delta": {"toolUse": {"input": fragment}},
            "contentBlockIndex": index,
        }
    }


def _stop(reason: str) -> dict[str, Any]:
    return {"messageStop": {"stopReason": reason}}


def _usage() -> dict[str, Any]:
    return {
        "metadata": {
            "usage": {
                "inputTokens": 40,
                "outputTokens": 7,
                "totalTokens": 47,
                "cacheReadInputTokens": 30,
                "cacheWriteInputTokens": 5,
            }
        }
    }


def _client_error(code: str, message: str = "boom") -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": message}}, "ConverseStream")


def _recording_sleep() -> tuple[list[float], Any]:
    sleeps: list[float] = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    return sleeps, sleep


def _complete(
    client: BedrockChatClient,
    *,
    system: Any = SYSTEM,
    messages: Any = MESSAGES,
    tool_config: Any = None,
    on_text_delta: Any = None,
    timing: CallTiming | None = None,
) -> Any:
    return client.complete(
        system=system,
        messages=messages,
        tool_config=tool_config,
        reasoning_effort="low",
        session_id="conv-1",
        on_text_delta=on_text_delta,
        timing=timing,
    )


def _client(runtime: FakeRuntime, **kwargs: Any) -> BedrockChatClient:
    kwargs.setdefault("sleep", _recording_sleep()[1])
    kwargs.setdefault("rng", random.Random(0))
    return BedrockChatClient(runtime_client=runtime, **kwargs)


def test_model_id_comes_from_settings() -> None:
    client = BedrockChatClient(runtime_client=FakeRuntime([_stop("end_turn")]))

    assert client.model_id == MODEL_ID


def test_missing_model_id_is_a_configuration_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ETCHBI_BEDROCK_MODEL_ID", raising=False)
    get_settings.cache_clear()

    with pytest.raises(ModelConfigurationError, match="ETCHBI_BEDROCK_MODEL_ID"):
        BedrockChatClient(runtime_client=FakeRuntime())


def test_text_only_answer_streams_deltas_in_order() -> None:
    runtime = FakeRuntime(
        [
            {"messageStart": {"role": "assistant"}},
            _text("Hel"),
            _text("lo "),
            _text("world"),
            {"contentBlockStop": {"contentBlockIndex": 0}},
            _stop("end_turn"),
            _usage(),
        ]
    )
    deltas: list[str] = []

    async def on_delta(text: str) -> None:
        deltas.append(text)

    completion = asyncio.run(_complete(_client(runtime), on_text_delta=on_delta))

    assert deltas == ["Hel", "lo ", "world"]
    assert completion.text == "Hello world"
    assert completion.tool_calls == ()
    assert completion.stop_reason == "end_turn"
    assert completion.tokens == {
        "input": 40,
        "output": 7,
        "cache_read": 30,
        "cache_write": 5,
    }
    assert completion.resolved_model == MODEL_ID
    assert completion.cost_usd is None


def test_synchronous_text_handler_is_supported() -> None:
    runtime = FakeRuntime([_text("ok"), _stop("end_turn"), _usage()])
    deltas: list[str] = []

    asyncio.run(_complete(_client(runtime), on_text_delta=deltas.append))

    assert deltas == ["ok"]


def test_tool_calls_are_assembled_from_fragments() -> None:
    runtime = FakeRuntime(
        [
            _tool_start(0, "tu-1", "lookup_metric"),
            _tool_input(0, '{"metric": '),
            _tool_input(0, '"revenue"}'),
            {"contentBlockStop": {"contentBlockIndex": 0}},
            _tool_start(1, "tu-2", "propose_report"),
            _tool_input(1, '{"title": "Q3"'),
            _tool_input(1, ', "tiles": []}'),
            _stop("tool_use"),
            _usage(),
        ]
    )

    completion = asyncio.run(_complete(_client(runtime)))

    assert completion.stop_reason == "tool_use"
    assert [(c.tool_use_id, c.name, c.input) for c in completion.tool_calls] == [
        ("tu-1", "lookup_metric", {"metric": "revenue"}),
        ("tu-2", "propose_report", {"title": "Q3", "tiles": []}),
    ]


def test_invalid_tool_json_becomes_empty_input() -> None:
    runtime = FakeRuntime(
        [
            _tool_start(0, "tu-1", "lookup_metric"),
            _tool_input(0, '{"metric": '),
            _stop("tool_use"),
            _usage(),
        ]
    )

    completion = asyncio.run(_complete(_client(runtime)))

    assert completion.tool_calls[0].input == {}
    assert completion.tool_calls[0].name == "lookup_metric"


def test_reasoning_never_reaches_text_deltas_or_completion() -> None:
    runtime = FakeRuntime(
        [
            {
                "contentBlockDelta": {
                    "delta": {
                        "reasoningContent": {
                            "reasoningText": {"text": "private chain of thought"}
                        }
                    },
                    "contentBlockIndex": 0,
                }
            },
            _text("visible answer"),
            _stop("end_turn"),
            _usage(),
        ]
    )
    deltas: list[str] = []
    timing = CallTiming()

    completion = asyncio.run(
        _complete(_client(runtime), on_text_delta=deltas.append, timing=timing)
    )

    assert deltas == ["visible answer"]
    assert completion.text == "visible answer"
    assert completion.reasoning == ""
    assert "private" not in repr(completion)
    assert timing.first_reasoning_ms is not None


def test_request_shape_passes_converse_blocks_through() -> None:
    runtime = FakeRuntime([_text("ok"), _stop("end_turn"), _usage()])
    system = [{"text": "Be brief."}]
    messages = [
        {"role": "user", "content": [{"text": "first"}]},
        {
            "role": "assistant",
            "content": [
                {"reasoningContent": {"reasoningText": {"text": "hidden"}}},
                {"text": ""},
                {"toolUse": {"toolUseId": "tu-1", "name": "lookup", "input": {}}},
            ],
        },
        {
            "role": "user",
            "content": [
                {
                    "toolResult": {
                        "toolUseId": "tu-1",
                        "content": [{"text": "42"}],
                        "status": "success",
                    }
                },
                {"cachePoint": {"type": "default"}},
            ],
        },
    ]
    tool_config = copy.deepcopy(TOOL_CONFIG)
    tool_config["toolChoice"] = {"auto": {}}
    before = copy.deepcopy((system, messages, tool_config))

    asyncio.run(
        _complete(
            _client(runtime, timeout=30),
            system=system,
            messages=messages,
            tool_config=tool_config,
        )
    )

    request = runtime.calls[0]
    assert request["modelId"] == MODEL_ID
    assert request["inferenceConfig"] == {"maxTokens": 32768}
    assert "additionalModelRequestFields" not in request
    assert request["system"] == [
        {"text": "Be brief."},
        {"cachePoint": {"type": "default"}},
    ]
    assert request["messages"][1]["content"] == [
        {"toolUse": {"toolUseId": "tu-1", "name": "lookup", "input": {}}},
    ]
    assert request["messages"][0]["content"] == [
        {"text": "first"},
    ]
    assert request["messages"][2]["content"][-1] == {"cachePoint": {"type": "default"}}
    assert request["toolConfig"]["tools"][:-1] == TOOL_CONFIG["tools"]
    assert request["toolConfig"]["tools"][-1] == {"cachePoint": {"type": "default"}}
    assert request["toolConfig"]["toolChoice"] == {"auto": {}}
    assert (system, messages, tool_config) == before


def test_cache_points_stay_within_bedrock_limit() -> None:
    runtime = FakeRuntime([_text("ok"), _stop("end_turn"), _usage()])

    asyncio.run(
        _complete(
            _client(runtime),
            system=[{"text": "a"}, {"text": "b"}],
            tool_config=copy.deepcopy(TOOL_CONFIG),
        )
    )

    assert _count_cache_points(runtime.calls[0]) <= 4
    assert _count_cache_points(runtime.calls[0]) == 3


def test_cache_points_can_be_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ETCHBI_BEDROCK_CACHE_POINTS", "false")
    get_settings.cache_clear()
    runtime = FakeRuntime([_text("ok"), _stop("end_turn"), _usage()])

    asyncio.run(_complete(_client(runtime), tool_config=copy.deepcopy(TOOL_CONFIG)))

    assert _count_cache_points(runtime.calls[0]) == 0


def test_additional_fields_only_when_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "ETCHBI_BEDROCK_ADDITIONAL_FIELDS",
        '{"thinking": {"type": "enabled", "budget_tokens": 2048}}',
    )
    get_settings.cache_clear()
    runtime = FakeRuntime([_text("ok"), _stop("end_turn"), _usage()])

    asyncio.run(_complete(_client(runtime)))

    assert runtime.calls[0]["additionalModelRequestFields"] == {
        "thinking": {"type": "enabled", "budget_tokens": 2048}
    }


def test_no_tool_config_omits_tool_config() -> None:
    runtime = FakeRuntime([_text("ok"), _stop("end_turn"), _usage()])

    asyncio.run(_complete(_client(runtime), tool_config={"tools": []}))

    assert "toolConfig" not in runtime.calls[0]


def test_throttling_then_success_retries_once() -> None:
    runtime = FakeRuntime(
        _client_error("ThrottlingException", "Too many requests"),
        [_text("answer"), _stop("end_turn"), _usage()],
    )
    sleeps, sleep = _recording_sleep()
    client = _client(runtime, sleep=sleep)

    completion = asyncio.run(_complete(client))

    assert completion.text == "answer"
    assert len(runtime.calls) == 2
    assert len(sleeps) == 1


def test_rate_limit_error_maps_and_retries_to_exhaustion() -> None:
    runtime = FakeRuntime(_client_error("ThrottlingException"))
    client = _client(runtime)

    with pytest.raises(ModelRateLimitError):
        asyncio.run(_complete(client))

    assert len(runtime.calls) == MAX_ATTEMPTS


@pytest.mark.parametrize(
    ("code", "error_type"),
    [
        ("ThrottlingException", ModelRateLimitError),
        ("TooManyRequestsException", ModelRateLimitError),
        ("ServiceUnavailableException", ModelTransientError),
        ("InternalServerException", ModelTransientError),
        ("ModelStreamErrorException", ModelTransientError),
        ("ModelTimeoutException", ModelTransientError),
    ],
)
def test_transient_codes_map_and_retry(code: str, error_type: type) -> None:
    runtime = FakeRuntime(_client_error(code, "try later"))

    with pytest.raises(error_type) as caught:
        asyncio.run(_complete(_client(runtime)))

    assert isinstance(caught.value, ModelTransientError)
    assert len(runtime.calls) == MAX_ATTEMPTS


@pytest.mark.parametrize(
    "code",
    [
        "AccessDeniedException",
        "ResourceNotFoundException",
        "ModelNotReadyException",
        "ModelErrorException",
        "ValidationException",
    ],
)
def test_rejections_map_to_request_rejected_without_retry(code: str) -> None:
    runtime = FakeRuntime(_client_error(code, "the provider says no"))

    with pytest.raises(ModelRequestRejected, match="the provider says no"):
        asyncio.run(_complete(_client(runtime)))

    assert len(runtime.calls) == 1


def test_input_length_validation_maps_to_context_length() -> None:
    runtime = FakeRuntime(
        _client_error("ValidationException", "Input is too long for the model")
    )

    with pytest.raises(ContextLengthExceeded):
        asyncio.run(_complete(_client(runtime)))

    assert len(runtime.calls) == 1


@pytest.mark.parametrize(
    "message",
    [
        "tool_use ids must have a corresponding tool_result in the context",
        "The model context of this conversation is malformed",
    ],
)
def test_validation_mentioning_context_loosely_is_a_request_rejection(
    message: str,
) -> None:
    runtime = FakeRuntime(_client_error("ValidationException", message))

    with pytest.raises(ModelRequestRejected) as caught:
        asyncio.run(_complete(_client(runtime)))

    assert not isinstance(caught.value, ContextLengthExceeded)
    assert len(runtime.calls) == 1


@pytest.mark.parametrize(
    "message",
    [
        "Input length exceeds the limit",
        "The context length is 200000 tokens",
        "Requested context window exceeded",
        "Too many tokens in the request",
    ],
)
def test_context_length_messages_map_to_context_length(message: str) -> None:
    runtime = FakeRuntime(_client_error("ValidationException", message))

    with pytest.raises(ContextLengthExceeded):
        asyncio.run(_complete(_client(runtime)))


def test_stream_exception_event_maps_before_any_delta() -> None:
    runtime = FakeRuntime(
        [{"throttlingException": {"message": "slow down"}}],
        [_text("ok"), _stop("end_turn"), _usage()],
    )

    completion = asyncio.run(_complete(_client(runtime)))

    assert completion.text == "ok"
    assert len(runtime.calls) == 2


def test_connection_error_is_transient_and_retried() -> None:
    runtime = FakeRuntime(
        ConnectionError("reset by peer"),
        [_text("ok"), _stop("end_turn"), _usage()],
    )

    completion = asyncio.run(_complete(_client(runtime)))

    assert completion.text == "ok"
    assert len(runtime.calls) == 2


def test_error_after_first_delta_is_not_retried() -> None:
    runtime = FakeRuntime(
        [
            _text("half an answer"),
            {"serviceUnavailableException": {"message": "dropped"}},
        ],
        [_text("replay"), _stop("end_turn"), _usage()],
    )
    deltas: list[str] = []

    async def on_delta(text: str) -> None:
        deltas.append(text)

    with pytest.raises(ModelTransientError, match="dropped"):
        asyncio.run(_complete(_client(runtime), on_text_delta=on_delta))

    assert deltas == ["half an answer"]
    assert len(runtime.calls) == 1


def test_error_after_tool_start_is_not_retried() -> None:
    runtime = FakeRuntime(
        [
            _tool_start(0, "tu-1", "lookup"),
            _tool_input(0, '{"a"'),
            {"internalServerException": {"message": "dropped"}},
        ],
        [_text("replay"), _stop("end_turn"), _usage()],
    )

    with pytest.raises(ModelTransientError):
        asyncio.run(_complete(_client(runtime)))

    assert len(runtime.calls) == 1


def test_timeout_raises_transient_error_without_hanging() -> None:
    release = threading.Event()

    class BlockingRuntime:
        def converse_stream(self, **_kwargs: Any) -> dict[str, Any]:
            release.wait(5)
            return {"stream": iter([])}

    client = BedrockChatClient(
        runtime_client=BlockingRuntime(), timeout=0.05, sleep=_recording_sleep()[1]
    )

    async def scenario() -> None:
        try:
            with pytest.raises(ModelTransientError, match="did not answer"):
                await _complete(client)
        finally:
            # Let the blocked reader finish before the loop shuts down.
            release.set()

    asyncio.run(scenario())


def test_timing_marks_follow_the_stream() -> None:
    runtime = FakeRuntime(
        [
            {"messageStart": {"role": "assistant"}},
            _text("hi"),
            _stop("end_turn"),
            _usage(),
        ]
    )
    timing = CallTiming()

    asyncio.run(_complete(_client(runtime), timing=timing))

    assert timing.attempts == 1
    assert timing.first_byte_ms is not None
    assert timing.first_content_ms is not None
    assert timing.stream_end_ms is not None


def test_credential_discovery_runs_off_loop_and_within_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    release = threading.Event()
    factory_thread: list[int] = []

    def slow_factory(*_args: Any, **_kwargs: Any) -> FakeRuntime:
        factory_thread.append(threading.get_ident())
        release.wait(0.2)
        return FakeRuntime([_text("ok"), _stop("end_turn"), _usage()])

    monkeypatch.setattr(boto3, "client", slow_factory)
    client = BedrockChatClient(timeout=0.03)

    async def scenario() -> None:
        try:
            with pytest.raises(ModelTransientError, match="did not answer"):
                await _complete(client)
            assert factory_thread != [threading.get_ident()]
        finally:
            release.set()

    asyncio.run(scenario())


def test_client_is_built_lazily_from_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    created: list[dict[str, Any]] = []

    def fake_boto_client(service: str, **kwargs: Any) -> FakeRuntime:
        created.append({"service": service, **kwargs})
        return FakeRuntime([_text("ok"), _stop("end_turn"), _usage()])

    monkeypatch.setattr(boto3, "client", fake_boto_client)
    monkeypatch.setenv("BEDROCK_ACCESS_KEY_ID", "AKIA_TEST")
    monkeypatch.setenv("BEDROCK_SECRET_ACCESS_KEY", "secret-test")
    monkeypatch.setenv("BEDROCK_RUNTIME_ENDPOINT", "https://bedrock.example.test")
    get_settings.cache_clear()

    client = BedrockChatClient(timeout=42)
    assert created == []

    completion = asyncio.run(_complete(client))

    assert completion.text == "ok"
    assert len(created) == 1
    kwargs = created[0]
    assert kwargs["service"] == "bedrock-runtime"
    assert kwargs["region_name"] == "eu-west-1"
    assert kwargs["aws_access_key_id"] == "AKIA_TEST"
    assert kwargs["aws_secret_access_key"] == "secret-test"
    assert kwargs["endpoint_url"] == "https://bedrock.example.test"
    assert "aws_session_token" not in kwargs
    assert kwargs["config"].read_timeout == 42
    assert kwargs["config"].retries == {"max_attempts": 1}


def test_default_credential_chain_when_keys_unset() -> None:
    kwargs = bedrock_client.client_kwargs(get_settings(), read_timeout=120)

    assert "aws_access_key_id" not in kwargs
    assert "aws_session_token" not in kwargs
    assert "endpoint_url" not in kwargs
    assert kwargs["region_name"] == "eu-west-1"


def _count_cache_points(value: Any) -> int:
    if isinstance(value, dict):
        own = 1 if "cachePoint" in value else 0
        return own + sum(_count_cache_points(item) for item in value.values())
    if isinstance(value, list):
        return sum(_count_cache_points(item) for item in value)
    return 0
