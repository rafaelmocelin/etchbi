from __future__ import annotations

import uuid
from collections.abc import Collection
from datetime import datetime
from typing import Annotated, Literal, TypedDict

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field

from backend.agents.answer_loop import ANSWER_VISUAL_ID
from backend.api.middleware.auth import require_workspace_scope
from backend.canvas_edit.apply import apply_edit
from backend.context.answer_context import lasting_preferences
from backend.context.preferences import MemoryEntry
from backend.kept_answers.keep import KeepRefused, dashboard_for_conversation, keep_turn
from backend.kept_answers.visual_view import VisualKeepDecision, visual_keep_payload
from backend.models.schema import (
    dashboard_operations_table,
    dashboards_table,
    kept_answer_groups_table,
    pins_table,
)
from backend.permissions import (
    DatasetAccess,
    require_capability,
    require_dataset_access,
    resolve_authorized_conversation,
)
from backend.permissions.dashboard_access import resolve_dashboard_edit_access
from backend.permissions.resolver import Capability, resolve
from backend.storage.conversation_memory import (
    correct_conversation_memory,
    forget_conversation_memory,
    load_structured_memory,
)
from backend.storage.conversations import (
    StoredConversationTurn,
    get_conversation,
    list_for_dataset,
    list_turns,
    restore,
    set_archived,
    soft_delete,
)
from backend.storage.datasets import get as get_dataset

router = APIRouter(prefix="/api/workspaces/{workspace_id}")


class ConversationSummaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    dataset_id: uuid.UUID
    title: str | None
    created_at: datetime
    soft_deleted_at: datetime | None
    archived_at: datetime | None


class ConversationTurnResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    operation_ids: list[uuid.UUID] = Field(default_factory=list)
    role: str
    content: str | None
    sql_runs: list[dict[str, object]]
    widget_spec: dict[str, object] | None
    visuals: list[dict[str, object]] | None = None
    semantic_layer_version: str | None = None
    seeded_from_pin_id: uuid.UUID | None = None
    seeded_mode: str | None = None
    thinking_trace: list[dict[str, object]]
    follow_ups: list[dict[str, object]]
    state: str
    created_at: datetime
    keep_eligible: bool = False
    keep_ineligible_reason: str | None = None
    #: Keep's decision for each visual of the answer, by visual id. The answer
    #: visual's entry equals `keep_eligible` / `keep_ineligible_reason`.
    visual_keep: dict[str, VisualKeepDecision] | None = None
    kept_answer_id: uuid.UUID | None = None
    kept_visual_ids: list[str] = Field(default_factory=list)


class KeepTurnRequest(BaseModel):
    """Explicit answer or visual Keep; omitted scope is legacy behavior."""

    visual_id: str | None = Field(default=None, max_length=64)
    scope: str | None = Field(default=None, pattern="^(answer|visual)$")


class KeepTurnResponseBase(BaseModel):
    """Common legacy response fields; Keep never places a report tile."""

    report_id: uuid.UUID | None = None
    tile_id: str | None = None
    pin_id: uuid.UUID
    operation_id: uuid.UUID | None = None
    title: str
    created_report: bool = False
    run_continuation: bool = False


class KeepTurnItemResponse(BaseModel):
    visual_id: str
    pin_id: uuid.UUID
    saved_pin_version_id: uuid.UUID


class VisualKeepTurnResponse(KeepTurnResponseBase):
    kind: Literal["visual"] = "visual"


class AnswerKeepTurnResponse(KeepTurnResponseBase):
    kind: Literal["answer"] = "answer"
    kept_answer_id: uuid.UUID
    visual_count: int
    items: list[KeepTurnItemResponse]


KeepTurnResponse = Annotated[
    VisualKeepTurnResponse | AnswerKeepTurnResponse,
    Field(discriminator="kind"),
]


class ConversationCanvasResponse(BaseModel):
    report_id: uuid.UUID
    title: str
    visibility: str


