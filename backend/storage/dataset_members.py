from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert

from backend.models.schema import (
    WorkspaceRole,
    dataset_members_table,
    datasets_table,
    users_table,
    workspace_members_table,
)
from backend.shared.db import metadata_session


@dataclass(frozen=True, slots=True)
class StoredDatasetGrant:
    dataset_id: uuid.UUID
    user_id: uuid.UUID
    workspace_id: uuid.UUID
    can_view: bool
    can_chat: bool
    granted_by: uuid.UUID | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class StoredDatasetMemberAccess:
    user_id: uuid.UUID
    email: str
    display_name: str
    role: WorkspaceRole
    can_view: bool
    can_chat: bool
    granted_by: uuid.UUID | None
    granted_at: datetime | None


class AdminOnlyDatasetGrantError(Exception):
    pass


async def get_grant(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    user_id: uuid.UUID,
) -> StoredDatasetGrant | None:
    async with metadata_session() as session:
        row = await session.execute(
            sa.select(dataset_members_table).where(
                dataset_members_table.c.workspace_id == workspace_id,
                dataset_members_table.c.dataset_id == dataset_id,
                dataset_members_table.c.user_id == user_id,
            )
        )
        record = row.mappings().one_or_none()

    if record is None:
        return None

    return _to_stored_grant(record)


async def set_grant(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    can_view: bool,
    can_chat: bool,
    granted_by: uuid.UUID | None,
) -> StoredDatasetGrant:
    normalized_can_view = can_view or can_chat
    async with metadata_session() as session:
        dataset_row = await session.execute(
            sa.select(datasets_table.c.admin_only).where(
                datasets_table.c.workspace_id == workspace_id,
                datasets_table.c.id == dataset_id,
            )
        )
        admin_only = dataset_row.scalar_one_or_none()
        if admin_only is None:
            raise ValueError("Dataset not found for workspace.")
        if admin_only:
            raise AdminOnlyDatasetGrantError(
                "Admin-only datasets cannot have member grants."
            )

        statement = pg_insert(dataset_members_table).values(
            dataset_id=dataset_id,
            user_id=user_id,
            workspace_id=workspace_id,
            can_view=normalized_can_view,
            can_chat=can_chat,
            granted_by=granted_by,
        )
        await session.execute(
            statement.on_conflict_do_update(
                index_elements=[
                    dataset_members_table.c.dataset_id,
                    dataset_members_table.c.user_id,
                ],
                set_={
                    "workspace_id": workspace_id,
                    "can_view": normalized_can_view,
                    "can_chat": can_chat,
                    "granted_by": granted_by,
                },
            )
        )
        await session.commit()

    grant = await get_grant(workspace_id, dataset_id, user_id)
    if grant is None:
        raise RuntimeError("Grant upsert completed without a persisted grant.")
    return grant


async def revoke_grant(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    user_id: uuid.UUID,
) -> bool:
    async with metadata_session() as session:
        result = await session.execute(
            sa.delete(dataset_members_table)
            .where(
                dataset_members_table.c.workspace_id == workspace_id,
                dataset_members_table.c.dataset_id == dataset_id,
                dataset_members_table.c.user_id == user_id,
            )
            .returning(dataset_members_table.c.dataset_id)
        )
        await session.commit()

    return result.scalar_one_or_none() is not None


async def accessible_dataset_ids(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
) -> set[uuid.UUID]:
    async with metadata_session() as session:
        rows = await session.execute(
            sa.select(dataset_members_table.c.dataset_id).where(
                dataset_members_table.c.workspace_id == workspace_id,
                dataset_members_table.c.user_id == user_id,
                dataset_members_table.c.can_view.is_(True),
            )
        )
        return set(rows.scalars().all())


async def chat_accessible_dataset_ids(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
) -> set[uuid.UUID]:
    """Dataset ids for which this user has an explicit Chat grant."""
    async with metadata_session() as session:
        rows = await session.execute(
            sa.select(dataset_members_table.c.dataset_id).where(
                dataset_members_table.c.workspace_id == workspace_id,
                dataset_members_table.c.user_id == user_id,
                dataset_members_table.c.can_chat.is_(True),
            )
        )
        return set(rows.scalars().all())


async def list_member_access_for_dataset(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
) -> list[StoredDatasetMemberAccess]:
    async with metadata_session() as session:
        rows = await session.execute(
            sa.select(
                users_table.c.id.label("user_id"),
                users_table.c.email,
                users_table.c.display_name,
                workspace_members_table.c.role,
                dataset_members_table.c.can_view,
                dataset_members_table.c.can_chat,
                dataset_members_table.c.granted_by,
                dataset_members_table.c.created_at.label("granted_at"),
            )
            .select_from(
                workspace_members_table.join(
                    users_table,
                    users_table.c.id == workspace_members_table.c.user_id,
                ).outerjoin(
                    dataset_members_table,
                    sa.and_(
                        dataset_members_table.c.workspace_id
                        == workspace_members_table.c.workspace_id,
                        dataset_members_table.c.user_id
                        == workspace_members_table.c.user_id,
                        dataset_members_table.c.dataset_id == dataset_id,
                    ),
                )
            )
            .where(
                workspace_members_table.c.workspace_id == workspace_id,
                workspace_members_table.c.role != WorkspaceRole.ADMIN.value,
            )
            .order_by(
                users_table.c.display_name.asc(),
                users_table.c.email.asc(),
            )
        )
        return [_to_member_access(record) for record in rows.mappings().all()]


def _to_stored_grant(record: sa.RowMapping) -> StoredDatasetGrant:
    return StoredDatasetGrant(
        dataset_id=record["dataset_id"],
        user_id=record["user_id"],
        workspace_id=record["workspace_id"],
        can_view=record["can_view"],
        can_chat=record["can_chat"],
        granted_by=record["granted_by"],
        created_at=record["created_at"],
    )


def _to_member_access(record: sa.RowMapping) -> StoredDatasetMemberAccess:
    return StoredDatasetMemberAccess(
        user_id=record["user_id"],
        email=record["email"],
        display_name=record["display_name"],
        role=WorkspaceRole(record["role"]),
        can_view=bool(record["can_view"]),
        can_chat=bool(record["can_chat"]),
        granted_by=record["granted_by"],
        granted_at=record["granted_at"],
    )
