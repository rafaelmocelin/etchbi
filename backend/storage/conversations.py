from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Literal, cast

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.schema import (
    ConversationRecord,
    ConversationTurnRecord,
    conversation_turns_table,
    conversations_table,
    datasets_table,
)
from backend.shared.db import metadata_session
from backend.shared.jsonable import json_safe
from backend.shared.retention import RESTORE_WINDOW
from backend.storage.report_visibility import conversation_visible

TurnState = Literal["streaming", "complete", "incomplete"]
TurnRole = Literal["user", "assistant"]
SeededMode = Literal["open", "regenerate"]
RestoreResult = Literal["restored", "not_found", "expired"]
# The surface that produced a turn. None is the conversation's own surface —
# chat, or the authoring panel. "tile_build" is an Insight turn a dashboard
# build ran for one tile, kept in the dashboard's authoring conversation so the
# tile has a durable trace, and read past by every surface that renders the
# dialogue itself.
TurnOrigin = Literal["tile_build"]


@dataclass(frozen=True, slots=True)
class StoredConversation:
    id: uuid.UUID
    workspace_id: uuid.UUID
    dataset_id: uuid.UUID
    title: str | None
    soft_deleted_at: datetime | None
    created_at: datetime
    archived_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class StoredConversationTurn:
    id: uuid.UUID
    conversation_id: uuid.UUID
    sequence: int
    role: TurnRole
    content: str | None
    sql_runs: list[dict[str, object]]
    widget_spec: dict[str, object] | None
    semantic_layer_version: str | None
    context_policy_version: str | None
    seeded_from_pin_id: uuid.UUID | None
    seeded_mode: SeededMode | None
    thinking_trace: list[dict[str, object]]
    follow_ups: list[dict[str, object]]
    state: TurnState
    origin: TurnOrigin | None
    created_at: datetime
    #: The answer's visuals in order; `None` for a turn written before visual blocks.
    visuals: list[dict[str, object]] | None = None
    operation_ids: list[uuid.UUID] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class UserTurnDraft:
    content: str
    state: TurnState = "complete"
    seeded_from_pin_id: uuid.UUID | None = None
    seeded_mode: SeededMode | None = None


@dataclass(frozen=True, slots=True)
class AssistantTurnDraft:
    content: str | None
    sql_runs: list[dict[str, object]]
    widget_spec: dict[str, object] | None
    thinking_trace: list[dict[str, object]]
    state: TurnState
    follow_ups: list[dict[str, object]] = field(default_factory=list)
    seeded_from_pin_id: uuid.UUID | None = None
    seeded_mode: SeededMode | None = None
    semantic_layer_version: str | None = None
    context_policy_version: str | None = None
    origin: TurnOrigin | None = None
    visuals: list[dict[str, object]] | None = None
    operation_ids: list[uuid.UUID] = field(default_factory=list)


async def create_conversation(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
) -> StoredConversation:
    async with metadata_session() as session:
        dataset_exists = await session.scalar(
            sa.select(sa.literal(True)).where(
                datasets_table.c.workspace_id == workspace_id,
                datasets_table.c.id == dataset_id,
            )
        )
        if dataset_exists is None:
            raise ValueError("Dataset not found for workspace.")

        model = ConversationRecord(
            workspace_id=workspace_id,
            dataset_id=dataset_id,
        )
        session.add(model)
        await session.commit()
        await session.refresh(model)

    return _to_stored_conversation(model)


async def get_conversation(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
) -> StoredConversation | None:
    async with metadata_session() as session:
        row = await session.execute(
            sa.select(ConversationRecord).where(
                conversations_table.c.workspace_id == workspace_id,
                conversations_table.c.id == conversation_id,
                conversations_table.c.soft_deleted_at.is_(None),
            )
        )
        model = row.scalar_one_or_none()

    if model is None:
        return None

    return _to_stored_conversation(model)


