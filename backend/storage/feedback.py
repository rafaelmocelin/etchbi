from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, cast

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert

from backend.models.schema import (
    FeedbackRecord,
    conversation_turns_table,
    conversations_table,
    feedback_table,
)
from backend.shared.db import metadata_session

FeedbackRating = Literal[-1, 1]
FeedbackReasonCode = Literal[
    "wrong_number",
    "wrong_interpretation",
    "bad_visual",
    "other",
]


@dataclass(frozen=True, slots=True)
class FeedbackDraft:
    submitted_by: uuid.UUID
    rating: FeedbackRating
    reason_code: FeedbackReasonCode | None
    comment: str | None


@dataclass(frozen=True, slots=True)
class StoredFeedback:
    id: uuid.UUID
    workspace_id: uuid.UUID
    conversation_id: uuid.UUID
    turn_id: uuid.UUID
    rating: FeedbackRating
    reason_code: FeedbackReasonCode | None
    comment: str | None
    submitted_by: uuid.UUID
    submitted_at: datetime


async def submit_feedback(
    workspace_id: uuid.UUID,
    turn_id: uuid.UUID,
    draft: FeedbackDraft,
) -> StoredFeedback:
    async with metadata_session() as session:
        conversation_id = await session.scalar(
            sa.select(conversation_turns_table.c.conversation_id)
            .join(
                conversations_table,
                conversation_turns_table.c.conversation_id == conversations_table.c.id,
            )
            .where(
                conversations_table.c.workspace_id == workspace_id,
                conversation_turns_table.c.id == turn_id,
            )
        )
        if conversation_id is None:
            raise ValueError("Turn not found for workspace.")

        result = await session.execute(
            insert(feedback_table)
            .values(
                id=uuid.uuid4(),
                workspace_id=workspace_id,
                conversation_id=conversation_id,
                turn_id=turn_id,
                rating=draft.rating,
                reason_code=draft.reason_code,
                comment=draft.comment,
                submitted_by=draft.submitted_by,
            )
            .on_conflict_do_update(
                index_elements=[
                    feedback_table.c.turn_id,
                    feedback_table.c.submitted_by,
                ],
                set_={
                    "rating": draft.rating,
                    "reason_code": draft.reason_code,
                    "comment": draft.comment,
                    "submitted_at": sa.text("CURRENT_TIMESTAMP"),
                },
            )
            .returning(
                feedback_table.c.id,
                feedback_table.c.workspace_id,
                feedback_table.c.conversation_id,
                feedback_table.c.turn_id,
                feedback_table.c.rating,
                feedback_table.c.reason_code,
                feedback_table.c.comment,
                feedback_table.c.submitted_by,
                feedback_table.c.submitted_at,
            )
        )
        row = result.one()
        await session.commit()

    return StoredFeedback(
        id=row.id,
        workspace_id=row.workspace_id,
        conversation_id=row.conversation_id,
        turn_id=row.turn_id,
        rating=cast(FeedbackRating, row.rating),
        reason_code=cast(FeedbackReasonCode | None, row.reason_code),
        comment=row.comment,
        submitted_by=row.submitted_by,
        submitted_at=row.submitted_at,
    )


async def get_for_turn_and_user(
    workspace_id: uuid.UUID,
    turn_id: uuid.UUID,
    submitted_by: uuid.UUID,
) -> StoredFeedback | None:
    async with metadata_session() as session:
        row = await session.execute(
            sa.select(FeedbackRecord).where(
                feedback_table.c.workspace_id == workspace_id,
                feedback_table.c.turn_id == turn_id,
                feedback_table.c.submitted_by == submitted_by,
            )
        )
        model = row.scalar_one_or_none()

    if model is None:
        return None

    return _to_stored_feedback(model)


async def list_for_turn(
    workspace_id: uuid.UUID,
    turn_id: uuid.UUID,
) -> list[StoredFeedback]:
    async with metadata_session() as session:
        rows = await session.execute(
            sa.select(FeedbackRecord)
            .where(
                feedback_table.c.workspace_id == workspace_id,
                feedback_table.c.turn_id == turn_id,
            )
            .order_by(
                feedback_table.c.submitted_at.asc(),
                feedback_table.c.id.asc(),
            )
        )
        models = rows.scalars().all()

    return [_to_stored_feedback(model) for model in models]


def _to_stored_feedback(model: FeedbackRecord) -> StoredFeedback:
    return StoredFeedback(
        id=model.id,
        workspace_id=model.workspace_id,
        conversation_id=model.conversation_id,
        turn_id=model.turn_id,
        rating=cast(FeedbackRating, model.rating),
        reason_code=cast(FeedbackReasonCode | None, model.reason_code),
        comment=model.comment,
        submitted_by=model.submitted_by,
        submitted_at=model.submitted_at,
    )
