"""Amazon Bedrock transport (ConverseStream), same chat-client shape as Opper.

Messages, system and tools arrive already in Converse shape, so they go out
as they are, with prompt cache points added. Streams are read in a worker
thread so the event loop never blocks.
"""

from __future__ import annotations

import asyncio
import json
import logging
import random
import threading
import uuid
from collections.abc import (
    AsyncGenerator,
    Awaitable,
    Callable,
    Mapping,
    Sequence,
)
from contextlib import aclosing
from dataclasses import dataclass, field
from typing import Any, Protocol

import boto3  # type: ignore[import-untyped]
from botocore.config import Config  # type: ignore[import-untyped]
from botocore.exceptions import (  # type: ignore[import-untyped]
    ClientError,
    ConnectTimeoutError,
    EndpointConnectionError,
    NoCredentialsError,
    PartialCredentialsError,
    ReadTimeoutError,
)

from backend.agents.call_timing import CallTiming
from backend.agents.openai_compat_client import CompatCompletion, CompatToolCall
from backend.agents.runtime import (
    MAX_ATTEMPTS,
    AgentRole,
    deadline_for,
    retry_delay_seconds,
)
from backend.shared.config import get_settings
from backend.shared.errors import (
    ContextLengthExceeded,
    EtchBIError,
    ModelConfigurationError,
    ModelRateLimitError,
    ModelRequestRejected,
    ModelTransientError,
)

logger = logging.getLogger(__name__)

TextDeltaHandler = Callable[[str], Awaitable[None] | None]
CONNECT_TIMEOUT_SECONDS = 10
CACHE_POINT: dict[str, Any] = {"cachePoint": {"type": "default"}}

RATE_LIMIT_CODES = frozenset({"ThrottlingException", "TooManyRequestsException"})
TRANSIENT_CODES = frozenset(
    {
        "ServiceUnavailableException",
        "InternalServerException",
        "ModelStreamErrorException",
        "ModelTimeoutException",
    }
)
# Stream exception events, keyed by the event name in the stream.
STREAM_ERROR_CODES = {
    "internalServerException": "InternalServerException",
    "modelStreamErrorException": "ModelStreamErrorException",
    "validationException": "ValidationException",
    "throttlingException": "ThrottlingException",
    "serviceUnavailableException": "ServiceUnavailableException",
}


class SupportsConverseStream(Protocol):
    def converse_stream(self, **kwargs: Any) -> Mapping[str, Any]: ...


@dataclass(slots=True)
class _Progress:
    """Whether any text or tool data reached the caller in this attempt."""

    delivered: bool = False


@dataclass(frozen=True, slots=True)
class _Raised:
    error: Exception


_END = object()
# Keeps reader threads referenced while they finish after a cancelled call.
_WORKERS: set[asyncio.Future[None]] = set()