class ConversationEditRequest(BaseModel):
    tool: str
    arguments: dict[str, object] = Field(default_factory=dict)
    selected_tile_id: str | None = None
    explicit_ref: str | None = None
    expected_version: int
    utterance: str = ""


class ConversationEditResponse(BaseModel):
    status: str
    operation_id: uuid.UUID | None = None
    dashboard_version: int | None = None
    summary: str | None = None
    undoable: bool = False
    clarification: str | None = None
    incompatibilities: list[str] = Field(default_factory=list)


class ConversationDetailResponse(ConversationSummaryResponse):
    turns: list[ConversationTurnResponse]
    undone_operation_ids: list[uuid.UUID] = Field(default_factory=list)


class AppliedMemoryEntryResponse(BaseModel):
    entry_id: str
    key: str
    category: str
    content: str
    trust_level: str
    source_kind: str
    active: bool
    superseded_by: str | None = None


class AppliedContextResponse(BaseModel):
    conversation_id: uuid.UUID
    dataset_id: uuid.UUID
    selected: list[AppliedMemoryEntryResponse]
    omitted_entry_ids: list[str]
    clarification: str | None = None


class ConversationMemoryListResponse(BaseModel):
    conversation_id: uuid.UUID
    entries: list[AppliedMemoryEntryResponse]


class CorrectMemoryRequest(BaseModel):
    content: str


@router.get(
    "/datasets/{dataset_id}/conversations",
    response_model=list[ConversationSummaryResponse],
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.CHAT_DATASET),
        require_dataset_access(DatasetAccess.VIEW),
    ],
)
async def list_dataset_conversations(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    request: Request,
    include_deleted: bool = Query(default=False),
    include_archived: bool = Query(default=False),
) -> list[ConversationSummaryResponse]:
    dataset = await get_dataset(workspace_id, dataset_id)
    if dataset is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dataset not found for workspace",
        )

    if include_deleted:
        can_view_deleted = await resolve(
            workspace_id,
            request.state.user_id,
            Capability.VIEW_TRACE,
        )
        if not can_view_deleted:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only admins may include deleted conversations",
            )

    conversations = await list_for_dataset(
        workspace_id,
        dataset_id,
        user_id=request.state.user_id,
        include_deleted=include_deleted,
        include_archived=include_archived,
    )
    return [
        ConversationSummaryResponse.model_validate(conversation)
        for conversation in conversations
    ]


@router.get(
    "/conversations/{conversation_id}",
    response_model=ConversationDetailResponse,
    dependencies=[
        require_workspace_scope(),
    ],
)
async def get_conversation_detail(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    request: Request,
) -> ConversationDetailResponse:
    authorized = await resolve_authorized_conversation(
        workspace_id,
        request.state.user_id,
        conversation_id,
        DatasetAccess.VIEW,
        action="view",
        required_capability=Capability.CHAT_DATASET,
    )
    conversation = authorized.conversation

    turns = await list_turns(workspace_id, conversation_id)
    keep_states = await _turn_keep_states(workspace_id, [turn.id for turn in turns])
    operation_statuses = await _conversation_operation_statuses(
        workspace_id,
        conversation_id,
        [operation_id for turn in turns for operation_id in turn.operation_ids],
    )
    scoped_turns = [
        to_turn_response(
            turn,
            valid_operation_ids=operation_statuses.keys(),
            kept_answer_id=keep_states.get(turn.id, (None, []))[0],
            kept_visual_ids=keep_states.get(turn.id, (None, []))[1],
        )
        for turn in turns
    ]
    summary = ConversationSummaryResponse.model_validate(conversation)
    return ConversationDetailResponse(
        **summary.model_dump(),
        turns=scoped_turns,
        undone_operation_ids=[
            operation_id
            for operation_id, state in operation_statuses.items()
            if state == "undone"
        ],
    )


