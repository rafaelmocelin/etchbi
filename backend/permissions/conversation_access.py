from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import Literal

import sqlalchemy as sa
from fastapi import HTTPException, status

from backend.models.schema import (
    ConversationRecord,
    ConversationTurnRecord,
    conversation_turns_table,
    conversations_table,
    dataset_members_table,
    datasets_table,
    workspace_members_table,
)
from backend.permissions.dataset_access import (
    DatasetAccess,
    evaluate_dataset_access,
)
from backend.permissions.denial_telemetry import log_authorization_denied
from backend.permissions.resolver import Capability, Role, has_capability
from backend.shared.db import metadata_session
from backend.storage.conversations import StoredConversation, StoredConversationTurn
from backend.storage.report_visibility import conversation_visible

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class AuthorizedConversation:
    conversation: StoredConversation
    turn: StoredConversationTurn | None = None


async def resolve_authorized_conversation(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID | None,
    access: DatasetAccess,
    *,
    action: str,
    include_deleted: bool = False,
    turn_id: uuid.UUID | None = None,
    required_dataset_id: uuid.UUID | None = None,
    required_turn_role: Literal["user", "assistant"] | None = None,
    required_capability: Capability | None = None,
    route_category: Literal["conversation", "turn"] = "conversation",
) -> AuthorizedConversation:
    """Resolve a Conversation and its Dataset grant without revealing denials."""
    if conversation_id is None and turn_id is None:
        raise ValueError("A Conversation or Turn identifier is required.")

    source: sa.FromClause = conversations_table
    if turn_id is not None:
        source = conversation_turns_table.join(
            conversations_table,
            conversation_turns_table.c.conversation_id == conversations_table.c.id,
        )

    scope = (
        source.join(
            datasets_table,
            sa.and_(
                datasets_table.c.workspace_id == conversations_table.c.workspace_id,
                datasets_table.c.id == conversations_table.c.dataset_id,
            ),
        )
        .outerjoin(
            workspace_members_table,
            sa.and_(
                workspace_members_table.c.workspace_id
                == conversations_table.c.workspace_id,
                workspace_members_table.c.user_id == user_id,
            ),
        )
        .outerjoin(
            dataset_members_table,
            sa.and_(
                dataset_members_table.c.workspace_id
                == conversations_table.c.workspace_id,
                dataset_members_table.c.dataset_id == conversations_table.c.dataset_id,
                dataset_members_table.c.user_id == user_id,
            ),
        )
    )
    permission_columns = (
        datasets_table.c.admin_only.label("dataset_admin_only"),
        workspace_members_table.c.role.label("workspace_role"),
        dataset_members_table.c.can_view.label("dataset_can_view"),
        dataset_members_table.c.can_chat.label("dataset_can_chat"),
    )
    statement = (
        (
            sa.select(ConversationRecord, ConversationTurnRecord, *permission_columns)
            if turn_id is not None
            else sa.select(ConversationRecord, *permission_columns)
        )
        .select_from(scope)
        .where(
            conversations_table.c.workspace_id == workspace_id,
            conversation_visible(workspace_id, user_id),
        )
    )
    if conversation_id is not None:
        statement = statement.where(conversations_table.c.id == conversation_id)
    if turn_id is not None:
        statement = statement.where(conversation_turns_table.c.id == turn_id)
    if required_turn_role is not None:
        statement = statement.where(
            conversation_turns_table.c.role == required_turn_role
        )
    if not include_deleted:
        statement = statement.where(conversations_table.c.soft_deleted_at.is_(None))

    async with metadata_session() as session:
        row = (await session.execute(statement)).one_or_none()

    has_dataset_access = row is not None and evaluate_dataset_access(
        row.workspace_role,
        admin_only=row.dataset_admin_only,
        can_view=row.dataset_can_view,
        can_chat=row.dataset_can_chat,
        access=access,
    )
    has_required_dataset = row is not None and (
        required_dataset_id is None or row[0].dataset_id == required_dataset_id
    )
    has_required_capability = (
        row is not None
        and row.workspace_role is not None
        and (
            required_capability is None
            or has_capability(Role(row.workspace_role), required_capability)
        )
    )
    if (
        not has_dataset_access
        or not has_required_dataset
        or not has_required_capability
    ):
        log_authorization_denied(
            action=action,
            required_dataset_access=access,
            required_workspace_capability=required_capability,
            route_category=route_category,
            target_logger=logger,
        )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                "Assistant turn not found for workspace"
                if required_turn_role == "assistant"
                else "Conversation not found for workspace"
            ),
        )

    assert row is not None
    record = row[0]
    turn_record = row[1] if turn_id is not None else None
    return AuthorizedConversation(
        conversation=StoredConversation(
            id=record.id,
            workspace_id=record.workspace_id,
            dataset_id=record.dataset_id,
            title=record.title,
            soft_deleted_at=record.soft_deleted_at,
            archived_at=record.archived_at,
            created_at=record.created_at,
        ),
        turn=(
            StoredConversationTurn(
                id=turn_record.id,
                conversation_id=turn_record.conversation_id,
                sequence=turn_record.sequence,
                role=turn_record.role,
                content=turn_record.content,
                sql_runs=list(turn_record.sql_runs),
                widget_spec=turn_record.widget_spec,
                visuals=turn_record.visuals,
                semantic_layer_version=turn_record.semantic_layer_version,
                context_policy_version=turn_record.context_policy_version,
                seeded_from_pin_id=turn_record.seeded_from_pin_id,
                seeded_mode=turn_record.seeded_mode,
                thinking_trace=list(turn_record.thinking_trace),
                follow_ups=list(turn_record.follow_ups),
                state=turn_record.state,
                origin=turn_record.origin,
                created_at=turn_record.created_at,
            )
            if turn_record is not None
            else None
        ),
    )
