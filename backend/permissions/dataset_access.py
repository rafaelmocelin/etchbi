from __future__ import annotations

import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import cast

import sqlalchemy as sa
from fastapi import Depends, Request
from fastapi.params import Depends as DependsParam

from backend.models.schema import (
    dataset_members_table,
    datasets_table,
    workspace_members_table,
)
from backend.permissions.denial_telemetry import log_authorization_denied
from backend.permissions.resolver import Capability, Role, has_capability
from backend.shared.db import metadata_session
from backend.shared.errors import (
    PermissionDenied,
    SessionInvalidCode,
    SessionInvalidError,
)

__all__ = [
    "DatasetAccess",
    "DatasetAccessResolution",
    "evaluate_dataset_access",
    "require_dataset_access",
    "resolve_dataset_access",
    "resolve_dataset_access_resolution",
]


class DatasetAccess(StrEnum):
    VIEW = "view"
    CHAT = "chat"


_REQUIRED_CAPABILITY = {
    DatasetAccess.VIEW: Capability.VIEW_DATASET,
    DatasetAccess.CHAT: Capability.CHAT_DATASET,
}


def evaluate_dataset_access(
    role_value: str | Role | None,
    *,
    admin_only: bool | None,
    can_view: bool | None,
    can_chat: bool | None,
    access: DatasetAccess,
) -> bool:
    """Evaluate one joined role, Dataset, and grant row."""
    if role_value is None:
        return False

    role = Role(role_value)
    if role is Role.ADMIN:
        return True
    if admin_only is None:
        return False
    if admin_only:
        return False
    if not has_capability(role, _REQUIRED_CAPABILITY[access]):
        return False
    if access is DatasetAccess.VIEW:
        return bool(can_view)
    return bool(can_chat)


@dataclass(frozen=True, slots=True)
class DatasetAccessResolution:
    """The one query behind `resolve_dataset_access`, kept legible to callers
    that must distinguish two different denials a bare bool collapses.

    ``role`` is `None` exactly when there is no active `workspace_members`
    row for (workspace_id, user_id) — the session itself is dead (UX-016),
    not an ordinary access denial. When ``role`` is not `None`, the caller IS
    an active member of this Workspace, and ``granted`` says whether the
    role/grant/admin-only matrix actually allows the requested
    `DatasetAccess` level.
    """

    role: Role | None
    granted: bool


async def resolve_dataset_access_resolution(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    dataset_id: uuid.UUID,
    access: DatasetAccess,
) -> DatasetAccessResolution:
    async with metadata_session() as session:
        row = await session.execute(
            sa.select(
                workspace_members_table.c.role,
                datasets_table.c.admin_only,
                dataset_members_table.c.can_view,
                dataset_members_table.c.can_chat,
            )
            .select_from(
                workspace_members_table.outerjoin(
                    datasets_table,
                    sa.and_(
                        datasets_table.c.workspace_id
                        == workspace_members_table.c.workspace_id,
                        datasets_table.c.id == dataset_id,
                    ),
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
                workspace_members_table.c.user_id == user_id,
            )
        )
        match = row.mappings().one_or_none()

    if match is None:
        return DatasetAccessResolution(role=None, granted=False)

    granted = evaluate_dataset_access(
        match["role"],
        admin_only=match["admin_only"],
        can_view=match["can_view"],
        can_chat=match["can_chat"],
        access=access,
    )
    return DatasetAccessResolution(role=Role(match["role"]), granted=granted)


async def resolve_dataset_access(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    dataset_id: uuid.UUID,
    access: DatasetAccess,
) -> bool:
    resolution = await resolve_dataset_access_resolution(
        workspace_id, user_id, dataset_id, access
    )
    return resolution.granted


def require_dataset_access(access: DatasetAccess) -> DependsParam:
    """FastAPI dependency that guards a route by dataset-scoped access
    (view/chat).

    UX-016: distinguishes two different denials that used to collapse into
    the same plain 403 — mirrors `require_capability`'s split:

    - No active `workspace_members` row at all means the session itself is
      dead, so this raises `SessionInvalidError(MEMBERSHIP_REVOKED)` (typed
      401, cleared cookie) instead of a bare `PermissionDenied`.
    - An ACTIVE member who holds every relevant workspace capability but has
      no `dataset_members` grant for this Dataset (or whose role/grant
      otherwise falls short) is an ordinary, legitimate denial and still
      raises `PermissionDenied` (403) exactly as before.

    Both branches happen as a FastAPI dependency, before the route handler
    runs, and both still emit the privacy-safe
    ``conversation_authorization_denied`` event (``route_category="route"``)
    so neither is a silent failure invisible to denial telemetry, matching
    `require_capability`'s behavior.
    """

    async def dependency(
        workspace_id: uuid.UUID,
        dataset_id: uuid.UUID,
        request: Request,
    ) -> None:
        if not hasattr(request.state, "user_id"):
            raise PermissionDenied("Unauthenticated request")

        user_id: uuid.UUID = request.state.user_id
        resolution = await resolve_dataset_access_resolution(
            workspace_id, user_id, dataset_id, access
        )

        if resolution.role is None:
            log_authorization_denied(
                action=f"require_dataset_access:{access.value}",
                required_dataset_access=access,
                route_category="route",
            )
            raise SessionInvalidError(
                SessionInvalidCode.MEMBERSHIP_REVOKED,
                "Membership in this Workspace was revoked.",
            )

        if not resolution.granted:
            log_authorization_denied(
                action=f"require_dataset_access:{access.value}",
                required_dataset_access=access,
                route_category="route",
            )
            raise PermissionDenied(f"Missing dataset access: {access}")

    return cast(DependsParam, Depends(dependency))
