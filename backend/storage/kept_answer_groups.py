"""Storage for complete Kept Answers and their version-bound visual Pins."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.schema import (
    KeptAnswerGroup,
    KeptAnswerGroupItem,
    conversation_turns_table,
    conversations_table,
    datasets_table,
    kept_answer_group_items_table,
    kept_answer_groups_table,
    kept_answer_versions_table,
    pins_table,
)
from backend.shared.db import metadata_session
from backend.shared.jsonable import json_safe
from backend.shared.retention import RESTORE_WINDOW
from backend.storage.pins import standalone_pin_filter

RestoreResult = Literal["restored", "not_found", "expired"]


def saved_items(
    workspace_id: uuid.UUID,
    dataset_ids: Sequence[uuid.UUID],
    *,
    include_archived: bool = False,
    include_deleted: bool = False,
) -> sa.Subquery:
    """One row per library entry for pagination and Dataset usage."""

    def items(
        table: sa.Table, kind: str
    ) -> sa.Select[tuple[uuid.UUID, uuid.UUID, datetime, str]]:
        c = table.c
        query = sa.select(
            c.id.label("id"),
            c.dataset_id.label("dataset_id"),
            c.created_at.label("created_at"),
            sa.literal(kind).label("kind"),
        ).where(c.workspace_id == workspace_id, c.dataset_id.in_(dataset_ids))
        if table is pins_table:
            query = query.where(standalone_pin_filter())
        if not include_archived:
            query = query.where(c.archived_at.is_(None))
        if not include_deleted:
            query = query.where(c.soft_deleted_at.is_(None))
        return query

    return sa.union_all(
        items(kept_answer_groups_table, "answer"), items(pins_table, "visual")
    ).subquery("saved_items")


@dataclass(frozen=True, slots=True)
class StoredKeptAnswerGroupItem:
    id: uuid.UUID
    workspace_id: uuid.UUID
    group_id: uuid.UUID
    dataset_id: uuid.UUID
    visual_id: str
    ordinal: int
    pin_id: uuid.UUID
    saved_pin_version_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class StoredKeptAnswerGroup:
    id: uuid.UUID
    workspace_id: uuid.UUID
    dataset_id: uuid.UUID
    conversation_id: uuid.UUID | None
    turn_id: uuid.UUID | None
    title: str
    original_question: str
    original_markdown: str
    source_provenance: dict[str, object]
    created_at: datetime
    created_by: uuid.UUID | None
    archived_at: datetime | None
    soft_deleted_at: datetime | None
    items: tuple[StoredKeptAnswerGroupItem, ...]


@dataclass(frozen=True, slots=True)
class KeptAnswerGroupItemDraft:
    visual_id: str
    ordinal: int
    pin_id: uuid.UUID
    saved_pin_version_id: uuid.UUID


async def create_kept_answer_group_in_session(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    conversation_id: uuid.UUID | None,
    turn_id: uuid.UUID | None,
    title: str,
    original_question: str,
    original_markdown: str,
    source_provenance: dict[str, object],
    created_by: uuid.UUID | None,
    items: Sequence[KeptAnswerGroupItemDraft],
    group_id: uuid.UUID | None = None,
) -> StoredKeptAnswerGroup:
    """Create a group and its ordered items without committing the caller's session."""
    if not items:
        raise ValueError("A Kept Answer group must contain at least one visual.")
    if len({item.visual_id for item in items}) != len(items):
        raise ValueError("A visual may appear only once in a Kept Answer group.")
    if len({item.ordinal for item in items}) != len(items):
        raise ValueError("Ordinals must be unique within a Kept Answer group.")

    dataset_exists = await session.scalar(
        sa.select(sa.literal(True)).where(
            datasets_table.c.workspace_id == workspace_id,
            datasets_table.c.id == dataset_id,
        )
    )
    if dataset_exists is None:
        raise ValueError("Dataset not found for workspace.")

    if conversation_id is not None:
        source_matches = await session.scalar(
            sa.select(sa.literal(True)).where(
                conversations_table.c.id == conversation_id,
                conversations_table.c.workspace_id == workspace_id,
                conversations_table.c.dataset_id == dataset_id,
            )
        )
        if source_matches is None:
            raise ValueError("Source conversation not found for workspace and Dataset.")
    if turn_id is not None:
        turn_stmt = (
            sa.select(sa.literal(True))
            .select_from(
                conversation_turns_table.join(
                    conversations_table,
                    conversation_turns_table.c.conversation_id
                    == conversations_table.c.id,
                )
            )
            .where(
                conversation_turns_table.c.id == turn_id,
                conversations_table.c.workspace_id == workspace_id,
                conversations_table.c.dataset_id == dataset_id,
            )
        )
        if conversation_id is not None:
            turn_stmt = turn_stmt.where(
                conversation_turns_table.c.conversation_id == conversation_id
            )
        if await session.scalar(turn_stmt) is None:
            raise ValueError("Source turn not found for workspace and Dataset.")

    pin_ids = {item.pin_id for item in items}
    version_ids = {item.saved_pin_version_id for item in items}
    pins = (
        await session.execute(
            sa.select(pins_table.c.id, pins_table.c.dataset_id).where(
                pins_table.c.workspace_id == workspace_id,
                pins_table.c.id.in_(pin_ids),
            )
        )
    ).all()
    if len(pins) != len(pin_ids) or any(row.dataset_id != dataset_id for row in pins):
        raise ValueError(
            "Every group item must reference a Pin in its workspace and Dataset."
        )

    versions = (
        await session.execute(
            sa.select(
                kept_answer_versions_table.c.id,
                kept_answer_versions_table.c.pin_id,
            ).where(
                kept_answer_versions_table.c.workspace_id == workspace_id,
                kept_answer_versions_table.c.id.in_(version_ids),
            )
        )
    ).all()
    version_pin = {row.id: row.pin_id for row in versions}
    if len(version_pin) != len(version_ids) or any(
        version_pin.get(item.saved_pin_version_id) != item.pin_id for item in items
    ):
        raise ValueError("Each saved recipe version must belong to its item's Pin.")

    model = KeptAnswerGroup(
        id=group_id or uuid.uuid4(),
        workspace_id=workspace_id,
        dataset_id=dataset_id,
        conversation_id=conversation_id,
        turn_id=turn_id,
        title=title,
        original_question=original_question,
        original_markdown=original_markdown,
        source_provenance=json_safe(source_provenance),
        created_by=created_by,
    )
    session.add(model)
    await session.flush()
    session.add_all(
        [
            KeptAnswerGroupItem(
                id=uuid.uuid4(),
                workspace_id=workspace_id,
                group_id=model.id,
                dataset_id=dataset_id,
                visual_id=item.visual_id,
                ordinal=item.ordinal,
                pin_id=item.pin_id,
                saved_pin_version_id=item.saved_pin_version_id,
            )
            for item in items
        ]
    )
    await session.flush()
    stored_group = await get_kept_answer_group_in_session(
        session, workspace_id, model.id
    )
    assert stored_group is not None
    return stored_group