async def list_for_dataset(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    *,
    user_id: uuid.UUID | None = None,
    include_deleted: bool = False,
    include_archived: bool = False,
) -> list[StoredConversation]:
    async with metadata_session() as session:
        statement = sa.select(ConversationRecord).where(
            conversations_table.c.workspace_id == workspace_id,
            conversations_table.c.dataset_id == dataset_id,
            conversation_visible(workspace_id, user_id),
        )
        if not include_deleted:
            statement = statement.where(conversations_table.c.soft_deleted_at.is_(None))
        if not include_archived:
            statement = statement.where(conversations_table.c.archived_at.is_(None))

        rows = await session.execute(
            statement.order_by(
                conversations_table.c.created_at.desc(),
                conversations_table.c.id.desc(),
            )
        )
        models = rows.scalars().all()

    return [_to_stored_conversation(model) for model in models]


async def set_archived(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    *,
    dataset_id: uuid.UUID,
    archived: bool,
) -> StoredConversation | None:
    async with metadata_session() as session:
        row = await session.execute(
            sa.update(ConversationRecord)
            .where(
                conversations_table.c.workspace_id == workspace_id,
                conversations_table.c.id == conversation_id,
                conversations_table.c.dataset_id == dataset_id,
                conversations_table.c.soft_deleted_at.is_(None),
            )
            .values(archived_at=datetime.now(UTC) if archived else None)
            .returning(ConversationRecord)
        )
        model = row.scalar_one_or_none()
        await session.commit()
    return _to_stored_conversation(model) if model is not None else None


async def append_user_turn(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    draft: UserTurnDraft,
) -> StoredConversationTurn:
    return await _append_turn(
        workspace_id,
        conversation_id,
        role="user",
        content=draft.content,
        sql_runs=[],
        widget_spec=None,
        semantic_layer_version=None,
        context_policy_version=None,
        seeded_from_pin_id=draft.seeded_from_pin_id,
        seeded_mode=draft.seeded_mode,
        thinking_trace=[],
        follow_ups=[],
        state=draft.state,
        origin=None,
    )


async def append_assistant_turn(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    draft: AssistantTurnDraft,
) -> StoredConversationTurn:
    return await _append_turn(
        workspace_id,
        conversation_id,
        role="assistant",
        content=draft.content,
        sql_runs=_persistable_sql_runs(draft.sql_runs, widget_spec=draft.widget_spec),
        widget_spec=draft.widget_spec,
        visuals=draft.visuals,
        operation_ids=draft.operation_ids,
        semantic_layer_version=draft.semantic_layer_version,
        context_policy_version=draft.context_policy_version,
        seeded_from_pin_id=draft.seeded_from_pin_id,
        seeded_mode=draft.seeded_mode,
        thinking_trace=draft.thinking_trace,
        follow_ups=draft.follow_ups,
        state=draft.state,
        origin=draft.origin,
    )


async def update_streaming_assistant_turn(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    turn_id: uuid.UUID,
    draft: AssistantTurnDraft,
) -> StoredConversationTurn | None:
    """Finish an existing assistant placeholder without changing its identity."""
    async with metadata_session() as session:
        row = await session.execute(
            sa.update(ConversationTurnRecord)
            .where(
                conversation_turns_table.c.id == turn_id,
                conversation_turns_table.c.conversation_id == conversation_id,
                conversation_turns_table.c.role == "assistant",
                conversation_turns_table.c.state == "streaming",
                conversations_table.c.id == conversation_turns_table.c.conversation_id,
                conversations_table.c.workspace_id == workspace_id,
                conversations_table.c.soft_deleted_at.is_(None),
            )
            .values(
                content=draft.content,
                sql_runs=cast(
                    list[dict[str, object]],
                    json_safe(
                        _persistable_sql_runs(
                            draft.sql_runs, widget_spec=draft.widget_spec
                        )
                    ),
                ),
                widget_spec=cast(
                    dict[str, object] | None, json_safe(draft.widget_spec)
                ),
                visuals=cast(list[dict[str, object]] | None, json_safe(draft.visuals)),
                operation_ids=draft.operation_ids or [],
                semantic_layer_version=draft.semantic_layer_version,
                context_policy_version=draft.context_policy_version,
                seeded_from_pin_id=draft.seeded_from_pin_id,
                seeded_mode=draft.seeded_mode,
                thinking_trace=cast(
                    list[dict[str, object]], json_safe(draft.thinking_trace)
                ),
                follow_ups=cast(list[dict[str, object]], json_safe(draft.follow_ups)),
                state=draft.state,
                origin=draft.origin,
            )
            .returning(ConversationTurnRecord)
        )
        model = row.scalar_one_or_none()
        await session.commit()
    return _to_stored_turn(model) if model is not None else None


