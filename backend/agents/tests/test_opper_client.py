import asyncio
import json
import uuid
from typing import Any

import httpx
import pytest

from backend.agents.configurator import (
    build_configurator_client,
)
from backend.agents.model_client import FakeInsightClient, build_insight_client
from backend.agents.opper_client import (
    OPPER_CHAT_URL,
    OpperChatClient,
    OpperConfiguratorClient,
    OpperInsightClient,
    _error_for_body,
    _reasoning_payload,
    opper_llm_enabled,
)
from backend.agents.runtime import MAX_ATTEMPTS
from backend.agents.tests.doubles import SAMPLE_TOOL_CONFIG as TOOL_CONFIG
from backend.observability.cost_tracker import (
    CURRENT_OPPER_PRICING_VERSION,
    OPPER_GLM_53_FLASH_MODEL_ID,
    OPPER_GPT_61_SOL_OPENAI_MODEL_ID,
)
from backend.shared.config import get_settings
from backend.shared.errors import (
    ContextLengthExceeded,
    ModelRateLimitError,
    ModelRequestRejected,
    ModelTransientError,
    RetryPolicy,
)


def _opper_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ETCHBI_MODEL_FAKE", "0")
    monkeypatch.setenv("ETCHBI_LLM_PROVIDER", "opper")
    monkeypatch.setenv("OPPER_API_KEY", "op_test_key")
    monkeypatch.setenv("OPPER_PROJECT_ID", "11111111-1111-1111-1111-111111111111")
    monkeypatch.setenv("ETCHBI_OPPER_MODEL_ID", OPPER_GLM_53_FLASH_MODEL_ID)
    monkeypatch.setenv("ETCHBI_OPPER_FAST_MODEL_ID", OPPER_GLM_53_FLASH_MODEL_ID)
    monkeypatch.setenv("ETCHBI_OPPER_REASONING_EFFORT", "high")
    get_settings.cache_clear()


def test_reasoning_payload_omits_none() -> None:
    assert _reasoning_payload("none") == {}
    assert _reasoning_payload("high") == {"reasoning_effort": "high"}
    assert "thinking" not in _reasoning_payload("high")


def test_opper_chat_requires_api_key_on_complete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ETCHBI_MODEL_FAKE", "0")
    monkeypatch.setenv("ETCHBI_LLM_PROVIDER", "opper")
    monkeypatch.delenv("OPPER_API_KEY", raising=False)
    get_settings.cache_clear()
    client = OpperChatClient()

    async def scenario() -> None:
        with pytest.raises(ValueError, match="OPPER_API_KEY"):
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


def test_opper_chat_posts_compat_url_and_project_tag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _opper_env(monkeypatch)
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content.decode())
        captured["authorization"] = request.headers.get("authorization")
        captured["tags"] = request.headers.get("x-opper-tags")
        captured["name"] = request.headers.get("x-opper-name")
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=(
                b'data: {"choices":[{"delta":{"content":"pong"},'
                b'"finish_reason":"stop"}],'
                b'"usage":{"prompt_tokens":4,"completion_tokens":1}}\n\n'
                b"data: [DONE]\n\n"
            ),
        )

    async def scenario() -> None:
        client = OpperChatClient(transport=httpx.MockTransport(handler))
        completion = await client.complete(
            system=[{"text": "probe"}],
            messages=[{"role": "user", "content": [{"text": "hi"}]}],
            tool_config=TOOL_CONFIG,
            reasoning_effort="high",
            session_id="s1",
        )
        assert captured["url"] == OPPER_CHAT_URL
        assert captured["authorization"] == "Bearer op_test_key"
        assert captured["tags"] == (
            "project:11111111-1111-1111-1111-111111111111,role:insight"
        )
        assert captured["name"] == "etchbi.insight"
        assert captured["body"]["model"] == OPPER_GLM_53_FLASH_MODEL_ID
        assert captured["body"]["stream"] is True
        assert captured["body"]["stream_options"] == {"include_usage": True}
        assert captured["body"]["reasoning_effort"] == "high"
        assert "thinking" not in captured["body"]
        assert captured["body"]["tools"]
        assert completion.text == "pong"

    try:
        asyncio.run(scenario())
    finally:
        get_settings.cache_clear()


