from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.engine import RowMapping

from backend.api.routes.feedback_helpers import compute_feedback_aggregate
from backend.models.schema import (
    conversation_turns_table,
    conversations_table,
    llm_calls_table,
)
from backend.observability.time_accounting import account_turn_time
from backend.permissions import DatasetAccess, resolve_authorized_conversation
from backend.permissions.resolver import Capability, resolve
from backend.shared.db import metadata_session
from backend.storage.feedback import list_for_turn

router = APIRouter(prefix="/api/conversations")


class TraceTokensResponse(BaseModel):
    input: int
    output: int
    cache_read: int
    cache_write: int


class TraceLlmCallResponse(BaseModel):
    turn_id: uuid.UUID | None
    purpose: str
    model_id: str
    skill_role: str | None
    skill_version: str | None
    tokens: TraceTokensResponse
    cost_usd_estimated: str
    usage_unknown: bool
    started_at: str | None
    completed_at: str | None
    context_manifest: dict[str, Any]
    context_policy_version: str | None
    reasoning_effort: str | None = None
    first_byte_ms: int | None = None
    first_reasoning_ms: int | None = None
    first_content_ms: int | None = None
    stream_end_ms: int | None = None
    reasoning_tokens: int | None = None
    transport_attempts: int | None = None
    tool_metadata: list[dict[str, Any]] = Field(default_factory=list)


class TraceFeedbackAggregateResponse(BaseModel):
    positive: int
    negative: int


class TraceFeedbackEntryResponse(BaseModel):
    submitted_by: uuid.UUID
    rating: int
    reason_code: str | None
    comment: str | None
    submitted_at: str


class TraceFeedbackResponse(BaseModel):
    aggregate: TraceFeedbackAggregateResponse
    entries: list[TraceFeedbackEntryResponse] | None


class TraceTimeAccountingResponse(BaseModel):
    span_ms: int
    model_ms: int
    sql_ms: int
    unexplained_ms: int
    calls_recorded: int
    calls_missing_timing: int


class TraceResponse(BaseModel):
    turn_id: uuid.UUID
    state: str
    thinking_trace: list[dict[str, Any]]
    sql_runs: list[dict[str, Any]]
    llm_calls: list[TraceLlmCallResponse]
    widget_spec: dict[str, Any] | None
    semantic_layer_version: str | None
    context_policy_version: str | None
    feedback: TraceFeedbackResponse
    time_accounting: TraceTimeAccountingResponse


@dataclass(frozen=True, slots=True)
class StoredTraceTurn:
    workspace_id: uuid.UUID
    dataset_id: uuid.UUID
    conversation_id: uuid.UUID
    turn_id: uuid.UUID
    request_turn_id: uuid.UUID | None
    state: str
    thinking_trace: list[dict[str, Any]]
    sql_runs: list[dict[str, Any]]
    widget_spec: dict[str, Any] | None
    semantic_layer_version: str | None
    context_policy_version: str | None


@router.get(
    "/{conversation_id}/turns/{turn_id}/trace",
    response_model=TraceResponse,
)
async def get_trace(
    conversation_id: uuid.UUID,
    turn_id: uuid.UUID,
    request: Request,
) -> TraceResponse:
    user_id = getattr(request.state, "user_id", None)
    workspace_id = getattr(request.state, "workspace_id", None)
    if user_id is None or workspace_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Assistant turn not found for workspace",
        )
    await resolve_authorized_conversation(
        workspace_id,
        user_id,
        conversation_id,
        DatasetAccess.VIEW,
        action="view_trace",
        turn_id=turn_id,
        required_turn_role="assistant",
        required_capability=Capability.VIEW_TRACE,
        route_category="turn",
    )
    trace_turn = await _load_trace_turn(conversation_id, turn_id)
    if trace_turn is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Trace turn not found for conversation",
        )

    llm_calls = await _load_llm_calls(
        conversation_id,
        trace_turn.workspace_id,
        request_turn_id=trace_turn.request_turn_id,
    )
    accounting = account_turn_time(llm_calls, trace_turn.sql_runs)
    time_accounting = TraceTimeAccountingResponse(
        span_ms=accounting.span_ms,
        model_ms=accounting.model_ms,
        sql_ms=accounting.sql_ms,
        unexplained_ms=accounting.unexplained_ms,
        calls_recorded=accounting.calls_recorded,
        calls_missing_timing=accounting.calls_missing_timing,
    )
    include_feedback_entries = await resolve(
        trace_turn.workspace_id,
        request.state.user_id,
        Capability.MANAGE_WORKSPACE,
    )
    return TraceResponse(
        turn_id=trace_turn.turn_id,
        state=trace_turn.state,
        thinking_trace=trace_turn.thinking_trace,
        sql_runs=trace_turn.sql_runs,
        llm_calls=llm_calls,
        widget_spec=trace_turn.widget_spec,
        semantic_layer_version=trace_turn.semantic_layer_version,
        context_policy_version=trace_turn.context_policy_version,
        feedback=await _load_feedback(
            trace_turn.workspace_id,
            trace_turn.turn_id,
            include_entries=include_feedback_entries,
        ),
        time_accounting=time_accounting,
    )