class BedrockChatClient:
    def __init__(
        self,
        *,
        model_id: str | None = None,
        runtime_client: SupportsConverseStream | None = None,
        timeout: float | None = None,
        role: AgentRole = AgentRole.INSIGHT,
        sleep: Any = None,
        rng: random.Random | None = None,
        region: str | None = None,
        credentials: Mapping[str, str] | None = None,
        max_tokens: int | None = None,
        cache_points: bool | None = None,
        additional_fields: Mapping[str, Any] | None = None,
    ) -> None:
        # The keyword overrides come from a resolved ModelConfig. None keeps
        # today's settings behaviour. ``credentials`` is the workspace's own
        # {access_key_id, secret_access_key, session_token?}; {} means "no keys,
        # use boto3's default chain".
        settings = get_settings()
        resolved = model_id or settings.etchbi_bedrock_model_id
        if not resolved:
            raise ModelConfigurationError(
                "ETCHBI_BEDROCK_MODEL_ID is required when ETCHBI_LLM_PROVIDER=bedrock"
            )
        self._model_id = resolved
        self._timeout = float(timeout if timeout is not None else deadline_for(role))
        self._runtime_client = runtime_client
        self._runtime_lock = threading.Lock()
        self._client_kwargs = _apply_overrides(
            client_kwargs(settings, read_timeout=self._timeout),
            region=region,
            credentials=credentials,
        )
        self._max_tokens = (
            max_tokens if max_tokens is not None else settings.etchbi_bedrock_max_tokens
        )
        self._cache_points = (
            cache_points
            if cache_points is not None
            else settings.etchbi_bedrock_cache_points
        )
        self._additional_fields = (
            dict(additional_fields)
            if additional_fields is not None
            else _additional_fields(settings.etchbi_bedrock_additional_fields)
        )
        self._role = role
        self._sleep = sleep or asyncio.sleep
        self._rng = rng or random.Random()

    @property
    def model_id(self) -> str:
        return self._model_id

    def _runtime(self) -> SupportsConverseStream:
        # Built on first use, so tests that inject a client never reach boto3.
        with self._runtime_lock:
            if self._runtime_client is None:
                self._runtime_client = boto3.client(
                    "bedrock-runtime", **self._client_kwargs
                )
            return self._runtime_client

    async def complete(
        self,
        *,
        system: Sequence[Mapping[str, Any]],
        messages: Sequence[Mapping[str, Any]],
        tool_config: Mapping[str, Any] | None,
        reasoning_effort: str,
        session_id: str,
        timing: CallTiming | None = None,
        on_text_delta: TextDeltaHandler | None = None,
        **_kwargs: Any,
    ) -> CompatCompletion:
        # reasoning_effort is recorded by the caller; Bedrock has no generic field.
        del reasoning_effort
        request = self._request(system, messages, tool_config)
        try:
            async with asyncio.timeout(self._timeout):
                # Credential discovery can use IMDS, ECS or STS network calls.
                runtime = await asyncio.to_thread(self._runtime)
                for attempt in range(MAX_ATTEMPTS):
                    if timing is not None:
                        timing.start_attempt()
                        timing.attempts = attempt + 1
                    progress = _Progress()
                    try:
                        return await self._attempt(
                            runtime, request, on_text_delta, timing, progress
                        )
                    except Exception as exc:
                        error = _classify(exc)
                        if error is None:
                            raise
                        retryable = (
                            isinstance(error, ModelTransientError)
                            and not progress.delivered
                        )
                        if not retryable or attempt + 1 >= MAX_ATTEMPTS:
                            raise error from exc
                        logger.warning(
                            "Model call attempt failed; retrying",
                            extra={
                                "conversation_id": session_id,
                                "attempt": attempt + 1,
                                "error": type(error).__name__,
                            },
                        )
                        await self._sleep(retry_delay_seconds(attempt, rng=self._rng))
        except TimeoutError as exc:
            logger.warning(
                "Model call timed out",
                extra={"conversation_id": session_id, "timeout_seconds": self._timeout},
            )
            raise ModelTransientError(
                f"The model did not answer within {self._timeout:g} seconds."
            ) from exc
        raise ModelTransientError("EtchBI model request failed")

    async def _attempt(
        self,
        runtime: SupportsConverseStream,
        request: dict[str, Any],
        on_text_delta: TextDeltaHandler | None,
        timing: CallTiming | None,
        progress: _Progress,
    ) -> CompatCompletion:
        assembler = _StreamAssembler(self._model_id)
        async with aclosing(_events(runtime, request)) as events:
            async for event in events:
                if timing is not None:
                    timing.mark_byte()
                await assembler.add(event, on_text_delta, timing, progress)
        if timing is not None:
            timing.mark_end()
        return assembler.finish()

    def _request(
        self,
        system: Sequence[Mapping[str, Any]],
        messages: Sequence[Mapping[str, Any]],
        tool_config: Mapping[str, Any] | None,
    ) -> dict[str, Any]:
        system_blocks = _clean_blocks(system)
        converse_messages: list[dict[str, Any]] = []
        for message in messages:
            if not isinstance(message, Mapping):
                continue
            content = message.get("content")
            blocks = _clean_blocks(content if isinstance(content, list) else [])
            if blocks:
                converse_messages.append({**message, "content": blocks})

        if self._cache_points:
            if system_blocks:
                system_blocks.append(dict(CACHE_POINT))
            last_user = next(
                (m for m in reversed(converse_messages) if m.get("role") == "user"),
                None,
            )
            if last_user is not None:
                last_user["content"] = [*last_user["content"], dict(CACHE_POINT)]

        request: dict[str, Any] = {
            "modelId": self._model_id,
            "messages": converse_messages,
            "inferenceConfig": {"maxTokens": self._max_tokens},
        }
        if system_blocks:
            request["system"] = system_blocks
        tools_config = _tool_config(tool_config, cache_points=self._cache_points)
        if tools_config is not None:
            request["toolConfig"] = tools_config
        if self._additional_fields:
            request["additionalModelRequestFields"] = dict(self._additional_fields)
        return request


def client_kwargs(settings: Any, *, read_timeout: float) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "config": Config(
            connect_timeout=CONNECT_TIMEOUT_SECONDS,
            read_timeout=read_timeout,
            retries={"max_attempts": 1},
        ),
    }
    if settings.aws_region:
        kwargs["region_name"] = settings.aws_region
    if settings.bedrock_access_key_id and settings.bedrock_secret_access_key:
        kwargs["aws_access_key_id"] = settings.bedrock_access_key_id
        kwargs["aws_secret_access_key"] = settings.bedrock_secret_access_key
    if settings.bedrock_session_token:
        kwargs["aws_session_token"] = settings.bedrock_session_token
    endpoint = settings.bedrock_runtime_endpoint
    if endpoint and endpoint.startswith(("http://", "https://")):
        kwargs["endpoint_url"] = endpoint
    return kwargs