def test_opper_provider_wires_the_insight_and_configurator_roles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _opper_env(monkeypatch)
    get_settings.cache_clear()
    workspace_id = uuid.uuid4()
    try:
        assert opper_llm_enabled() is True
        insight = asyncio.run(build_insight_client(workspace_id))
        assert isinstance(insight, OpperInsightClient)
        assert insight.model_id == OPPER_GLM_53_FLASH_MODEL_ID
        assert insight._reasoning_effort == "high"
        assert insight._pricing_version == CURRENT_OPPER_PRICING_VERSION
        assert insight._function_name == "etchbi.insight"
        assert isinstance(
            asyncio.run(build_configurator_client(workspace_id)),
            OpperConfiguratorClient,
        )
    finally:
        get_settings.cache_clear()


def test_fake_wins_over_opper(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ETCHBI_MODEL_FAKE", "1")
    monkeypatch.setenv("ETCHBI_LLM_PROVIDER", "opper")
    monkeypatch.setenv("OPPER_API_KEY", "op_test_key")
    get_settings.cache_clear()
    workspace_id = uuid.uuid4()
    try:
        assert opper_llm_enabled() is False
        assert isinstance(
            asyncio.run(build_insight_client(workspace_id)), FakeInsightClient
        )
    finally:
        get_settings.cache_clear()


def test_unknown_provider_is_not_selectable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ETCHBI_MODEL_FAKE", "0")
    monkeypatch.setenv("ETCHBI_LLM_PROVIDER", "azure")
    get_settings.cache_clear()
    try:
        with pytest.raises(ValueError, match="must be opper or bedrock"):
            get_settings()
    finally:
        get_settings.cache_clear()


def test_default_provider_wires_opper_gpt_61_sol(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ETCHBI_MODEL_FAKE", "0")
    monkeypatch.delenv("ETCHBI_LLM_PROVIDER", raising=False)
    monkeypatch.setenv("OPPER_API_KEY", "op_test_key")
    monkeypatch.setenv("OPPER_PROJECT_ID", "11111111-1111-1111-1111-111111111111")
    monkeypatch.delenv("ETCHBI_OPPER_MODEL_ID", raising=False)
    monkeypatch.delenv("ETCHBI_OPPER_FAST_MODEL_ID", raising=False)
    get_settings.cache_clear()
    workspace_id = uuid.uuid4()
    try:
        assert get_settings().etchbi_llm_provider == "opper"
        assert opper_llm_enabled() is True
        insight = asyncio.run(build_insight_client(workspace_id))
        assert isinstance(insight, OpperInsightClient)
        assert insight.model_id == OPPER_GPT_61_SOL_OPENAI_MODEL_ID
        assert isinstance(
            asyncio.run(build_configurator_client(workspace_id)),
            OpperConfiguratorClient,
        )
    finally:
        get_settings.cache_clear()


class _TricklingStream(httpx.AsyncByteStream):
    """A model stream that sends a byte now and then and never finishes."""

    def __init__(self, started: asyncio.Event | None = None) -> None:
        self._started = started

    async def __aiter__(self):  # noqa: ANN204
        while True:
            yield b": keep-alive\n\n"
            if self._started is not None:
                self._started.set()
            await asyncio.sleep(0.005)


async def _no_sleep(_seconds: float) -> None:
    return None


def _complete(client: OpperChatClient) -> Any:
    return client.complete(
        system=[{"text": "probe"}],
        messages=[{"role": "user", "content": [{"text": "hi"}]}],
        tool_config=TOOL_CONFIG,
        reasoning_effort="none",
        session_id="conversation-1",
    )


def test_a_stream_that_never_ends_is_cut_at_the_deadline_and_retried(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _opper_env(monkeypatch)
    attempts: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(1)
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=_TricklingStream(),
        )

    async def scenario() -> None:
        client = OpperChatClient(
            transport=httpx.MockTransport(handler), timeout=0.05, sleep=_no_sleep
        )
        with pytest.raises(ModelTransientError, match="did not answer within"):
            await _complete(client)

    try:
        with caplog.at_level("WARNING", logger="backend.agents.opper_client"):
            asyncio.run(asyncio.wait_for(scenario(), timeout=5))
    finally:
        get_settings.cache_clear()

    assert len(attempts) == MAX_ATTEMPTS
    timeouts = [
        record
        for record in caplog.records
        if record.message == "Model call attempt timed out"
    ]
    assert len(timeouts) == MAX_ATTEMPTS
    assert timeouts[0].conversation_id == "conversation-1"  # type: ignore[attr-defined]


def test_a_stream_that_stalls_once_succeeds_on_the_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _opper_env(monkeypatch)
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                stream=_TricklingStream(),
            )
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=(
                b'data: {"choices":[{"delta":{"content":"pong"},'
                b'"finish_reason":"stop"}],'
                b'"usage":{"prompt_tokens":4,"completion_tokens":1}}\n\n'
                b"data: [DONE]\n\n"
            ),
        )

    async def scenario() -> None:
        client = OpperChatClient(
            transport=httpx.MockTransport(handler), timeout=0.2, sleep=_no_sleep
        )
        completion = await _complete(client)
        assert completion.text == "pong"

    try:
        asyncio.run(asyncio.wait_for(scenario(), timeout=5))
    finally:
        get_settings.cache_clear()
    assert len(calls) == 2