# Keys retained in the persisted conversation_turns.sql_runs JSONB.
# `result_rows` (up to the 10k pool cap) is a model/build-time concern that
# must NOT be persisted as its own key -- that would bloat the JSONB column,
# the GET /conversations API response, and SSE tile-failure diagnostics.
# `result_sample` is kept long enough to freeze every painted ranked/table
# item (at least the historical 20-row preview, at most the pool cap).
_DEFAULT_RESULT_SAMPLE = 20
_MAX_RESULT_SAMPLE = 10_000
_PERSISTED_SQL_RUN_KEYS = frozenset(
    {
        "query_id",
        "timeline_seq",
        "trace_timeline_seq",
        "sql",
        "purpose",
        "row_count",
        "duration_ms",
        "result_sample",
        # Totals of the additive columns over all rows, as the model read them.
        "column_totals",
        # Which of those columns carry each group's share of the total, so a later
        # turn's history prints the same `(share of total)` strings.
        "share_columns",
        # The column formats the model declared (`run_sql` `formats`), so a later
        # turn's history shows the same display strings.
        "formats",
        "designated",
        # Which report view a default-period run belongs to (submit_report).
        "view_index",
        "error_code",
        "error",
        "tool_error",
    }
)


def _painted_row_need(widget_spec: dict[str, object] | None) -> int:
    """How many result rows Keep needs to freeze the published spec."""

    if not isinstance(widget_spec, dict):
        return _DEFAULT_RESULT_SAMPLE
    family = str(widget_spec.get("widget") or "").split("@", 1)[0]
    painted: int | None = None
    if family == "ranked_breakdown":
        items = widget_spec.get("items")
        if isinstance(items, list):
            painted = len(items)
    elif family in {"tabular", "pivot_table"}:
        rows = widget_spec.get("rows")
        if isinstance(rows, list):
            painted = len(rows)
    elif family == "time_trend":
        series = widget_spec.get("series")
        first = series[0] if isinstance(series, list) and series else series
        points = first.get("points") if isinstance(first, dict) else None
        if isinstance(points, list):
            painted = len(points)
    if painted is None:
        return _DEFAULT_RESULT_SAMPLE
    return min(_MAX_RESULT_SAMPLE, max(_DEFAULT_RESULT_SAMPLE, painted))


def _persistable_sql_runs(
    sql_runs: list[dict[str, object]],
    *,
    widget_spec: dict[str, object] | None = None,
) -> list[dict[str, object]]:
    """Project sql_runs to a lightweight, persistence-safe shape.

    Strips `result_rows` (and any other non-allowlisted
    keys) so the conversation_turns JSONB stays compact. Unknown keys are
    dropped by the allowlist rather than carried forward. When the published
    widget paints more bars/rows than the 20-row preview, `result_sample`
    is extended from `result_rows` so Keep cannot freeze a prefix.
    """
    need = _painted_row_need(widget_spec)
    persisted_runs: list[dict[str, object]] = []
    for run in sql_runs:
        persisted = {key: run[key] for key in _PERSISTED_SQL_RUN_KEYS if key in run}
        full = run.get("result_rows")
        if isinstance(full, list) and full:
            take = min(need, len(full))
            sample = persisted.get("result_sample")
            if not isinstance(sample, list) or len(sample) < take:
                persisted["result_sample"] = [
                    dict(row) if isinstance(row, dict) else row for row in full[:take]
                ]
        persisted_runs.append(persisted)
    return persisted_runs


async def set_title(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    title: str | None,
) -> bool:
    if title is None:
        return False

    async with metadata_session() as session:
        result = await session.execute(
            sa.update(conversations_table)
            .where(
                conversations_table.c.workspace_id == workspace_id,
                conversations_table.c.id == conversation_id,
                conversations_table.c.soft_deleted_at.is_(None),
                conversations_table.c.title.is_(None),
            )
            .values(title=title)
            .returning(conversations_table.c.id)
        )
        updated_id = result.scalar_one_or_none()
        await session.commit()

    return updated_id is not None