async def _conversation_operation_statuses(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    operation_ids: list[uuid.UUID],
) -> dict[uuid.UUID, str]:
    """Return statuses only for operations owned by this workspace/conversation."""
    if not operation_ids:
        return {}
    from backend.shared.db import metadata_session

    async with metadata_session() as session:
        rows = await session.execute(
            sa.select(
                dashboard_operations_table.c.id,
                dashboard_operations_table.c.status,
            )
            .select_from(
                dashboard_operations_table.join(
                    dashboards_table,
                    sa.and_(
                        dashboards_table.c.id
                        == dashboard_operations_table.c.dashboard_id,
                        dashboards_table.c.workspace_id
                        == dashboard_operations_table.c.workspace_id,
                    ),
                )
            )
            .where(
                dashboard_operations_table.c.workspace_id == workspace_id,
                dashboard_operations_table.c.conversation_id == conversation_id,
                dashboards_table.c.authoring_conversation_id == conversation_id,
                dashboard_operations_table.c.id.in_(set(operation_ids)),
            )
        )
        return {operation_id: state for operation_id, state in rows.all()}


async def _turn_keep_states(
    workspace_id: uuid.UUID, turn_ids: list[uuid.UUID]
) -> dict[uuid.UUID, tuple[uuid.UUID | None, list[str]]]:
    """Batch-load complete-answer and independently kept visual state."""
    if not turn_ids:
        return {}
    from backend.shared.db import metadata_session

    answer_by_turn: dict[uuid.UUID, uuid.UUID] = {}
    visual_by_turn: dict[uuid.UUID, set[str]] = {}
    async with metadata_session() as session:
        answer_rows = await session.execute(
            sa.select(
                kept_answer_groups_table.c.turn_id, kept_answer_groups_table.c.id
            ).where(
                kept_answer_groups_table.c.workspace_id == workspace_id,
                kept_answer_groups_table.c.turn_id.in_(turn_ids),
                kept_answer_groups_table.c.soft_deleted_at.is_(None),
            )
        )
        answer_by_turn = {turn_id: group_id for turn_id, group_id in answer_rows.all()}
        visual_rows = await session.execute(
            sa.select(pins_table.c.turn_id, pins_table.c.visual_id).where(
                pins_table.c.workspace_id == workspace_id,
                pins_table.c.turn_id.in_(turn_ids),
                pins_table.c.origin == "manual",
                pins_table.c.soft_deleted_at.is_(None),
            )
        )
        for turn_id, visual_id in visual_rows.all():
            visual_by_turn.setdefault(turn_id, set()).add(visual_id or ANSWER_VISUAL_ID)
    return {
        turn_id: (
            answer_by_turn.get(turn_id),
            sorted(visual_by_turn.get(turn_id, set())),
        )
        for turn_id in turn_ids
    }


@router.get(
    "/conversations/{conversation_id}/canvas",
    response_model=ConversationCanvasResponse,
    dependencies=[
        require_workspace_scope(),
    ],
)
async def get_conversation_canvas(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    request: Request,
) -> ConversationCanvasResponse:
    await resolve_authorized_conversation(
        workspace_id,
        request.state.user_id,
        conversation_id,
        DatasetAccess.VIEW,
        action="view_canvas",
        required_capability=Capability.CHAT_DATASET,
    )
    dashboard = await dashboard_for_conversation(workspace_id, conversation_id)
    if dashboard is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="This conversation has no report canvas yet.",
        )
    return ConversationCanvasResponse(
        report_id=dashboard.id,
        title=dashboard.title,
        visibility=dashboard.visibility.value,
    )


