"""OpenAI-compatible Chat Completions over HTTP (streaming).

One client for any server that speaks `POST {base}/chat/completions` as SSE:
OpenAI, Azure OpenAI, OpenRouter, Opper, vLLM, Ollama and gateways. Opper is a
preset of it: the Opper headers and cost/trace parsing run only when `opper`
is set. Retries, timeouts, error classification and the stream assembler are
the Opper transport's code, moved here unchanged.
"""

from __future__ import annotations

import asyncio
import json
import logging
import random
import uuid
from collections.abc import Awaitable, Callable, Mapping
from decimal import Decimal
from typing import Any, Literal

import httpx

from backend.agents.call_timing import CallTiming
from backend.agents.openai_compat_client import (
    CompatCompletion,
    CompatToolCall,
    openai_messages_from_converse,
    openai_tool_choice_from_converse,
    openai_tools_from_converse,
    restore_completion_optionals,
    tokens_from_openai_usage,
)
from backend.agents.runtime import (
    MAX_ATTEMPTS,
    AgentRole,
    deadline_for,
    function_name_for,
    opper_tags,
    parse_retry_after,
    retry_delay_seconds,
)
from backend.shared.errors import (
    ContextLengthExceeded,
    ModelConfigurationError,
    ModelRateLimitError,
    ModelRequestRejected,
    ModelTransientError,
)

logger = logging.getLogger(__name__)

RETRYABLE_STATUS = frozenset({408, 429, 500, 502, 503, 504})
TextDeltaHandler = Callable[[str], Awaitable[None] | None]

AuthStyle = Literal["bearer", "api-key", "none"]

# The adapter owns these request fields; extra_body cannot replace them.
_PROTECTED_BODY_KEYS = frozenset({"model", "messages", "tools", "stream"})


class _StreamOptionsRejected(Exception):
    """Internal control flow: the server refused `stream_options` (a 400)."""