async def create_kept_answer_group(
    *,
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    conversation_id: uuid.UUID | None,
    turn_id: uuid.UUID | None,
    title: str,
    original_question: str,
    original_markdown: str,
    source_provenance: dict[str, object],
    created_by: uuid.UUID | None,
    items: Sequence[KeptAnswerGroupItemDraft],
    group_id: uuid.UUID | None = None,
) -> StoredKeptAnswerGroup:
    async with metadata_session() as session:
        group = await create_kept_answer_group_in_session(
            session,
            workspace_id=workspace_id,
            dataset_id=dataset_id,
            conversation_id=conversation_id,
            turn_id=turn_id,
            title=title,
            original_question=original_question,
            original_markdown=original_markdown,
            source_provenance=source_provenance,
            created_by=created_by,
            items=items,
            group_id=group_id,
        )
        await session.commit()
        return group


async def get_kept_answer_group(
    workspace_id: uuid.UUID,
    group_id: uuid.UUID,
    *,
    include_deleted: bool = False,
) -> StoredKeptAnswerGroup | None:
    async with metadata_session() as session:
        return await get_kept_answer_group_in_session(
            session, workspace_id, group_id, include_deleted=include_deleted
        )


async def get_kept_answer_group_in_session(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    group_id: uuid.UUID,
    *,
    include_deleted: bool = False,
) -> StoredKeptAnswerGroup | None:
    stmt = sa.select(KeptAnswerGroup).where(
        kept_answer_groups_table.c.workspace_id == workspace_id,
        kept_answer_groups_table.c.id == group_id,
    )
    if not include_deleted:
        stmt = stmt.where(kept_answer_groups_table.c.soft_deleted_at.is_(None))
    group = (await session.execute(stmt)).scalar_one_or_none()
    if group is None:
        return None
    item_models = (
        (
            await session.execute(
                sa.select(KeptAnswerGroupItem)
                .where(
                    kept_answer_group_items_table.c.workspace_id == workspace_id,
                    kept_answer_group_items_table.c.group_id == group_id,
                )
                .order_by(
                    kept_answer_group_items_table.c.ordinal,
                    kept_answer_group_items_table.c.id,
                )
            )
        )
        .scalars()
        .all()
    )
    return StoredKeptAnswerGroup(
        id=group.id,
        workspace_id=group.workspace_id,
        dataset_id=group.dataset_id,
        conversation_id=group.conversation_id,
        turn_id=group.turn_id,
        title=group.title,
        original_question=group.original_question,
        original_markdown=group.original_markdown,
        source_provenance=dict(group.source_provenance),
        created_at=group.created_at,
        created_by=group.created_by,
        archived_at=group.archived_at,
        soft_deleted_at=group.soft_deleted_at,
        items=tuple(_to_stored_item(item) for item in item_models),
    )