@router.post(
    "/conversations/{conversation_id}/edits",
    response_model=ConversationEditResponse,
    dependencies=[require_workspace_scope()],
)
async def apply_conversation_edit(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    payload: ConversationEditRequest,
    request: Request,
) -> ConversationEditResponse:
    await resolve_authorized_conversation(
        workspace_id,
        request.state.user_id,
        conversation_id,
        DatasetAccess.VIEW,
        action="conversation_edit",
        required_capability=Capability.DASHBOARD_VIEW,
    )
    dashboard = await dashboard_for_conversation(workspace_id, conversation_id)
    if dashboard is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="This conversation has no report canvas yet.",
        )
    can_edit = await resolve_dashboard_edit_access(
        workspace_id, request.state.user_id, dashboard
    )
    result = await apply_edit(
        workspace_id,
        dashboard,
        tool=payload.tool,
        arguments=payload.arguments,
        can_edit=can_edit,
        expected_version=payload.expected_version,
        selected_tile_id=payload.selected_tile_id,
        explicit_ref=payload.explicit_ref,
        utterance=payload.utterance,
        conversation_id=conversation_id,
        source="manual",
    )
    status_code = {
        "denied": status.HTTP_403_FORBIDDEN,
        "conflict": status.HTTP_409_CONFLICT,
        "failed": status.HTTP_400_BAD_REQUEST,
    }.get(result.status)
    body = ConversationEditResponse(
        status=result.status,
        operation_id=result.operation_id,
        dashboard_version=(
            result.dashboard.version
            if result.dashboard is not None
            else result.current_version
        ),
        summary=result.summary,
        undoable=result.undoable,
        clarification=result.clarification,
        incompatibilities=list(result.incompatibilities),
    )
    if status_code is not None:
        raise HTTPException(
            status_code=status_code, detail=body.model_dump(mode="json")
        )
    return body


@router.delete(
    "/conversations/{conversation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[
        require_workspace_scope(),
    ],
)
async def delete_conversation(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    request: Request,
) -> Response:
    authorized = await resolve_authorized_conversation(
        workspace_id,
        request.state.user_id,
        conversation_id,
        DatasetAccess.CHAT,
        action="delete",
        include_deleted=True,
        required_capability=Capability.CHAT_DATASET,
    )
    deleted = await soft_delete(
        workspace_id,
        conversation_id,
        dataset_id=authorized.conversation.dataset_id,
    )
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found for workspace",
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/conversations/{conversation_id}/restore",
    response_model=ConversationSummaryResponse,
    dependencies=[
        require_workspace_scope(),
    ],
)
async def restore_conversation(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    request: Request,
) -> ConversationSummaryResponse:
    authorized = await resolve_authorized_conversation(
        workspace_id,
        request.state.user_id,
        conversation_id,
        DatasetAccess.CHAT,
        action="restore",
        include_deleted=True,
        required_capability=Capability.CHAT_DATASET,
    )
    result = await restore(
        workspace_id,
        conversation_id,
        dataset_id=authorized.conversation.dataset_id,
    )
    if result == "expired":
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="Conversation can no longer be restored",
        )

    conversation = await get_conversation(workspace_id, conversation_id)
    if conversation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found for workspace",
        )

    return ConversationSummaryResponse.model_validate(conversation)


@router.post(
    "/conversations/{conversation_id}/archive",
    response_model=ConversationSummaryResponse,
    dependencies=[require_workspace_scope()],
)
async def archive_conversation(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    request: Request,
) -> ConversationSummaryResponse:
    authorized = await resolve_authorized_conversation(
        workspace_id,
        request.state.user_id,
        conversation_id,
        DatasetAccess.CHAT,
        action="archive",
        required_capability=Capability.CHAT_DATASET,
    )
    archived = await set_archived(
        workspace_id,
        conversation_id,
        dataset_id=authorized.conversation.dataset_id,
        archived=True,
    )
    if archived is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return ConversationSummaryResponse.model_validate(archived)


@router.post(
    "/conversations/{conversation_id}/unarchive",
    response_model=ConversationSummaryResponse,
    dependencies=[require_workspace_scope()],
)
async def unarchive_conversation(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    request: Request,
) -> ConversationSummaryResponse:
    authorized = await resolve_authorized_conversation(
        workspace_id,
        request.state.user_id,
        conversation_id,
        DatasetAccess.CHAT,
        action="unarchive",
        required_capability=Capability.CHAT_DATASET,
    )
    reopened = await set_archived(
        workspace_id,
        conversation_id,
        dataset_id=authorized.conversation.dataset_id,
        archived=False,
    )
    if reopened is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return ConversationSummaryResponse.model_validate(reopened)