class OpenAICompatHttpClient:
    def __init__(
        self,
        *,
        model_id: str,
        url: str,
        max_tokens: int,
        role: AgentRole = AgentRole.INSIGHT,
        api_key: str | None = None,
        auth_style: AuthStyle = "bearer",
        strict_tools: bool = True,
        extra_body: Mapping[str, Any] | None = None,
        opper: bool = False,
        project_id: str | None = None,
        transport: httpx.BaseTransport | httpx.AsyncBaseTransport | None = None,
        sleep: Any = None,
        timeout: float | None = None,
        rng: random.Random | None = None,
    ) -> None:
        # An empty key means "no key stored": complete() refuses to call
        # (unless auth_style is "none"), it never falls back to another key.
        self._model_id = model_id
        self._url = url
        self._token = api_key or ""
        self._auth_style = auth_style
        self._max_tokens = max_tokens
        self._strict_tools = strict_tools
        self._extra_body = dict(extra_body or {})
        self._opper = opper
        self._project_id = project_id
        self._timeout = float(timeout if timeout is not None else deadline_for(role))
        self._transport = transport
        self._sleep = sleep or asyncio.sleep
        self._role = role
        self._rng = rng or random.Random()
        # Set once a server rejects stream_options; then never sent again.
        self._stream_options_rejected = False

    @property
    def model_id(self) -> str:
        return self._model_id

    async def complete(
        self,
        *,
        system: Any,
        messages: Any,
        tool_config: Any,
        reasoning_effort: str | None,
        session_id: str,
        function_name: str | None = None,
        parent_span_id: str | None = None,
        tags: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
        on_text_delta: TextDeltaHandler | None = None,
        timing: CallTiming | None = None,
        **_kwargs: Any,
    ) -> CompatCompletion:
        if self._auth_style != "none" and not self._token:
            if self._opper:
                raise ValueError(
                    "OPPER_API_KEY is required when ETCHBI_LLM_PROVIDER=opper"
                )
            raise ModelConfigurationError(
                "No API key is stored for this model provider."
            )
        payload: dict[str, Any] = {
            "model": self._model_id,
            "messages": openai_messages_from_converse(system, messages),
            "max_tokens": self._max_tokens,
            "stream": True,
        }
        if not self._stream_options_rejected:
            payload["stream_options"] = {"include_usage": True}
        payload.update(_reasoning_payload(reasoning_effort))
        for key, value in self._extra_body.items():
            if key in _PROTECTED_BODY_KEYS:
                logger.warning(
                    "Ignored an extra request field the adapter owns",
                    extra={"field": key},
                )
                continue
            payload[key] = value
        if self._stream_options_rejected:
            payload.pop("stream_options", None)
        tools = openai_tools_from_converse(tool_config, strict=self._strict_tools)
        if tools:
            payload["tools"] = tools
            choice = openai_tool_choice_from_converse(tool_config)
            if choice is not None:
                payload["tool_choice"] = choice
        name = function_name or function_name_for(self._role)
        request_id = idempotency_key or str(uuid.uuid4())
        headers: dict[str, str] = {}
        if self._auth_style == "bearer":
            headers["Authorization"] = f"Bearer {self._token}"
        elif self._auth_style == "api-key":
            headers["api-key"] = self._token
        headers["Content-Type"] = "application/json"
        headers["Accept"] = "text/event-stream"
        if self._opper:
            headers["X-Opper-Name"] = name[:128]
            headers["Idempotency-Key"] = request_id
            tag_values = dict(tags or {})
            header_tags = opper_tags(
                project_id=self._project_id,
                workspace_id=tag_values.get("workspace"),
                purpose=tag_values.get("purpose"),
                role=self._role,
            )
            if header_tags:
                headers["X-Opper-Tags"] = header_tags
            if parent_span_id:
                headers["X-Opper-Parent-Span-Id"] = parent_span_id
        try:
            completion = await self._post(
                headers, payload, session_id, on_text_delta, timing
            )
        except _StreamOptionsRejected:
            logger.info("Model server rejected stream_options; retrying without it")
            self._stream_options_rejected = True
            payload.pop("stream_options", None)
            completion = await self._post(
                headers, payload, session_id, on_text_delta, timing
            )
        # Strict routes made every optional argument nullable; hand back the
        # fields as absent.
        if self._strict_tools:
            return restore_completion_optionals(completion, tool_config)
        return completion

    async def _post(
        self,
        headers: Mapping[str, str],
        payload: Mapping[str, Any],
        session_id: str,
        on_text_delta: TextDeltaHandler | None,
        timing: CallTiming | None,
    ) -> CompatCompletion:
        last_error: Exception | None = None
        async with httpx.AsyncClient(
            timeout=self._timeout,
            transport=self._transport,  # type: ignore[arg-type]
        ) as client:
            for attempt in range(MAX_ATTEMPTS):
                if timing is not None:
                    timing.start_attempt()
                    timing.attempts = attempt + 1
                retry_after: float | None = None
                try:
                    # httpx applies its timeout to each read, so a stream that
                    # trickles bytes never trips it: the wall clock bounds the
                    # whole attempt, request and stream together.
                    async with (
                        asyncio.timeout(self._timeout),
                        client.stream(
                            "POST", self._url, headers=dict(headers), json=payload
                        ) as response,
                    ):
                        if response.status_code in RETRYABLE_STATUS:
                            retry_after = parse_retry_after(
                                response.headers.get("retry-after")
                            )
                            failure = _error_for_body(
                                response.status_code, await response.aread()
                            )
                            if isinstance(failure, ContextLengthExceeded):
                                raise failure
                            last_error = failure
                        elif response.status_code >= 400:
                            body = await response.aread()
                            if (
                                response.status_code == 400
                                and "stream_options" in payload
                                and b"stream_options" in body.lower()
                            ):
                                raise _StreamOptionsRejected()
                            raise _error_for_body(response.status_code, body)
                        else:
                            return await _consume_stream(
                                response,
                                on_text_delta,
                                timing,
                                opper=self._opper,
                            )
                    if attempt + 1 >= MAX_ATTEMPTS:
                        raise last_error or ModelTransientError(
                            "EtchBI model request failed"
                        )
                    await self._sleep(
                        retry_delay_seconds(
                            attempt,
                            retry_after=retry_after,
                            rng=self._rng,
                        )
                    )
                except asyncio.CancelledError:
                    raise
                except TimeoutError as exc:
                    logger.warning(
                        "Model call attempt timed out",
                        extra={
                            "conversation_id": session_id,
                            "attempt": attempt + 1,
                            "timeout_seconds": self._timeout,
                        },
                    )
                    last_error = ModelTransientError(
                        f"The model did not answer within {self._timeout:g} seconds."
                    )
                    if attempt + 1 >= MAX_ATTEMPTS:
                        raise last_error from exc
                    await self._sleep(retry_delay_seconds(attempt, rng=self._rng))
                except httpx.HTTPError as exc:
                    last_error = ModelTransientError(str(exc))
                    if attempt + 1 >= MAX_ATTEMPTS:
                        raise last_error from exc
                    await self._sleep(retry_delay_seconds(attempt, rng=self._rng))
        raise last_error or ModelTransientError("EtchBI model request failed")


