from __future__ import annotations

import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from backend.shared.errors import Surface

__all__ = [
    "SSEEvent",
    "ThinkingTraceEntry",
    "Heartbeat",
    "QueryStarted",
    "QueryCompleted",
    "QueryFailed",
    "AskClarificationStarted",
    "ProseChunk",
    "Widget",
    "FollowUpItem",
    "FollowUps",
    "DashboardOpApplied",
    "Done",
    "Error",
    "SSEPayload",
    "SSE_PAYLOAD_MODELS",
    "TypedSSEEvent",
]


class SSEEvent(StrEnum):
    THINKING_TRACE_ENTRY = "thinking_trace_entry"
    HEARTBEAT = "heartbeat"
    QUERY_STARTED = "query_started"
    QUERY_COMPLETED = "query_completed"
    QUERY_FAILED = "query_failed"
    ASK_CLARIFICATION_STARTED = "ask_clarification_started"
    PROSE_CHUNK = "prose_chunk"
    WIDGET = "widget"
    FOLLOW_UPS = "follow_ups"
    DASHBOARD_OP_APPLIED = "dashboard_op_applied"
    DONE = "done"
    ERROR = "error"


class ThinkingTraceEntry(BaseModel):
    text: str
    # True when `text` is one provider token delta that continues the narration
    # block already streaming, rather than a complete curated entry. Consumers
    # append deltas to the open block; a non-delta entry always starts its own.
    delta: bool = False


class Heartbeat(BaseModel):
    pass


class QueryStarted(BaseModel):
    query_id: str
    sql: str
    purpose: str


class QueryCompleted(BaseModel):
    query_id: str
    row_count: int
    duration_ms: int
    result_sample: list[dict[str, Any]] = Field(default_factory=list)


class QueryFailed(BaseModel):
    query_id: str
    duration_ms: int
    error_code: str
    message: str


class AskClarificationStarted(BaseModel):
    question_id: str | None = None
    question: str
    options: list[str] = Field(default_factory=list)


class ProseChunk(BaseModel):
    markdown: str


class Widget(BaseModel):
    spec: dict[str, Any]
    #: The answer visual the spec draws (`[[visual:<id>]]` in the markdown).
    visual_id: str | None = None


class FollowUpItem(BaseModel):
    label: str
    prefill: str


class FollowUps(BaseModel):
    items: list[FollowUpItem] = Field(default_factory=list)


class DashboardOpApplied(BaseModel):
    """A report operation the answer turn applied to the canvas. ``operation_id``
    is the persisted ``dashboard_operations`` row, ``undoable`` whether it can be
    undone, and ``summary`` its compact timeline copy."""

    op: Literal["report_built", "report_edited"]
    operation_id: uuid.UUID | None = None
    undoable: bool = False
    summary: str | None = None


class Done(BaseModel):
    model_config = ConfigDict(extra="forbid")

    turn_id: uuid.UUID | None = None
    state: Literal["complete", "incomplete"] | None = None
    # Chat Insight `done` stamps the same Keep decision POST /keep uses, so
    # the answer card can enable Keep without a follow-up GET / reload.
    # Other surfaces omit both fields (exclude_none).
    keep_eligible: bool | None = None
    keep_ineligible_reason: str | None = None
    # Keep's decision per visual of the answer, by visual id, each
    # `{eligible, reason}`. The answer visual's entry equals the two fields above.
    visual_keep: dict[str, dict[str, object]] | None = None
    # Exact persisted dashboard operations applied by this completed assistant
    # turn, including successful direct canvas tools.
    operation_ids: list[uuid.UUID] | None = None


class Error(BaseModel):
    code: str
    message: str
    surface: Surface


type SSEPayload = (
    ThinkingTraceEntry
    | Heartbeat
    | QueryStarted
    | QueryCompleted
    | QueryFailed
    | AskClarificationStarted
    | ProseChunk
    | Widget
    | FollowUps
    | DashboardOpApplied
    | Done
    | Error
)

SSE_PAYLOAD_MODELS = {
    SSEEvent.THINKING_TRACE_ENTRY: ThinkingTraceEntry,
    SSEEvent.HEARTBEAT: Heartbeat,
    SSEEvent.QUERY_STARTED: QueryStarted,
    SSEEvent.QUERY_COMPLETED: QueryCompleted,
    SSEEvent.QUERY_FAILED: QueryFailed,
    SSEEvent.ASK_CLARIFICATION_STARTED: AskClarificationStarted,
    SSEEvent.PROSE_CHUNK: ProseChunk,
    SSEEvent.WIDGET: Widget,
    SSEEvent.FOLLOW_UPS: FollowUps,
    SSEEvent.DASHBOARD_OP_APPLIED: DashboardOpApplied,
    SSEEvent.DONE: Done,
    SSEEvent.ERROR: Error,
}


@dataclass(frozen=True, slots=True)
class TypedSSEEvent:
    event: SSEEvent
    payload: SSEPayload

    def __post_init__(self) -> None:
        expected_model = SSE_PAYLOAD_MODELS[self.event]
        if not isinstance(self.payload, expected_model):
            raise TypeError(
                f"{self.event.value} requires payload {expected_model.__name__}, "
                f"got {type(self.payload).__name__}",
            )