def _apply_overrides(
    kwargs: dict[str, Any],
    *,
    region: str | None,
    credentials: Mapping[str, str] | None,
) -> dict[str, Any]:
    """Replace region and AWS keys in ``client_kwargs`` output when given.

    Keys follow the same rule as ``client_kwargs``: the key pair only when both
    halves are set, the session token whenever it is set.
    """
    if region:
        kwargs["region_name"] = region
    if credentials is None:
        return kwargs
    for name in ("aws_access_key_id", "aws_secret_access_key", "aws_session_token"):
        kwargs.pop(name, None)
    access_key = credentials.get("access_key_id")
    secret_key = credentials.get("secret_access_key")
    if access_key and secret_key:
        kwargs["aws_access_key_id"] = access_key
        kwargs["aws_secret_access_key"] = secret_key
    session_token = credentials.get("session_token")
    if session_token:
        kwargs["aws_session_token"] = session_token
    return kwargs


def _additional_fields(text: str) -> dict[str, Any]:
    if not text.strip():
        return {}
    parsed = json.loads(text)
    return parsed if isinstance(parsed, dict) else {}


def _clean_blocks(blocks: Sequence[Any]) -> list[dict[str, Any]]:
    """Copy blocks, dropping ones Bedrock rejects or the caller re-adds."""
    cleaned: list[dict[str, Any]] = []
    for block in blocks:
        if not isinstance(block, Mapping):
            continue
        if "cachePoint" in block or "reasoningContent" in block:
            continue
        text = block.get("text")
        if isinstance(text, str) and not text:
            continue
        cleaned.append(dict(block))
    return cleaned


def _tool_config(
    tool_config: Mapping[str, Any] | None,
    *,
    cache_points: bool,
) -> dict[str, Any] | None:
    if not tool_config:
        return None
    raw_tools = tool_config.get("tools")
    tools = [dict(tool) for tool in raw_tools or [] if isinstance(tool, Mapping)]
    if not tools:
        return None
    if cache_points:
        tools.append(dict(CACHE_POINT))
    config: dict[str, Any] = {"tools": tools}
    choice = tool_config.get("toolChoice")
    if isinstance(choice, Mapping):
        config["toolChoice"] = dict(choice)
    return config


async def _events(
    runtime: SupportsConverseStream,
    request: dict[str, Any],
) -> AsyncGenerator[Mapping[str, Any], None]:
    """Yield stream events read by a worker thread.

    If the consumer stops early, the thread is told to stop at its next event
    and finishes on its own; the loop never waits for it.
    """
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[object] = asyncio.Queue()
    stop = threading.Event()

    def deliver(item: object) -> None:
        try:
            loop.call_soon_threadsafe(queue.put_nowait, item)
        except RuntimeError:
            # The loop has closed; nobody is reading.
            pass

    def pump() -> None:
        try:
            response = runtime.converse_stream(**request)
            for event in response["stream"]:
                if stop.is_set():
                    return
                deliver(event)
        except Exception as exc:
            deliver(_Raised(exc))
        else:
            deliver(_END)

    worker = asyncio.ensure_future(asyncio.to_thread(pump))
    _WORKERS.add(worker)
    worker.add_done_callback(_WORKERS.discard)
    try:
        while True:
            item = await queue.get()
            if item is _END:
                break
            if isinstance(item, _Raised):
                raise item.error
            if isinstance(item, Mapping):
                yield item
    finally:
        stop.set()


@dataclass(slots=True)
class _ToolBucket:
    tool_use_id: str = ""
    name: str = ""
    input_json: list[str] = field(default_factory=list)