def test_a_normal_stream_is_not_cut_by_the_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _opper_env(monkeypatch)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=(
                b'data: {"choices":[{"delta":{"content":"pong"},'
                b'"finish_reason":"stop"}],'
                b'"usage":{"prompt_tokens":4,"completion_tokens":1}}\n\n'
                b"data: [DONE]\n\n"
            ),
        )

    async def scenario() -> None:
        client = OpperChatClient(
            transport=httpx.MockTransport(handler), timeout=5, sleep=_no_sleep
        )
        assert (await _complete(client)).text == "pong"

    try:
        asyncio.run(scenario())
    finally:
        get_settings.cache_clear()


def test_cancelling_a_stalled_call_still_propagates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _opper_env(monkeypatch)
    started = asyncio.Event()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=_TricklingStream(started),
        )

    async def scenario() -> None:
        client = OpperChatClient(
            transport=httpx.MockTransport(handler), timeout=30, sleep=_no_sleep
        )
        task = asyncio.ensure_future(_complete(client))
        await asyncio.wait_for(started.wait(), timeout=5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    try:
        asyncio.run(asyncio.wait_for(scenario(), timeout=5))
    finally:
        get_settings.cache_clear()


PROVIDER_400 = (
    b'{"error":{"code":"invalid_request_error",'
    b'"message":"provider error (status 400): Operation not allowed"}}'
)


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (400, ModelRequestRejected),
        (401, ModelRequestRejected),
        (403, ModelRequestRejected),
        (404, ModelRequestRejected),
        (422, ModelRequestRejected),
        (408, ModelTransientError),
        (500, ModelTransientError),
        (502, ModelTransientError),
        (503, ModelTransientError),
        (504, ModelTransientError),
        (429, ModelRateLimitError),
    ],
)
def test_provider_errors_are_classified_by_status(
    status: int, expected: type[Exception]
) -> None:
    error = _error_for_body(status, PROVIDER_400)

    assert type(error) is expected
    # The provider's own text is kept for the logs and the trace.
    assert "Operation not allowed" in str(error)


def test_a_rejected_request_is_not_retryable_and_names_no_vendor() -> None:
    error = _error_for_body(400, PROVIDER_400)

    assert isinstance(error, ModelRequestRejected)
    assert error.behavior.retry is RetryPolicy.NONE
    assert not isinstance(error, ModelTransientError)
    message = error.user_message()
    assert "Operation not allowed" not in message
    for vendor in ("Opper", "OpenAI", "AWS", "Bedrock", "Anthropic"):
        assert vendor not in message


def test_a_context_length_body_stays_context_length_exceeded() -> None:
    body = b'{"error":{"message":"maximum context length is 128000 tokens"}}'

    assert isinstance(_error_for_body(400, body), ContextLengthExceeded)


def test_a_400_is_raised_at_once_and_never_retried(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _opper_env(monkeypatch)
    attempts: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(1)
        return httpx.Response(400, content=PROVIDER_400)

    async def scenario() -> None:
        client = OpperChatClient(
            transport=httpx.MockTransport(handler), sleep=_no_sleep
        )
        with pytest.raises(ModelRequestRejected, match="Operation not allowed"):
            await _complete(client)

    try:
        asyncio.run(scenario())
    finally:
        get_settings.cache_clear()

    assert len(attempts) == 1


@pytest.mark.parametrize("status", [408, 500, 503])
def test_a_transient_status_is_retried_then_stays_transient(
    monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    _opper_env(monkeypatch)
    attempts: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(1)
        return httpx.Response(status, content=b"upstream unavailable")

    async def scenario() -> None:
        client = OpperChatClient(
            transport=httpx.MockTransport(handler), sleep=_no_sleep
        )
        with pytest.raises(ModelTransientError, match="upstream unavailable") as info:
            await _complete(client)
        assert not isinstance(info.value, ModelRequestRejected)

    try:
        asyncio.run(scenario())
    finally:
        get_settings.cache_clear()

    assert len(attempts) == MAX_ATTEMPTS