def _memory_entry_response(entry: MemoryEntry) -> AppliedMemoryEntryResponse:
    return AppliedMemoryEntryResponse(
        entry_id=entry.entry_id,
        key=entry.key,
        category=entry.category,
        content=entry.content,
        trust_level=entry.trust_level,
        source_kind=entry.source_kind,
        active=entry.active,
        superseded_by=entry.superseded_by,
    )


@router.get(
    "/conversations/{conversation_id}/applied-context",
    response_model=AppliedContextResponse,
    dependencies=[
        require_workspace_scope(),
    ],
)
async def get_applied_context(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    request: Request,
) -> AppliedContextResponse:
    authorized = await resolve_authorized_conversation(
        workspace_id,
        request.state.user_id,
        conversation_id,
        DatasetAccess.CHAT,
        action="view_applied_context",
        required_capability=Capability.CHAT_DATASET,
    )
    stored = await load_structured_memory(
        workspace_id, conversation_id, actor_id=request.state.user_id
    )
    memory = stored.memory if stored is not None else None
    dashboard = await dashboard_for_conversation(workspace_id, conversation_id)
    applied = lasting_preferences(
        memory,
        dataset_id=str(authorized.conversation.dataset_id),
        semantic_version=None,
        conversation_id=str(conversation_id),
        report_id=str(dashboard.id) if dashboard is not None else None,
        actor_id=str(request.state.user_id),
    )
    return AppliedContextResponse(
        conversation_id=conversation_id,
        dataset_id=authorized.conversation.dataset_id,
        selected=[_memory_entry_response(entry) for entry in applied],
        omitted_entry_ids=[],
        clarification=None,
    )


@router.get(
    "/conversations/{conversation_id}/memory",
    response_model=ConversationMemoryListResponse,
    dependencies=[
        require_workspace_scope(),
    ],
)
async def list_conversation_memory_entries(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    request: Request,
) -> ConversationMemoryListResponse:
    await resolve_authorized_conversation(
        workspace_id,
        request.state.user_id,
        conversation_id,
        DatasetAccess.CHAT,
        action="list_memory",
        required_capability=Capability.CHAT_DATASET,
    )
    stored = await load_structured_memory(
        workspace_id, conversation_id, actor_id=request.state.user_id
    )
    entries = stored.memory.entries if stored is not None else []
    return ConversationMemoryListResponse(
        conversation_id=conversation_id,
        entries=[_memory_entry_response(entry) for entry in entries if entry.active],
    )


@router.post(
    "/conversations/{conversation_id}/memory/{entry_id}/correct",
    response_model=AppliedMemoryEntryResponse,
    dependencies=[
        require_workspace_scope(),
    ],
)
async def correct_memory(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    entry_id: str,
    request: Request,
    payload: CorrectMemoryRequest,
) -> AppliedMemoryEntryResponse:
    authorized = await resolve_authorized_conversation(
        workspace_id,
        request.state.user_id,
        conversation_id,
        DatasetAccess.CHAT,
        action="correct_memory",
        required_capability=Capability.CHAT_DATASET,
    )
    turns = await list_turns(workspace_id, conversation_id)
    last_user = next(
        (turn for turn in reversed(turns) if turn.role == "user"),
        None,
    )
    try:
        saved = await correct_conversation_memory(
            workspace_id,
            conversation_id,
            entry_id=entry_id,
            content=payload.content,
            source_turn_id=str(last_user.id) if last_user is not None else entry_id,
            source_turn_sequence=(last_user.sequence if last_user is not None else 0),
            semantic_layer_version="corrected",
            actor_id=request.state.user_id,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    if saved is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found for workspace",
        )
    if saved == "version_conflict":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Memory was updated concurrently. Retry.",
        )
    correction = next(
        (
            entry
            for entry in saved.memory.entries
            if entry.active and entry.supersedes == entry_id
        ),
        None,
    )
    if correction is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Corrected memory entry was not stored.",
        )
    del authorized
    return _memory_entry_response(correction)


