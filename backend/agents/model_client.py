"""The model-call surface shared by the answer loop and its callers.

Types and protocols for one model turn, the canvas-tool outcome the answer loop
relays, and the factory that picks the production (Opper) or hermetic client.
Nothing here judges what the model says (ADR 0024).
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

from backend.agents.fake_runtime import (
    messages_include_tool_results,
    record_fake_llm_call,
)
from backend.agents.runtime import AgentRole, llm_backend
from backend.models.skill_loader import LATEST_SKILL_VERSIONS
from backend.query.pool import SupportsQueryExecutor as SupportsQueryExecutor
from backend.shared.sse_events import TypedSSEEvent

#: The instructions the answer loop runs on, as recorded on every model call.
MODEL_SKILL_ROLE = "answer"
MODEL_SKILL_VERSION = LATEST_SKILL_VERSIONS[MODEL_SKILL_ROLE]


@dataclass(frozen=True, slots=True)
class CanvasToolOutcome:
    #: Returned to the model so it can decide what to do next.
    result: dict[str, Any]
    #: Shown to the user as prose. Server-authored: a sentence claiming a
    #: mutation must never be the model's paraphrase of one.
    markdown: str = ""
    follow_ups: tuple[dict[str, object], ...] = ()
    #: Ends the turn once relayed — a preview is a question to the user, not a
    #: cue for the model to keep working.
    terminal: bool = False
    #: Server-authored, typed, never user text; stamped on the call's telemetry.
    diagnostics: dict[str, Any] | None = None
    #: Exact persisted operation when this tool successfully changes the canvas.
    operation_id: uuid.UUID | None = None


class SupportsCanvasTool(Protocol):
    """Applies one canvas tool the model chose, and says what happened.

    Injected rather than imported so the loop stays ignorant of reports,
    storage and permissions. The handler owns authorization, target resolution
    and mutation policy; the loop only relays the outcome.
    """

    async def __call__(
        self, tool: str, arguments: dict[str, Any]
    ) -> CanvasToolOutcome: ...


@dataclass(frozen=True, slots=True)
class ToolCall:
    tool_use_id: str
    name: str
    input: dict[str, Any]


@dataclass(frozen=True, slots=True)
class TurnResponse:
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    stop_reason: str | None = None
    reasoning: str = ""
    llm_call_id: uuid.UUID | None = None


EventSink = Callable[[TypedSSEEvent], Awaitable[None] | None]


class SupportsInsightInvoke(Protocol):
    async def invoke_turn(
        self,
        *,
        system: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        purpose: str,
        conversation_id: str | None = None,
        on_text_delta: Any = None,
    ) -> TurnResponse: ...


class FakeInsightClient:
    """The hermetic model (`ETCHBI_MODEL_FAKE=1`): one smoke query, then submit."""

    def __init__(
        self,
        workspace_id: uuid.UUID,
        *,
        turn_id: uuid.UUID | None = None,
        context_manifest: dict[str, object] | None = None,
        context_policy_version: str | None = None,
    ) -> None:
        self._workspace_id = workspace_id
        self._turn_id = turn_id
        self._context_manifest = context_manifest or {}
        self._context_policy_version = context_policy_version
        self._tool_config: dict[str, Any] | None = None

    def set_context_manifest(
        self,
        manifest: dict[str, object],
        policy_version: str,
    ) -> None:
        self._context_manifest = manifest
        self._context_policy_version = policy_version

    def set_tool_config(self, tool_config: dict[str, Any]) -> None:
        self._tool_config = tool_config

    async def invoke_turn(
        self,
        *,
        system: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        purpose: str,
        conversation_id: str | None = None,
        on_text_delta: Any = None,
    ) -> TurnResponse:
        del on_text_delta
        started_at = datetime.now(UTC)
        sql = "SELECT 1 AS smoke_test_ok"
        if messages_include_tool_results(messages):
            response = TurnResponse(
                text="",
                tool_calls=[
                    ToolCall(
                        tool_use_id="fake-submit-1",
                        name="submit_answer",
                        input={
                            "markdown": (
                                "Sample smoke answer: the dataset is reachable and"
                                " returned rows.\n\n[[visual:answer]]"
                            ),
                            "visuals": [
                                {
                                    "id": "answer",
                                    "title": "Smoke test",
                                    "sql": sql,
                                    "chart": {"type": "table"},
                                }
                            ],
                        },
                    )
                ],
                stop_reason="tool_use",
            )
        else:
            response = TurnResponse(
                text="",
                tool_calls=[
                    ToolCall(
                        tool_use_id="fake-sql-1",
                        name="run_sql",
                        input={"sql": sql, "purpose": "Smoke-test the dataset"},
                    )
                ],
                stop_reason="tool_use",
            )

        try:
            await record_fake_llm_call(
                workspace_id=self._workspace_id,
                system=system,
                purpose=purpose,
                conversation_id=conversation_id,
                tool_calls=[
                    {"name": tool_call.name, "input": tool_call.input}
                    for tool_call in response.tool_calls
                ],
                output=response.text or None,
                skill_role=MODEL_SKILL_ROLE,
                skill_version=MODEL_SKILL_VERSION,
                started_at=started_at,
                turn_id=self._turn_id,
                context_manifest=self._context_manifest,
                context_policy_version=self._context_policy_version,
            )
        except Exception:
            pass

        return response


async def build_insight_client(
    workspace_id: uuid.UUID,
    *,
    turn_id: uuid.UUID | None = None,
    context_manifest: dict[str, object] | None = None,
    context_policy_version: str | None = None,
) -> SupportsInsightInvoke:
    if llm_backend() == "fake":
        return FakeInsightClient(
            workspace_id=workspace_id,
            turn_id=turn_id,
            context_manifest=context_manifest,
            context_policy_version=context_policy_version,
        )
    # Local imports: chat_clients and opper_client import this module.
    from backend.agents.chat_clients import build_chat_client_for, pricing_version_for
    from backend.agents.model_config import resolve_model_config
    from backend.agents.opper_client import OpperInsightClient

    config = await resolve_model_config(workspace_id)
    return OpperInsightClient(
        workspace_id,
        chat=build_chat_client_for(config, AgentRole.INSIGHT),
        reasoning_effort=config.reasoning_effort or "none",
        pricing_version=pricing_version_for(config),
        prices=config.prices,
        turn_id=turn_id,
        context_manifest=context_manifest,
        context_policy_version=context_policy_version,
    )