class _StreamAssembler:
    def __init__(self, model_id: str) -> None:
        self._model_id = model_id
        self._text: list[str] = []
        self._stop = ""
        self._usage: dict[str, Any] | None = None
        self._tools: dict[int, _ToolBucket] = {}

    async def add(
        self,
        event: Mapping[str, Any],
        on_text_delta: TextDeltaHandler | None,
        timing: CallTiming | None,
        progress: _Progress,
    ) -> None:
        for key, code in STREAM_ERROR_CODES.items():
            if key in event:
                payload = event[key]
                message = payload.get("message") if isinstance(payload, Mapping) else ""
                raise _error_for_code(code, str(message or ""))

        if "contentBlockStart" in event:
            start = _mapping(event["contentBlockStart"])
            tool = _mapping(start.get("start")).get("toolUse")
            if isinstance(tool, Mapping):
                bucket = self._bucket(start)
                bucket.tool_use_id = str(tool.get("toolUseId") or "")
                bucket.name = str(tool.get("name") or "")
                progress.delivered = True
                if timing is not None:
                    timing.mark_content()
        elif "contentBlockDelta" in event:
            body = _mapping(event["contentBlockDelta"])
            delta = _mapping(body.get("delta"))
            if "reasoningContent" in delta and timing is not None:
                timing.mark_reasoning()
            text = delta.get("text")
            if isinstance(text, str) and text:
                if timing is not None:
                    timing.mark_content()
                progress.delivered = True
                self._text.append(text)
                if on_text_delta is not None:
                    result = on_text_delta(text)
                    if asyncio.iscoroutine(result):
                        await result
            tool_delta = delta.get("toolUse")
            if isinstance(tool_delta, Mapping):
                fragment = tool_delta.get("input")
                if isinstance(fragment, str) and fragment:
                    self._bucket(body).input_json.append(fragment)
                    progress.delivered = True
                    if timing is not None:
                        timing.mark_content()
        elif "messageStop" in event:
            stop = _mapping(event["messageStop"]).get("stopReason")
            if isinstance(stop, str):
                self._stop = stop
        elif "metadata" in event:
            usage = _mapping(event["metadata"]).get("usage")
            if isinstance(usage, Mapping):
                self._usage = dict(usage)

    def _bucket(self, body: Mapping[str, Any]) -> _ToolBucket:
        index = int(body.get("contentBlockIndex") or 0)
        return self._tools.setdefault(index, _ToolBucket())

    def finish(self) -> CompatCompletion:
        tool_calls: list[CompatToolCall] = []
        for index in sorted(self._tools):
            bucket = self._tools[index]
            raw = "".join(bucket.input_json)
            try:
                parsed = json.loads(raw) if raw else {}
            except ValueError:
                parsed = {}
            tool_calls.append(
                CompatToolCall(
                    tool_use_id=bucket.tool_use_id or str(uuid.uuid4()),
                    name=bucket.name,
                    input=parsed if isinstance(parsed, dict) else {},
                )
            )
        text = "".join(self._text)
        if self._usage is None and not self._stop and not text and not tool_calls:
            raise ModelTransientError("empty model stream")
        return CompatCompletion(
            text=text,
            tool_calls=tuple(tool_calls),
            stop_reason=self._stop or "end_turn",
            tokens=_tokens(self._usage),
            reasoning="",
            resolved_model=self._model_id,
            trace_uuid=None,
            cost_usd=None,
        )


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _tokens(usage: Mapping[str, Any] | None) -> dict[str, int]:
    usage = usage or {}
    return {
        "input": int(usage.get("inputTokens") or 0),
        "output": int(usage.get("outputTokens") or 0),
        "cache_read": int(usage.get("cacheReadInputTokens") or 0),
        "cache_write": int(usage.get("cacheWriteInputTokens") or 0),
    }


def _error_for_code(code: str, message: str) -> Exception:
    detail = f"Bedrock {code}: {message[:500]}"
    if code in RATE_LIMIT_CODES:
        return ModelRateLimitError(detail)
    if code in TRANSIENT_CODES:
        return ModelTransientError(detail)
    if code == "ValidationException" and _is_context_length_message(message):
        return ContextLengthExceeded(detail)
    # Access, not-found, not-ready and other validation errors: retrying won't help.
    return ModelRequestRejected(detail)


CONTEXT_LENGTH_MARKERS = (
    "input is too long",
    "input length",
    "context length",
    "context window",
    "too many tokens",
)


def _is_context_length_message(message: str) -> bool:
    lowered = message.casefold()
    return any(marker in lowered for marker in CONTEXT_LENGTH_MARKERS)


_CONNECTION_ERRORS = (
    ConnectTimeoutError,
    ReadTimeoutError,
    EndpointConnectionError,
    ConnectionError,
)


def _classify(exc: Exception) -> Exception | None:
    """Map a transport exception to a typed error; None means re-raise as-is."""
    if isinstance(exc, EtchBIError):
        return exc
    if isinstance(exc, ClientError):
        error = exc.response.get("Error", {})
        code = str(error.get("Code") or "")
        message = str(error.get("Message") or exc)
        return _error_for_code(code, message)
    if isinstance(exc, _CONNECTION_ERRORS):
        return ModelTransientError(str(exc))
    if isinstance(exc, (NoCredentialsError, PartialCredentialsError)):
        return ModelRequestRejected(f"AWS credentials: {exc}")
    return None