async def soft_delete(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    *,
    dataset_id: uuid.UUID,
    deleted_at: datetime | None = None,
) -> bool:
    resolved_deleted_at = deleted_at or datetime.now(UTC)
    async with metadata_session() as session:
        result = await session.execute(
            sa.update(conversations_table)
            .where(
                conversations_table.c.workspace_id == workspace_id,
                conversations_table.c.id == conversation_id,
                conversations_table.c.dataset_id == dataset_id,
            )
            .values(
                soft_deleted_at=sa.func.coalesce(
                    conversations_table.c.soft_deleted_at,
                    resolved_deleted_at,
                ),
                archived_at=None,
            )
            .returning(conversations_table.c.id)
        )
        deleted_id = result.scalar_one_or_none()
        await session.commit()

    return deleted_id is not None


async def restore(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    *,
    dataset_id: uuid.UUID,
    now: datetime | None = None,
    restore_window: timedelta = RESTORE_WINDOW,
) -> RestoreResult:
    resolved_now = now or datetime.now(UTC)

    async with metadata_session() as session:
        row = (
            await session.execute(
                sa.select(conversations_table.c.soft_deleted_at)
                .where(
                    conversations_table.c.workspace_id == workspace_id,
                    conversations_table.c.id == conversation_id,
                    conversations_table.c.dataset_id == dataset_id,
                )
                .with_for_update()
            )
        ).one_or_none()
        if row is None:
            return "not_found"

        soft_deleted_at = row.soft_deleted_at
        if soft_deleted_at is None:
            return "restored"

        if soft_deleted_at < resolved_now - restore_window:
            return "expired"

        await session.execute(
            sa.update(conversations_table)
            .where(
                conversations_table.c.workspace_id == workspace_id,
                conversations_table.c.id == conversation_id,
                conversations_table.c.dataset_id == dataset_id,
                conversations_table.c.soft_deleted_at == soft_deleted_at,
            )
            .values(soft_deleted_at=None)
        )
        await session.commit()

    return "restored"


async def get_turn(
    workspace_id: uuid.UUID,
    turn_id: uuid.UUID,
) -> StoredConversationTurn | None:
    async with metadata_session() as session:
        row = await session.execute(
            sa.select(ConversationTurnRecord).where(
                conversation_turns_table.c.id == turn_id,
            )
        )
        model = row.scalar_one_or_none()

    if model is None:
        return None

    # Verify workspace ownership via the conversation.
    conversation = await get_conversation(workspace_id, model.conversation_id)
    if conversation is None:
        return None

    return _to_stored_turn(model)


async def list_turns(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    *,
    include_tile_builds: bool = False,
) -> list[StoredConversationTurn]:
    """The conversation's dialogue, oldest first.

    Tile-build turns live in a dashboard's authoring conversation only so the
    tile they built has a durable trace; they are not part of the dialogue.
    Excluding them by default means every reader that renders the conversation,
    packs it for a model, compacts it or judges its last state keeps meaning
    what it meant before tile builds were persisted. A caller that genuinely
    wants provenance rows asks for them.
    """
    async with metadata_session() as session:
        if not await _conversation_exists(session, workspace_id, conversation_id):
            return []

        statement = (
            sa.select(ConversationTurnRecord)
            .join(
                ConversationRecord,
                conversation_turns_table.c.conversation_id == conversations_table.c.id,
            )
            .where(
                conversations_table.c.workspace_id == workspace_id,
                conversation_turns_table.c.conversation_id == conversation_id,
            )
        )
        if not include_tile_builds:
            statement = statement.where(conversation_turns_table.c.origin.is_(None))

        rows = await session.execute(
            statement.order_by(
                conversation_turns_table.c.sequence.asc(),
                conversation_turns_table.c.created_at.asc(),
                conversation_turns_table.c.id.asc(),
            )
        )
        models = rows.scalars().all()

    return [_to_stored_turn(model) for model in models]