def _error_for_body(status_code: int, body: bytes) -> Exception:
    """Classify a provider HTTP error honestly.

    Rate limits, timeouts (408) and 5xx are transient and retried. Any other 4xx
    is the provider refusing this request; retrying cannot help, so it is
    `ModelRequestRejected` with the provider's own text kept for logs and trace.
    """
    text = body.decode("utf-8", "replace")[:500]
    lowered = text.casefold()
    if "context" in lowered and "length" in lowered:
        return ContextLengthExceeded(text)
    if status_code == 429:
        return ModelRateLimitError(text or f"model HTTP {status_code}")
    if 400 <= status_code < 500 and status_code != 408:
        return ModelRequestRejected(f"model HTTP {status_code}: {text}")
    return ModelTransientError(f"model HTTP {status_code}: {text}")


async def _consume_stream(
    response: httpx.Response,
    on_text_delta: TextDeltaHandler | None,
    timing: CallTiming | None = None,
    *,
    opper: bool = False,
) -> CompatCompletion:
    assembler = _StreamAssembler(opper=opper)
    header_cost = (
        _decimal_or_none(response.headers.get("x-opper-cost")) if opper else None
    )
    try:
        async for line in response.aiter_lines():
            if not line:
                continue
            if not line.startswith("data:"):
                continue
            if timing is not None:
                timing.mark_byte()
            payload = line[5:].strip()
            if payload == "[DONE]":
                if timing is not None:
                    timing.mark_end()
                break
            try:
                chunk = json.loads(payload)
            except ValueError as exc:
                raise ModelTransientError("malformed model stream event") from exc
            if not isinstance(chunk, dict):
                raise ModelTransientError("malformed model stream event")
            await assembler.add(chunk, on_text_delta, timing)
        if timing is not None:
            timing.mark_end()
    except httpx.HTTPError as exc:
        raise ModelTransientError(str(exc)) from exc
    completion = assembler.finish()
    if header_cost is not None and completion.cost_usd is None:
        return CompatCompletion(
            text=completion.text,
            tool_calls=completion.tool_calls,
            stop_reason=completion.stop_reason,
            tokens=completion.tokens,
            reasoning="",
            resolved_model=completion.resolved_model,
            trace_uuid=completion.trace_uuid,
            cost_usd=header_cost,
            guards=completion.guards,
        )
    return completion