async def list_kept_answer_groups(
    workspace_id: uuid.UUID,
    *,
    dataset_id: uuid.UUID | None = None,
    include_archived: bool = False,
    include_deleted: bool = False,
) -> list[StoredKeptAnswerGroup]:
    async with metadata_session() as session:
        stmt = sa.select(kept_answer_groups_table.c.id).where(
            kept_answer_groups_table.c.workspace_id == workspace_id
        )
        if dataset_id is not None:
            stmt = stmt.where(kept_answer_groups_table.c.dataset_id == dataset_id)
        if not include_archived:
            stmt = stmt.where(kept_answer_groups_table.c.archived_at.is_(None))
        if not include_deleted:
            stmt = stmt.where(kept_answer_groups_table.c.soft_deleted_at.is_(None))
        ids = (
            (
                await session.execute(
                    stmt.order_by(
                        kept_answer_groups_table.c.created_at.desc(),
                        kept_answer_groups_table.c.id.desc(),
                    )
                )
            )
            .scalars()
            .all()
        )
        return await get_kept_answer_groups_in_session(
            session, workspace_id, ids, include_deleted=include_deleted
        )


async def get_kept_answer_groups_in_session(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    group_ids: Sequence[uuid.UUID],
    *,
    include_deleted: bool = False,
) -> list[StoredKeptAnswerGroup]:
    """Load groups and ordered items using two bounded queries."""
    if not group_ids:
        return []
    groups_stmt = sa.select(KeptAnswerGroup).where(
        kept_answer_groups_table.c.workspace_id == workspace_id,
        kept_answer_groups_table.c.id.in_(group_ids),
    )
    if not include_deleted:
        groups_stmt = groups_stmt.where(
            kept_answer_groups_table.c.soft_deleted_at.is_(None)
        )
    groups = (await session.execute(groups_stmt)).scalars().all()
    item_models = (
        (
            await session.execute(
                sa.select(KeptAnswerGroupItem)
                .where(
                    kept_answer_group_items_table.c.workspace_id == workspace_id,
                    kept_answer_group_items_table.c.group_id.in_(group_ids),
                )
                .order_by(
                    kept_answer_group_items_table.c.group_id,
                    kept_answer_group_items_table.c.ordinal,
                    kept_answer_group_items_table.c.id,
                )
            )
        )
        .scalars()
        .all()
    )
    items_by_group: dict[uuid.UUID, list[StoredKeptAnswerGroupItem]] = {}
    for item in item_models:
        items_by_group.setdefault(item.group_id, []).append(_to_stored_item(item))
    return [
        StoredKeptAnswerGroup(
            id=group.id,
            workspace_id=group.workspace_id,
            dataset_id=group.dataset_id,
            conversation_id=group.conversation_id,
            turn_id=group.turn_id,
            title=group.title,
            original_question=group.original_question,
            original_markdown=group.original_markdown,
            source_provenance=dict(group.source_provenance),
            created_at=group.created_at,
            created_by=group.created_by,
            archived_at=group.archived_at,
            soft_deleted_at=group.soft_deleted_at,
            items=tuple(items_by_group.get(group.id, [])),
        )
        for group in groups
    ]


