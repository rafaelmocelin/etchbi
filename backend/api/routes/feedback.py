from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel

from backend.api.routes.feedback_helpers import (
    compute_feedback_aggregate,
    linked_identifiers_for_turn,
)
from backend.permissions import (
    AuthorizedConversation,
    DatasetAccess,
    resolve_authorized_conversation,
)
from backend.storage.conversations import StoredConversationTurn
from backend.storage.feedback import (
    FeedbackDraft,
    FeedbackRating,
    FeedbackReasonCode,
    get_for_turn_and_user,
    list_for_turn,
    submit_feedback,
)

router = APIRouter(prefix="/api/turns")


class FeedbackAggregateResponse(BaseModel):
    positive: int
    negative: int


class MyFeedbackResponse(BaseModel):
    rating: int
    reason_code: str | None
    comment: str | None


class TurnFeedbackResponse(BaseModel):
    turn_id: uuid.UUID
    aggregate: FeedbackAggregateResponse
    mine: MyFeedbackResponse | None
    linked: dict[str, object]


class SubmitFeedbackRequest(BaseModel):
    rating: FeedbackRating
    reason_code: FeedbackReasonCode | None = None
    comment: str | None = None


@router.post("/{turn_id}/feedback", response_model=TurnFeedbackResponse)
async def post_feedback(
    turn_id: uuid.UUID,
    payload: SubmitFeedbackRequest,
    request: Request,
) -> TurnFeedbackResponse:
    feedback_turn = await _require_feedback_access(request, turn_id)
    authorized_turn = feedback_turn.turn
    assert authorized_turn is not None
    user_id = request.state.user_id
    if payload.rating == -1 and payload.reason_code is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Negative feedback requires a reason code",
        )

    await submit_feedback(
        feedback_turn.conversation.workspace_id,
        authorized_turn.id,
        FeedbackDraft(
            submitted_by=user_id,
            rating=payload.rating,
            reason_code=payload.reason_code,
            comment=payload.comment,
        ),
    )
    return await _build_feedback_response(
        feedback_turn.conversation.workspace_id,
        authorized_turn,
        user_id,
    )


@router.get("/{turn_id}/feedback", response_model=TurnFeedbackResponse)
async def get_feedback(
    turn_id: uuid.UUID,
    request: Request,
) -> TurnFeedbackResponse:
    feedback_turn = await _require_feedback_access(request, turn_id)
    authorized_turn = feedback_turn.turn
    assert authorized_turn is not None
    return await _build_feedback_response(
        feedback_turn.conversation.workspace_id,
        authorized_turn,
        request.state.user_id,
    )


async def _require_feedback_access(
    request: Request,
    turn_id: uuid.UUID,
) -> AuthorizedConversation:
    user_id = getattr(request.state, "user_id", None)
    request_workspace_id = getattr(request.state, "workspace_id", None)
    if user_id is None or request_workspace_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Assistant turn not found for workspace",
        )
    return await resolve_authorized_conversation(
        request_workspace_id,
        user_id,
        None,
        DatasetAccess.CHAT,
        action="feedback",
        turn_id=turn_id,
        required_turn_role="assistant",
        route_category="turn",
    )


async def _build_feedback_response(
    workspace_id: uuid.UUID,
    turn: StoredConversationTurn,
    user_id: uuid.UUID,
) -> TurnFeedbackResponse:
    rows = await list_for_turn(workspace_id, turn.id)
    mine = await get_for_turn_and_user(workspace_id, turn.id, user_id)
    positive, negative = compute_feedback_aggregate(rows)

    return TurnFeedbackResponse(
        turn_id=turn.id,
        aggregate=FeedbackAggregateResponse(
            positive=positive,
            negative=negative,
        ),
        mine=(
            MyFeedbackResponse(
                rating=mine.rating,
                reason_code=mine.reason_code,
                comment=mine.comment,
            )
            if mine is not None
            else None
        ),
        linked=linked_identifiers_for_turn(turn),
    )
