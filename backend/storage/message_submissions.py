"""Atomic request identity for replayable chat submissions."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

import sqlalchemy as sa

from backend.models.schema import (
    ConversationTurnRecord,
    conversation_turns_table,
    conversations_table,
    message_submissions_table,
)
from backend.shared.db import metadata_session
from backend.storage.conversations import (
    AssistantTurnDraft,
    StoredConversationTurn,
    UserTurnDraft,
    _to_stored_turn,
)


@dataclass(frozen=True, slots=True)
class MessageSubmission:
    user_turn: StoredConversationTurn
    assistant_turn: StoredConversationTurn
    replayed: bool


def message_body_hash(body: object) -> str:
    encoded = json.dumps(body, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


async def reserve_message_submission(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    request_id: uuid.UUID,
    body_hash: str,
    user_draft: UserTurnDraft,
    assistant_draft: AssistantTurnDraft,
) -> MessageSubmission | None:
    """Reserve one client request and its two turns under a conversation lock.

    Returns None when the same request id was used with a different body.
    The caller authorizes the conversation before invoking this function.
    """
    async with metadata_session() as session:
        conversation = await session.scalar(
            sa.select(conversations_table.c.id)
            .where(
                conversations_table.c.workspace_id == workspace_id,
                conversations_table.c.id == conversation_id,
                conversations_table.c.soft_deleted_at.is_(None),
            )
            .with_for_update()
        )
        if conversation is None:
            raise ValueError("Conversation not found for workspace.")
        row = await session.execute(
            sa.select(message_submissions_table).where(
                message_submissions_table.c.workspace_id == workspace_id,
                message_submissions_table.c.conversation_id == conversation_id,
                message_submissions_table.c.request_id == request_id,
            )
        )
        existing = row.mappings().one_or_none()
        if existing is not None:
            if existing["body_hash"] != body_hash:
                await session.rollback()
                return None
            turns = await session.execute(
                sa.select(ConversationTurnRecord).where(
                    conversation_turns_table.c.id.in_(
                        [existing["user_turn_id"], existing["assistant_turn_id"]]
                    )
                )
            )
            by_id = {turn.id: turn for turn in turns.scalars()}
            stored_user = _to_stored_turn(by_id[existing["user_turn_id"]])
            stored_assistant = _to_stored_turn(by_id[existing["assistant_turn_id"]])
            await session.rollback()
            return MessageSubmission(
                user_turn=stored_user,
                assistant_turn=stored_assistant,
                replayed=True,
            )

        next_sequence = int(
            await session.scalar(
                sa.select(
                    sa.func.coalesce(
                        sa.func.max(conversation_turns_table.c.sequence) + 1, 0
                    )
                ).where(conversation_turns_table.c.conversation_id == conversation_id)
            )
        )
        user_model = ConversationTurnRecord(
            conversation_id=conversation_id,
            sequence=next_sequence,
            role="user",
            content=user_draft.content,
            sql_runs=[],
            widget_spec=None,
            visuals=None,
            operation_ids=[],
            semantic_layer_version=None,
            context_policy_version=None,
            seeded_from_pin_id=user_draft.seeded_from_pin_id,
            seeded_mode=user_draft.seeded_mode,
            thinking_trace=[],
            follow_ups=[],
            state=user_draft.state,
            origin=None,
        )
        assistant_model = ConversationTurnRecord(
            conversation_id=conversation_id,
            sequence=next_sequence + 1,
            role="assistant",
            content=assistant_draft.content,
            sql_runs=[],
            widget_spec=None,
            visuals=None,
            operation_ids=[],
            semantic_layer_version=assistant_draft.semantic_layer_version,
            context_policy_version=assistant_draft.context_policy_version,
            seeded_from_pin_id=None,
            seeded_mode=None,
            thinking_trace=[],
            follow_ups=[],
            state="streaming",
            origin=None,
        )
        session.add_all([user_model, assistant_model])
        await session.flush()
        await session.execute(
            sa.insert(message_submissions_table).values(
                workspace_id=workspace_id,
                conversation_id=conversation_id,
                request_id=request_id,
                body_hash=body_hash,
                user_turn_id=user_model.id,
                assistant_turn_id=assistant_model.id,
            )
        )
        await session.commit()
        await session.refresh(user_model)
        await session.refresh(assistant_model)
        return MessageSubmission(
            user_turn=_to_stored_turn(user_model),
            assistant_turn=_to_stored_turn(assistant_model),
            replayed=False,
        )


@asynccontextmanager
async def message_execution_guard(
    turn_id: uuid.UUID, *, wait: bool = True
) -> AsyncIterator[bool]:
    """Own a turn's execution, or atomically check that its previous owner is gone.

    A database transaction lock survives subscriber disconnection and coordinates
    separate API processes. Recovery holds the same lock through its state update.
    """
    lock_id = int.from_bytes(
        hashlib.blake2b(b"chat-execution:" + turn_id.bytes, digest_size=8).digest(),
        "big",
        signed=True,
    )
    async with metadata_session() as session:
        if wait:
            await session.execute(sa.select(sa.func.pg_advisory_xact_lock(lock_id)))
            acquired = True
        else:
            acquired = bool(
                await session.scalar(
                    sa.select(sa.func.pg_try_advisory_xact_lock(lock_id))
                )
            )
        yield acquired