async def _append_turn(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    *,
    role: TurnRole,
    content: str | None,
    sql_runs: list[dict[str, object]],
    widget_spec: dict[str, object] | None,
    semantic_layer_version: str | None,
    context_policy_version: str | None,
    seeded_from_pin_id: uuid.UUID | None,
    seeded_mode: SeededMode | None,
    thinking_trace: list[dict[str, object]],
    follow_ups: list[dict[str, object]],
    state: TurnState,
    origin: TurnOrigin | None,
    visuals: list[dict[str, object]] | None = None,
    operation_ids: list[uuid.UUID] | None = None,
) -> StoredConversationTurn:
    async with metadata_session() as session:
        if not await _lock_conversation_exists(session, workspace_id, conversation_id):
            raise ValueError("Conversation not found for workspace.")

        sequence = await _next_sequence(session, conversation_id)
        model = ConversationTurnRecord(
            conversation_id=conversation_id,
            sequence=sequence,
            role=role,
            content=content,
            sql_runs=cast(list[dict[str, object]], json_safe(sql_runs)),
            widget_spec=cast(dict[str, object] | None, json_safe(widget_spec)),
            visuals=cast(list[dict[str, object]] | None, json_safe(visuals)),
            operation_ids=operation_ids or [],
            semantic_layer_version=semantic_layer_version,
            context_policy_version=context_policy_version,
            seeded_from_pin_id=seeded_from_pin_id,
            seeded_mode=seeded_mode,
            thinking_trace=cast(list[dict[str, object]], json_safe(thinking_trace)),
            follow_ups=cast(list[dict[str, object]], json_safe(follow_ups)),
            state=state,
            origin=origin,
        )
        session.add(model)
        await session.commit()
        await session.refresh(model)

    return _to_stored_turn(model)


async def _lock_conversation_exists(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
) -> bool:
    result = await session.scalar(
        sa.select(conversations_table.c.id)
        .where(
            conversations_table.c.workspace_id == workspace_id,
            conversations_table.c.id == conversation_id,
            conversations_table.c.soft_deleted_at.is_(None),
        )
        .with_for_update()
    )
    return result is not None


async def _conversation_exists(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
) -> bool:
    result = await session.scalar(
        sa.select(sa.literal(True))
        .select_from(conversations_table)
        .where(
            conversations_table.c.workspace_id == workspace_id,
            conversations_table.c.id == conversation_id,
            conversations_table.c.soft_deleted_at.is_(None),
        )
    )
    return bool(result)


async def _next_sequence(
    session: AsyncSession,
    conversation_id: uuid.UUID,
) -> int:
    next_value = await session.scalar(
        sa.select(
            sa.func.coalesce(
                sa.func.max(conversation_turns_table.c.sequence) + 1,
                0,
            )
        ).where(conversation_turns_table.c.conversation_id == conversation_id)
    )
    return int(next_value)


def _to_stored_conversation(model: ConversationRecord) -> StoredConversation:
    return StoredConversation(
        id=model.id,
        workspace_id=model.workspace_id,
        dataset_id=model.dataset_id,
        title=model.title,
        soft_deleted_at=model.soft_deleted_at,
        archived_at=model.archived_at,
        created_at=model.created_at,
    )


def _to_stored_turn(model: ConversationTurnRecord) -> StoredConversationTurn:
    return StoredConversationTurn(
        id=model.id,
        conversation_id=model.conversation_id,
        sequence=model.sequence,
        role=cast(TurnRole, model.role),
        content=model.content,
        sql_runs=list(model.sql_runs),
        widget_spec=model.widget_spec,
        visuals=model.visuals,
        operation_ids=list(model.operation_ids or []),
        semantic_layer_version=model.semantic_layer_version,
        context_policy_version=model.context_policy_version,
        seeded_from_pin_id=model.seeded_from_pin_id,
        seeded_mode=cast(SeededMode | None, model.seeded_mode),
        thinking_trace=list(model.thinking_trace),
        follow_ups=list(model.follow_ups),
        state=cast(TurnState, model.state),
        origin=cast(TurnOrigin | None, model.origin),
        created_at=model.created_at,
    )


def question_for_assistant_turn(
    turns: Sequence[object],
    turn_id: uuid.UUID,
) -> str | None:
    """The user message an assistant turn answered, or `None` when it has none."""
    for index, turn in enumerate(turns):
        if getattr(turn, "id", None) != turn_id:
            continue
        if index == 0:
            return None
        previous = turns[index - 1]
        if getattr(previous, "role", None) != "user":
            return None
        content = getattr(previous, "content", None)
        return content if isinstance(content, str) and content else None
    return None