@router.post(
    "/conversations/{conversation_id}/memory/{entry_id}/forget",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[
        require_workspace_scope(),
    ],
)
async def forget_memory(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    entry_id: str,
    request: Request,
) -> Response:
    await resolve_authorized_conversation(
        workspace_id,
        request.state.user_id,
        conversation_id,
        DatasetAccess.CHAT,
        action="forget_memory",
        required_capability=Capability.CHAT_DATASET,
    )
    try:
        saved = await forget_conversation_memory(
            workspace_id,
            conversation_id,
            entry_id,
            actor_id=request.state.user_id,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    if saved is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found for workspace",
        )
    if saved == "version_conflict":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Memory was updated concurrently. Retry.",
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class _KeepTurnCommon(TypedDict):
    """The `KeepTurnResponseBase` fields, typed per key for `**common`."""

    report_id: uuid.UUID | None
    tile_id: str | None
    pin_id: uuid.UUID
    operation_id: uuid.UUID | None
    title: str
    created_report: bool
    run_continuation: bool


@router.post(
    "/conversations/{conversation_id}/turns/{turn_id}/keep",
    response_model=KeepTurnResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[
        require_workspace_scope(),
    ],
)
async def keep_conversation_turn(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    turn_id: uuid.UUID,
    request: Request,
    body: KeepTurnRequest | None = None,
) -> KeepTurnResponse:
    if body is not None and body.scope == "visual" and body.visual_id is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="scope=visual requires visual_id.",
        )
    if body is not None and body.scope == "answer" and body.visual_id is not None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="scope=answer cannot include visual_id.",
        )
    await resolve_authorized_conversation(
        workspace_id,
        request.state.user_id,
        conversation_id,
        DatasetAccess.CHAT,
        action="keep_turn",
        required_capability=Capability.CHAT_DATASET,
    )
    can_keep = await resolve(
        workspace_id,
        request.state.user_id,
        Capability.PIN_CREATE,
    )
    if not can_keep:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Keeping an answer requires pin access.",
        )
    try:
        result = await keep_turn(
            workspace_id,
            user_id=request.state.user_id,
            conversation_id=conversation_id,
            turn_id=turn_id,
            visual_id=body.visual_id if body is not None else None,
            scope=body.scope if body is not None else None,
        )
    except KeepRefused as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=exc.message,
        ) from exc
    common: _KeepTurnCommon = {
        "report_id": result.report_id,
        "tile_id": result.tile_id,
        "pin_id": result.pin_id,
        "operation_id": result.operation_id,
        "title": result.title,
        "created_report": result.created_report,
        "run_continuation": result.run_continuation,
    }
    if result.kind == "answer":
        assert result.kept_answer_id is not None
        return AnswerKeepTurnResponse(
            **common,
            kept_answer_id=result.kept_answer_id,
            visual_count=result.visual_count,
            items=[
                KeepTurnItemResponse(
                    visual_id=visual,
                    pin_id=pin_id,
                    saved_pin_version_id=version_id,
                )
                for visual, pin_id, version_id in result.items
            ],
        )
    return VisualKeepTurnResponse(**common)


def to_turn_response(
    turn: StoredConversationTurn,
    *,
    valid_operation_ids: Collection[uuid.UUID] | None = None,
    kept_answer_id: uuid.UUID | None = None,
    kept_visual_ids: list[str] | None = None,
) -> ConversationTurnResponse:
    visual_keep = visual_keep_payload(turn)
    answer = visual_keep.get(ANSWER_VISUAL_ID)
    eligible = answer.eligible if answer is not None else False
    payload = ConversationTurnResponse.model_validate(turn)
    return payload.model_copy(
        update={
            "keep_eligible": eligible,
            "keep_ineligible_reason": answer.reason if answer is not None else None,
            "visual_keep": visual_keep,
            "kept_answer_id": kept_answer_id,
            "kept_visual_ids": kept_visual_ids or [],
            "operation_ids": (
                [
                    operation_id
                    for operation_id in turn.operation_ids
                    if operation_id in valid_operation_ids
                ]
                if valid_operation_ids is not None
                else turn.operation_ids
            ),
        }
    )
