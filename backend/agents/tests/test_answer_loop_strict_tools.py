"""A strict function-calling route must not turn optional fields into junk.

On a strict route the model emits EVERY schema property, so the transport
makes optional ones nullable and drops the nulls it gets back. These tests
drive the real wire path (payload build, SSE stream, null restore) into the
real `AnswerLoop` with only the HTTP transport faked.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import date
from typing import Any

import httpx
import pytest

from backend.agents.answer_loop import AnswerLoop
from backend.agents.model_client import ToolCall, TurnResponse
from backend.agents.opper_client import OpperChatClient
from backend.agents.tests.test_answer_loop import (
    AUGUST,
    SLOT_SQL,
    VIEW_ROWS,
    Pool,
    _context,
    _Publisher,
    _report_call,
    _response,
    _run,
    _tool_result_json,
    _view,
)
from backend.query.period_slots import FixedPeriod
from backend.shared.config import get_settings


class _WireClient:
    """A loop-facing model client that talks to the real Opper chat client."""

    def __init__(self, chat: OpperChatClient) -> None:
        self._chat = chat
        self._tool_config: dict[str, Any] | None = None

    def set_tool_config(self, tool_config: dict[str, Any]) -> None:
        self._tool_config = tool_config

    def set_context_manifest(self, manifest: object, policy_version: str) -> None:
        del manifest, policy_version

    async def invoke_turn(
        self,
        *,
        system: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        purpose: str,
        conversation_id: str | None = None,
        on_text_delta: Any = None,
    ) -> TurnResponse:
        del purpose, conversation_id, on_text_delta
        completion = await self._chat.complete(
            system=system,
            messages=messages,
            tool_config=self._tool_config,
            reasoning_effort="none",
            session_id="s1",
        )
        return TurnResponse(
            text=completion.text,
            tool_calls=[
                ToolCall(call.tool_use_id, call.name, call.input)
                for call in completion.tool_calls
            ],
            stop_reason=completion.stop_reason,
        )


def _sse(arguments: dict[str, Any], name: str = "submit_report") -> bytes:
    chunk = {
        "choices": [
            {
                "delta": {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "call-1",
                            "function": {
                                "name": name,
                                "arguments": json.dumps(arguments),
                            },
                        }
                    ]
                },
                "finish_reason": "tool_calls",
            }
        ],
        "usage": {"prompt_tokens": 4, "completion_tokens": 1},
    }
    return f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode()


def test_a_strict_route_report_with_null_optionals_is_accepted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ETCHBI_MODEL_FAKE", "0")
    monkeypatch.setenv("ETCHBI_LLM_PROVIDER", "opper")
    monkeypatch.setenv("OPPER_API_KEY", "op_test_key")
    get_settings.cache_clear()
    sent_tools: list[dict[str, Any]] = []

    # What a strict route sends: every optional present, unused ones null.
    strict_report = {
        "title": None,
        "markdown": "Signups rose 10% in August.",
        "period": {**AUGUST, "preset": None},
        "views": [
            {
                "title": "Signups, August vs July",
                "sql": SLOT_SQL,
                "reading": "Signups rose 10% from July.",
                "chart": {
                    "type": "number",
                    "x": None,
                    "y": ["cur"],
                    "compare": "prev",
                    "detail": None,
                    "labels": None,
                    "y_format": None,
                    "detail_format": None,
                    "detail_sign": None,
                },
            }
        ],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode())
        if not sent_tools:
            sent_tools.extend(body["tools"])
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_sse(strict_report),
        )

    publisher = _Publisher()
    client = _WireClient(OpperChatClient(transport=httpx.MockTransport(handler)))
    events: list[Any] = []

    async def sink(event: Any) -> None:
        events.append(event)

    async def scenario() -> Any:
        loop = AnswerLoop(
            workspace_id=uuid.uuid4(),
            connection_id=uuid.uuid4(),
            dataset_id=uuid.uuid4(),
            conversation_id=uuid.uuid4(),
            client=client,  # type: ignore[arg-type]
            customer_pool=Pool(VIEW_ROWS),
            event_sink=sink,
            compiled_context=_context(),
            report_publisher=publisher,
            relation=("public", "t"),
            model_retry_base_delay_seconds=0,
        )
        return await loop.run("What was revenue?")

    try:
        result = asyncio.run(scenario())
    finally:
        get_settings.cache_clear()

    # The wire schema told the model it may send null for what it does not use.
    report_tool = next(
        t for t in sent_tools if t["function"]["name"] == "submit_report"
    )
    preset = report_tool["function"]["parameters"]["properties"]["period"][
        "properties"
    ]["preset"]
    assert "null" in preset["type"]
    # And the nulls never reached validation: the report published first time.
    assert result.terminal_reason == "submit_report"
    ((period, _window, views),) = publisher.calls
    assert period == FixedPeriod(start=date(2026, 8, 1), end=date(2026, 9, 1))
    assert len(views) == 1


def test_a_forced_filled_preset_beside_fixed_dates_is_still_rejected() -> None:
    # Guardrail unchanged: a real conflicting value (not a null) still goes
    # back to the model, so the adapter hides nothing the validator decides.
    publisher = _Publisher()
    _result, _events, client, _pool = asyncio.run(
        _run(
            [
                _response(
                    "",
                    _report_call(
                        views=[_view()],
                        period={**AUGUST, "preset": "last_month"},
                    ),
                ),
                _response("", _report_call(views=[_view()])),
            ],
            Pool(VIEW_ROWS),
            report_publisher=publisher,
            relation=("public", "t"),
        )
    )
    assert "preset" in _tool_result_json(client.calls[1])["error"]