async def _load_trace_turn(
    conversation_id: uuid.UUID,
    turn_id: uuid.UUID,
) -> StoredTraceTurn | None:
    async with metadata_session() as session:
        row = await session.execute(
            sa.select(
                conversations_table.c.workspace_id,
                conversations_table.c.dataset_id,
                conversation_turns_table.c.conversation_id,
                conversation_turns_table.c.id,
                conversation_turns_table.c.sequence,
                conversation_turns_table.c.state,
                conversation_turns_table.c.thinking_trace,
                conversation_turns_table.c.sql_runs,
                conversation_turns_table.c.widget_spec,
                conversation_turns_table.c.semantic_layer_version,
                conversation_turns_table.c.context_policy_version,
            )
            .select_from(
                conversation_turns_table.join(
                    conversations_table,
                    conversation_turns_table.c.conversation_id
                    == conversations_table.c.id,
                )
            )
            .where(
                conversation_turns_table.c.conversation_id == conversation_id,
                conversation_turns_table.c.id == turn_id,
                conversation_turns_table.c.role == "assistant",
            )
        )
        mapping = row.mappings().one_or_none()
        request_turn_id = None
        if mapping is not None:
            request_turn_id = await session.scalar(
                sa.select(conversation_turns_table.c.id)
                .where(
                    conversation_turns_table.c.conversation_id == conversation_id,
                    conversation_turns_table.c.role == "user",
                    conversation_turns_table.c.sequence < mapping["sequence"],
                )
                .order_by(conversation_turns_table.c.sequence.desc())
                .limit(1)
            )

    if mapping is None:
        return None

    return StoredTraceTurn(
        workspace_id=mapping["workspace_id"],
        dataset_id=mapping["dataset_id"],
        conversation_id=mapping["conversation_id"],
        turn_id=mapping["id"],
        request_turn_id=request_turn_id,
        state=mapping["state"],
        thinking_trace=list(mapping["thinking_trace"]),
        sql_runs=list(mapping["sql_runs"]),
        widget_spec=mapping["widget_spec"],
        semantic_layer_version=mapping["semantic_layer_version"],
        context_policy_version=mapping["context_policy_version"],
    )


