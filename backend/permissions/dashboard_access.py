from __future__ import annotations

import uuid
from collections.abc import Sequence

import sqlalchemy as sa

from backend.models.schema import (
    DashboardVisibility,
    dashboard_members_table,
    dashboards_table,
    dataset_members_table,
    datasets_table,
    workspace_members_table,
)
from backend.permissions.dataset_access import (
    DatasetAccess,
    evaluate_dataset_access,
)
from backend.permissions.resolver import Capability, Role, has_capability, resolve_role
from backend.shared.db import metadata_session
from backend.storage.dashboard_sharing import (
    StoredDashboardShareLink,
    resolve_share_token,
)
from backend.storage.dashboards import StoredDashboard

__all__ = [
    "dashboard_access_by_id",
    "filter_dashboard_view_access",
    "resolve_dashboard_edit_access",
    "resolve_dashboard_share_manage",
    "resolve_dashboard_view_access",
]


async def filter_dashboard_view_access(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID | None,
    dashboards: Sequence[StoredDashboard],
) -> list[StoredDashboard]:
    """Return only Dashboards the actor may hydrate, preserving list order.

    This is the batched form of the detail authorization predicate. Gallery
    endpoints must apply the same private/grant/Dataset policy before titles
    and layout previews leave the server, without adding one permission query
    per Dashboard card.
    """
    allowed = await dashboard_access_by_id(workspace_id, user_id, dashboards)
    return [dashboard for dashboard in dashboards if dashboard.id in allowed]


async def dashboard_access_by_id(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID | None,
    dashboards: Sequence[StoredDashboard],
) -> dict[uuid.UUID, Capability]:
    """Highest direct Report right for each accessible id, from one snapshot."""
    if user_id is None or not dashboards:
        return {}

    dashboard_ids = [dashboard.id for dashboard in dashboards]
    async with metadata_session() as session:
        rows = await session.execute(
            sa.select(
                dashboards_table.c.id.label("dashboard_id"),
                dashboards_table.c.visibility,
                dashboards_table.c.published_version_id,
                dashboards_table.c.created_by,
                workspace_members_table.c.role,
                dashboard_members_table.c.user_id.label("granted_user_id"),
                datasets_table.c.admin_only,
                dataset_members_table.c.can_view,
                dataset_members_table.c.can_chat,
            )
            .select_from(
                dashboards_table.join(
                    workspace_members_table,
                    sa.and_(
                        workspace_members_table.c.workspace_id
                        == dashboards_table.c.workspace_id,
                        workspace_members_table.c.user_id == user_id,
                    ),
                )
                .join(
                    datasets_table,
                    sa.and_(
                        datasets_table.c.workspace_id
                        == dashboards_table.c.workspace_id,
                        datasets_table.c.id == dashboards_table.c.dataset_id,
                    ),
                )
                .outerjoin(
                    dataset_members_table,
                    sa.and_(
                        dataset_members_table.c.workspace_id
                        == dashboards_table.c.workspace_id,
                        dataset_members_table.c.dataset_id
                        == dashboards_table.c.dataset_id,
                        dataset_members_table.c.user_id == user_id,
                    ),
                )
                .outerjoin(
                    dashboard_members_table,
                    sa.and_(
                        dashboard_members_table.c.workspace_id
                        == dashboards_table.c.workspace_id,
                        dashboard_members_table.c.dashboard_id == dashboards_table.c.id,
                        dashboard_members_table.c.user_id == user_id,
                    ),
                )
            )
            .where(
                dashboards_table.c.workspace_id == workspace_id,
                dashboards_table.c.id.in_(dashboard_ids),
            )
        )
        access_rows = rows.mappings().all()

    allowed: dict[uuid.UUID, Capability] = {}
    for row in access_rows:
        role = Role(row["role"])
        report_id = row["dashboard_id"]
        if role is Role.ADMIN:
            allowed[report_id] = Capability.DASHBOARD_EDIT
            continue
        if row["admin_only"]:
            continue
        visibility = DashboardVisibility(row["visibility"])
        # Only legacy workspace-wide drafts have an independent audience.
        # Ownership or a named grant must never restore a removed Dataset grant.
        workspace_draft = (
            visibility is DashboardVisibility.WORKSPACE
            and row["published_version_id"] is None
        )
        if not workspace_draft and not evaluate_dataset_access(
            role,
            admin_only=row["admin_only"],
            can_view=row["can_view"],
            can_chat=row["can_chat"],
            access=DatasetAccess.VIEW,
        ):
            continue
        collaborator = (
            visibility is not DashboardVisibility.PRIVATE
            or row["created_by"] == user_id
        )
        if collaborator and has_capability(role, Capability.DASHBOARD_EDIT):
            allowed[report_id] = Capability.DASHBOARD_EDIT
        elif (collaborator or row["granted_user_id"] is not None) and has_capability(
            role, Capability.DASHBOARD_VIEW
        ):
            allowed[report_id] = Capability.DASHBOARD_VIEW
    return allowed


async def resolve_dashboard_view_access(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID | None,
    dashboard: StoredDashboard,
    *,
    share_token: str | None = None,
    share_link: StoredDashboardShareLink | None = None,
) -> bool:
    if share_token is not None:
        # A share link grants viewing to a signed-in member of the Workspace,
        # never to an anonymous or outside caller (ADR 0011, amended
        # 2026-10-01). The token decides which report and that it is live.
        if dashboard.published_version_id is None:
            return False
        if user_id is None or await resolve_role(workspace_id, user_id) is None:
            return False
        # Reuse a caller-resolved link when available so the share-token row
        # is fetched once per request instead of once for access + once for
        # the saved-view payload.
        if share_link is not None:
            return True
        return (
            await resolve_share_token(workspace_id, dashboard.id, share_token)
        ) is not None

    return bool(await filter_dashboard_view_access(workspace_id, user_id, [dashboard]))


async def resolve_dashboard_share_manage(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    dashboard: StoredDashboard,
) -> bool:
    allowed = await dashboard_access_by_id(workspace_id, user_id, [dashboard])
    return allowed.get(dashboard.id) is Capability.DASHBOARD_EDIT


async def resolve_dashboard_edit_access(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    dashboard: StoredDashboard,
) -> bool:
    """Named viewers never acquire draft access from their Workspace role.

    Editing and sharing have the same audience. A private Report's creator
    needs Dataset access. Admins retain access to all Reports.
    """
    return await resolve_dashboard_share_manage(workspace_id, user_id, dashboard)
