from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import cast

import pytest

from backend.api.sse import event_stream
from backend.shared.errors import Surface
from backend.shared.sse_events import (
    SSE_PAYLOAD_MODELS,
    AskClarificationStarted,
    DashboardOpApplied,
    Done,
    Error,
    FollowUpItem,
    FollowUps,
    Heartbeat,
    ProseChunk,
    QueryCompleted,
    QueryFailed,
    QueryStarted,
    SSEEvent,
    ThinkingTraceEntry,
    TypedSSEEvent,
    Widget,
)


def shared_sse_events_path() -> Path:
    return Path(__file__).resolve().parents[3] / "shared" / "sse-events.json"


def load_shared_sse_events() -> list[str]:
    fixture = json.loads(shared_sse_events_path().read_text())
    return cast(list[str], fixture["events"])


def test_sse_event_enum_matches_shared_fixture() -> None:
    assert [event.value for event in SSEEvent] == load_shared_sse_events()


def test_every_event_has_a_payload_model() -> None:
    assert SSE_PAYLOAD_MODELS == {
        SSEEvent.THINKING_TRACE_ENTRY: ThinkingTraceEntry,
        SSEEvent.QUERY_STARTED: QueryStarted,
        SSEEvent.QUERY_COMPLETED: QueryCompleted,
        SSEEvent.QUERY_FAILED: QueryFailed,
        SSEEvent.ASK_CLARIFICATION_STARTED: AskClarificationStarted,
        SSEEvent.HEARTBEAT: Heartbeat,
        SSEEvent.PROSE_CHUNK: ProseChunk,
        SSEEvent.WIDGET: Widget,
        SSEEvent.FOLLOW_UPS: FollowUps,
        SSEEvent.DASHBOARD_OP_APPLIED: DashboardOpApplied,
        SSEEvent.DONE: Done,
        SSEEvent.ERROR: Error,
    }


@pytest.mark.asyncio
async def test_event_stream_serializes_one_of_each_event() -> None:
    events = [
        TypedSSEEvent(
            event=SSEEvent.THINKING_TRACE_ENTRY,
            payload=ThinkingTraceEntry(text="Planning the first query."),
        ),
        TypedSSEEvent(
            event=SSEEvent.QUERY_STARTED,
            payload=QueryStarted(
                query_id="query-1",
                sql="select * from revenue",
                purpose="Inspect revenue rows",
            ),
        ),
        TypedSSEEvent(
            event=SSEEvent.QUERY_COMPLETED,
            payload=QueryCompleted(
                query_id="query-1",
                row_count=42,
                duration_ms=180,
            ),
        ),
        TypedSSEEvent(
            event=SSEEvent.PROSE_CHUNK,
            payload=ProseChunk(markdown="Revenue increased week over week."),
        ),
        TypedSSEEvent(
            event=SSEEvent.WIDGET,
            payload=Widget(
                spec={
                    "widget": "prose",
                    "version": 1,
                    "markdown": "Revenue increased week over week.",
                },
            ),
        ),
        TypedSSEEvent(
            event=SSEEvent.FOLLOW_UPS,
            payload=FollowUps(
                items=[
                    FollowUpItem(
                        label="Break that down by region",
                        prefill="Break that down by region.",
                    )
                ]
            ),
        ),
        TypedSSEEvent(
            event=SSEEvent.DASHBOARD_OP_APPLIED,
            payload=DashboardOpApplied(
                op="report_edited",
                operation_id=uuid.UUID("22222222-2222-2222-2222-222222222222"),
                undoable=True,
                summary="Renamed the report to 'Executive revenue overview'",
            ),
        ),
        TypedSSEEvent(
            event=SSEEvent.DONE,
            payload=Done(),
        ),
        TypedSSEEvent(
            event=SSEEvent.ERROR,
            payload=Error(
                code="StatementTimeout",
                message="The query timed out.",
                surface=Surface.INLINE,
            ),
        ),
    ]

    response = event_stream(events)

    chunks: list[bytes] = []
    async for chunk in response.body_iterator:
        if isinstance(chunk, str):
            chunks.append(chunk.encode("utf-8"))
            continue

        chunks.append(bytes(chunk))

    body = b"".join(chunks).decode("utf-8")
    frames = body.strip().split("\n\n")

    assert response.media_type == "text/event-stream"
    assert len(frames) == len(events)

    for frame, expected in zip(frames, events, strict=True):
        lines = frame.splitlines()
        assert lines[0] == f"event: {expected.event.value}"
        actual_payload = json.loads(lines[1].removeprefix("data: "))
        expected_payload = expected.payload.model_dump(mode="json", exclude_none=True)
        assert actual_payload == expected_payload