async def _load_llm_calls(
    conversation_id: uuid.UUID,
    workspace_id: uuid.UUID,
    *,
    request_turn_id: uuid.UUID | None,
) -> list[TraceLlmCallResponse]:
    async with metadata_session() as session:
        columns = (
            llm_calls_table.c.turn_id,
            llm_calls_table.c.purpose,
            llm_calls_table.c.model_id,
            llm_calls_table.c.skill_role,
            llm_calls_table.c.skill_version,
            llm_calls_table.c.prompt_token_count,
            llm_calls_table.c.completion_token_count,
            llm_calls_table.c.cache_read_token_count,
            llm_calls_table.c.cache_write_token_count,
            llm_calls_table.c.cost_usd_estimated,
            llm_calls_table.c.usage_unknown,
            llm_calls_table.c.started_at,
            llm_calls_table.c.completed_at,
            llm_calls_table.c.context_manifest,
            llm_calls_table.c.context_policy_version,
            llm_calls_table.c.reasoning_effort,
            llm_calls_table.c.first_byte_ms,
            llm_calls_table.c.first_reasoning_ms,
            llm_calls_table.c.first_content_ms,
            llm_calls_table.c.stream_end_ms,
            llm_calls_table.c.reasoning_token_count,
            llm_calls_table.c.transport_attempts,
            llm_calls_table.c.tool_metadata,
        )
        order_by = (
            llm_calls_table.c.started_at.asc(),
            llm_calls_table.c.created_at.asc(),
            llm_calls_table.c.id.asc(),
        )
        mappings: list[RowMapping] = []
        if request_turn_id is not None:
            rows = await session.execute(
                sa.select(*columns)
                .where(
                    llm_calls_table.c.turn_id == request_turn_id,
                    llm_calls_table.c.workspace_id == workspace_id,
                )
                .order_by(*order_by)
            )
            mappings = list(rows.mappings().all())
        if not mappings:
            assistant_count = await session.scalar(
                sa.select(sa.func.count())
                .select_from(conversation_turns_table)
                .where(
                    conversation_turns_table.c.conversation_id == conversation_id,
                    conversation_turns_table.c.role == "assistant",
                )
            )
            if assistant_count == 1:
                rows = await session.execute(
                    sa.select(*columns)
                    .where(
                        llm_calls_table.c.conversation_id == conversation_id,
                        llm_calls_table.c.workspace_id == workspace_id,
                        llm_calls_table.c.turn_id.is_(None),
                    )
                    .order_by(*order_by)
                )
                mappings = list(rows.mappings().all())

    return [
        TraceLlmCallResponse(
            turn_id=mapping["turn_id"],
            purpose=mapping["purpose"],
            model_id=mapping["model_id"],
            skill_role=mapping["skill_role"],
            skill_version=mapping["skill_version"],
            tokens=TraceTokensResponse(
                input=mapping["prompt_token_count"],
                output=mapping["completion_token_count"],
                cache_read=mapping["cache_read_token_count"],
                cache_write=mapping["cache_write_token_count"],
            ),
            cost_usd_estimated=_format_decimal(mapping["cost_usd_estimated"]),
            usage_unknown=bool(mapping["usage_unknown"]),
            started_at=_format_datetime(mapping["started_at"]),
            completed_at=_format_datetime(mapping["completed_at"]),
            context_manifest=dict(mapping["context_manifest"] or {}),
            context_policy_version=mapping["context_policy_version"],
            reasoning_effort=mapping["reasoning_effort"],
            first_byte_ms=mapping["first_byte_ms"],
            first_reasoning_ms=mapping["first_reasoning_ms"],
            first_content_ms=mapping["first_content_ms"],
            stream_end_ms=mapping["stream_end_ms"],
            reasoning_tokens=mapping["reasoning_token_count"],
            transport_attempts=mapping["transport_attempts"],
            tool_metadata=list(mapping["tool_metadata"] or []),
        )
        for mapping in mappings
    ]


async def _load_feedback(
    workspace_id: uuid.UUID,
    turn_id: uuid.UUID,
    *,
    include_entries: bool,
) -> TraceFeedbackResponse:
    rows = await list_for_turn(workspace_id, turn_id)
    positive, negative = compute_feedback_aggregate(rows)

    return TraceFeedbackResponse(
        aggregate=TraceFeedbackAggregateResponse(
            positive=positive,
            negative=negative,
        ),
        entries=(
            [
                TraceFeedbackEntryResponse(
                    submitted_by=row.submitted_by,
                    rating=row.rating,
                    reason_code=row.reason_code,
                    comment=row.comment,
                    submitted_at=_format_datetime(row.submitted_at) or "",
                )
                for row in rows
            ]
            if include_entries
            else None
        ),
    )


def _format_decimal(value: Decimal) -> str:
    return format(value, "f")


def _format_datetime(value: datetime | None) -> str | None:
    if value is None:
        return None
    utc_value = value.astimezone(UTC)
    return utc_value.isoformat().replace("+00:00", "Z")