class _StreamAssembler:
    def __init__(self, *, opper: bool = False) -> None:
        self._opper = opper
        self._text: list[str] = []
        self._finish = ""
        self._usage: dict[str, Any] | None = None
        self._model: str | None = None
        self._trace: str | None = None
        self._cost: Decimal | None = None
        self._guards: tuple[dict[str, Any], ...] = ()
        self._tools: dict[int, dict[str, str]] = {}

    async def add(
        self,
        chunk: Mapping[str, Any],
        on_text_delta: TextDeltaHandler | None,
        timing: CallTiming | None = None,
    ) -> None:
        if chunk.get("model"):
            self._model = str(chunk["model"])
        usage = chunk.get("usage")
        if isinstance(usage, dict):
            self._usage = dict(usage)
            # OpenRouter reports the call's cost in the final usage object.
            usage_cost = _decimal_or_none(usage.get("cost"))
            if usage_cost is not None:
                self._cost = usage_cost
            if timing is not None:
                details = usage.get("completion_tokens_details")
                if isinstance(details, dict):
                    timing.set_reasoning_tokens(details.get("reasoning_tokens"))
        if self._opper:
            cost = _decimal_or_none(chunk.get("cost"))
            if cost is not None:
                self._cost = cost
            meta = chunk.get("meta")
            if isinstance(meta, dict):
                if meta.get("trace_uuid"):
                    self._trace = str(meta["trace_uuid"])
                guards = meta.get("guards")
                if isinstance(guards, list):
                    self._guards = tuple(
                        item for item in guards if isinstance(item, dict)
                    )
        choices = chunk.get("choices")
        if not isinstance(choices, list) or not choices:
            return
        first = choices[0]
        if not isinstance(first, dict):
            return
        finish = first.get("finish_reason")
        if isinstance(finish, str) and finish:
            self._finish = finish
        delta = first.get("delta") if isinstance(first.get("delta"), dict) else {}
        message = first.get("message") if isinstance(first.get("message"), dict) else {}
        if timing is not None and isinstance(delta, dict):
            has_reasoning = bool(delta.get("reasoning_content")) or bool(
                delta.get("reasoning")
            )
            if has_reasoning:
                timing.mark_reasoning()
        if isinstance(delta, dict):
            delta.pop("reasoning_content", None)
            delta.pop("reasoning", None)
        if isinstance(message, dict):
            message = {
                key: value
                for key, value in message.items()
                if key not in {"reasoning_content", "reasoning"}
            }
        content = delta.get("content") if isinstance(delta, dict) else None
        if content is None and isinstance(message, dict):
            content = message.get("content")
        if isinstance(content, str) and content:
            if timing is not None:
                timing.mark_content()
            self._text.append(content)
            if on_text_delta is not None:
                result = on_text_delta(content)
                if asyncio.iscoroutine(result):
                    await result
        tool_deltas = []
        if isinstance(delta, dict) and isinstance(delta.get("tool_calls"), list):
            tool_deltas = delta["tool_calls"]
        elif isinstance(message, dict) and isinstance(message.get("tool_calls"), list):
            tool_deltas = message["tool_calls"]
        if timing is not None and tool_deltas:
            timing.mark_content()
        for raw in tool_deltas:
            if not isinstance(raw, dict):
                continue
            index = int(raw.get("index") or 0)
            bucket = self._tools.setdefault(
                index, {"id": "", "name": "", "arguments": ""}
            )
            if raw.get("id"):
                bucket["id"] = str(raw["id"])
            function = raw.get("function")
            if isinstance(function, dict):
                if function.get("name"):
                    bucket["name"] = str(function["name"])
                if function.get("arguments"):
                    bucket["arguments"] += str(function["arguments"])

    def finish(self) -> CompatCompletion:
        tool_calls: list[CompatToolCall] = []
        for index in sorted(self._tools):
            bucket = self._tools[index]
            arguments: dict[str, Any]
            raw_args = bucket["arguments"]
            try:
                parsed = json.loads(raw_args) if raw_args else {}
            except ValueError:
                parsed = {}
            arguments = parsed if isinstance(parsed, dict) else {}
            tool_calls.append(
                CompatToolCall(
                    tool_use_id=bucket["id"] or str(uuid.uuid4()),
                    name=bucket["name"],
                    input=arguments,
                )
            )
        text = "".join(self._text)
        if self._usage is None and not text and not tool_calls:
            raise ModelTransientError("empty model stream")
        return CompatCompletion(
            text=text,
            tool_calls=tuple(tool_calls),
            stop_reason=_STOP_REASON.get(self._finish, self._finish or "end_turn"),
            tokens=tokens_from_openai_usage(self._usage),
            reasoning="",
            resolved_model=self._model,
            trace_uuid=self._trace,
            cost_usd=self._cost,
            guards=self._guards,
        )


def _decimal_or_none(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except Exception:
        return None


_STOP_REASON = {
    "stop": "end_turn",
    "tool_calls": "tool_use",
    "length": "max_tokens",
}


def _reasoning_payload(reasoning_effort: str | None) -> dict[str, Any]:
    effort = (reasoning_effort or "").strip().lower()
    if effort in {"", "none"}:
        return {}
    return {"reasoning_effort": effort}
