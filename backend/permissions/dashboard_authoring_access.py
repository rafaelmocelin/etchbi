from __future__ import annotations

import uuid

import sqlalchemy as sa
from fastapi import HTTPException

from backend.models.schema import conversations_table
from backend.permissions.conversation_access import resolve_authorized_conversation
from backend.permissions.dataset_access import DatasetAccess, resolve_dataset_access
from backend.shared.db import metadata_session
from backend.shared.errors import PermissionDenied
from backend.storage.dashboards import StoredDashboard

__all__ = [
    "authorize_dashboard_authoring_access",
    "can_view_dashboard_authoring",
]


async def authorize_dashboard_authoring_access(
    *,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    dashboard: StoredDashboard,
    access: DatasetAccess,
    action: str,
) -> None:
    """Authorize a caller against a dashboard's authoring surface.

    The authoring surface (Brief read, builder panel propose/build/refine/ask,
    history) is gated on the linked authoring Conversation's Dataset grant
    when that Conversation record still exists — even soft-deleted, since
    authoring history must remain readable after the conversation itself is
    removed. When no authoring Conversation is linked yet, this falls back to
    a direct Dataset-access check. This is the single policy shared by
    dashboard hydration, the standalone Dashboard Brief endpoint, and every
    authoring-panel route, so they can never authorize on divergent rules.
    """
    conversation_id = dashboard.authoring_conversation_id
    record_exists = False
    if conversation_id is not None:
        async with metadata_session() as session:
            record_exists = bool(
                await session.scalar(
                    sa.select(sa.literal(True)).where(
                        conversations_table.c.workspace_id == workspace_id,
                        conversations_table.c.id == conversation_id,
                    )
                )
            )
    if conversation_id is not None and record_exists:
        await resolve_authorized_conversation(
            workspace_id,
            user_id,
            conversation_id,
            access,
            action=action,
            include_deleted=True,
            required_dataset_id=dashboard.dataset_id,
            route_category="conversation",
        )
        return
    if not await resolve_dataset_access(
        workspace_id,
        user_id,
        dashboard.dataset_id,
        access,
    ):
        raise PermissionDenied(f"Missing dataset access: {access}")


async def can_view_dashboard_authoring(
    *,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    dashboard: StoredDashboard,
) -> bool:
    """Whether the caller may view this dashboard's authoring-derived state.

    Used to gate ``authoring`` in dashboard hydration: a caller who cannot see
    the authoring trail must not see what it produced either.
    """
    try:
        await authorize_dashboard_authoring_access(
            workspace_id=workspace_id,
            user_id=user_id,
            dashboard=dashboard,
            access=DatasetAccess.VIEW,
            action="dashboard_authoring_meta",
        )
    except (HTTPException, PermissionDenied):
        return False
    return True