async def archive_kept_answer_group(
    workspace_id: uuid.UUID,
    group_id: uuid.UUID,
    *,
    archived_at: datetime | None = None,
) -> StoredKeptAnswerGroup | None:
    async with metadata_session() as session:
        await session.execute(
            sa.update(kept_answer_groups_table)
            .where(
                kept_answer_groups_table.c.workspace_id == workspace_id,
                kept_answer_groups_table.c.id == group_id,
                kept_answer_groups_table.c.soft_deleted_at.is_(None),
            )
            .values(archived_at=archived_at or datetime.now(UTC))
        )
        group = await get_kept_answer_group_in_session(session, workspace_id, group_id)
        await session.commit()
        return group


async def unarchive_kept_answer_group(
    workspace_id: uuid.UUID, group_id: uuid.UUID
) -> StoredKeptAnswerGroup | None:
    async with metadata_session() as session:
        await session.execute(
            sa.update(kept_answer_groups_table)
            .where(
                kept_answer_groups_table.c.workspace_id == workspace_id,
                kept_answer_groups_table.c.id == group_id,
                kept_answer_groups_table.c.soft_deleted_at.is_(None),
            )
            .values(archived_at=None)
        )
        group = await get_kept_answer_group_in_session(session, workspace_id, group_id)
        await session.commit()
        return group


async def restore_kept_answer_group(
    workspace_id: uuid.UUID,
    group_id: uuid.UUID,
    *,
    now: datetime | None = None,
    restore_window: timedelta = RESTORE_WINDOW,
) -> RestoreResult:
    resolved_now = now or datetime.now(UTC)
    async with metadata_session() as session:
        row = await session.execute(
            sa.select(kept_answer_groups_table.c.soft_deleted_at)
            .where(
                kept_answer_groups_table.c.workspace_id == workspace_id,
                kept_answer_groups_table.c.id == group_id,
            )
            .with_for_update()
        )
        deleted_at = row.scalar_one_or_none()
        if deleted_at is None:
            exists = await session.scalar(
                sa.select(sa.literal(True)).where(
                    kept_answer_groups_table.c.workspace_id == workspace_id,
                    kept_answer_groups_table.c.id == group_id,
                    kept_answer_groups_table.c.soft_deleted_at.is_(None),
                )
            )
            return "restored" if exists else "not_found"
        if deleted_at < resolved_now - restore_window:
            return "expired"
        await session.execute(
            sa.update(kept_answer_groups_table)
            .where(
                kept_answer_groups_table.c.workspace_id == workspace_id,
                kept_answer_groups_table.c.id == group_id,
            )
            .values(soft_deleted_at=None)
        )
        await session.commit()
        return "restored"


async def delete_kept_answer_group(
    workspace_id: uuid.UUID,
    group_id: uuid.UUID,
    *,
    deleted_at: datetime | None = None,
) -> bool:
    """Soft delete only the group; child Pins remain independently usable."""
    async with metadata_session() as session:
        result = await session.execute(
            sa.update(kept_answer_groups_table)
            .where(
                kept_answer_groups_table.c.workspace_id == workspace_id,
                kept_answer_groups_table.c.id == group_id,
                kept_answer_groups_table.c.soft_deleted_at.is_(None),
            )
            .values(soft_deleted_at=deleted_at or datetime.now(UTC), archived_at=None)
            .returning(kept_answer_groups_table.c.id)
        )
        deleted = result.scalar_one_or_none() is not None
        await session.commit()
        return deleted


def _to_stored_item(model: KeptAnswerGroupItem) -> StoredKeptAnswerGroupItem:
    return StoredKeptAnswerGroupItem(
        id=model.id,
        workspace_id=model.workspace_id,
        group_id=model.group_id,
        dataset_id=model.dataset_id,
        visual_id=model.visual_id,
        ordinal=model.ordinal,
        pin_id=model.pin_id,
        saved_pin_version_id=model.saved_pin_version_id,
    )
