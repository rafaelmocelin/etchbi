"""Report audience predicates for queries over already authorized Datasets."""

from __future__ import annotations

import uuid

import sqlalchemy as sa

from backend.models.schema import (
    DashboardVisibility,
    WorkspaceRole,
    conversations_table,
    dashboard_members_table,
    dashboards_table,
    workspace_members_table,
)


def report_visible(
    workspace_id: uuid.UUID, user_id: uuid.UUID | None, *, editor_only: bool = False
) -> sa.ColumnElement[bool]:
    """Visible entries in an authorized Dataset, as in list_dashboards_endpoint.

    A named viewer may see the publication. Drafts and authoring history
    require edit rights, independently of any viewer grant.
    """
    if user_id is None:
        return sa.false()
    m, g, d = workspace_members_table.c, dashboard_members_table.c, dashboards_table.c
    role = (
        sa.select(m.role)
        .where(m.workspace_id == workspace_id, m.user_id == user_id)
        .correlate(None)
        .scalar_subquery()
    )
    audience = sa.or_(
        d.visibility.in_(
            (DashboardVisibility.DATASET.value, DashboardVisibility.WORKSPACE.value)
        ),
        d.created_by == user_id,
    )
    editor = sa.or_(
        role == WorkspaceRole.ADMIN.value,
        sa.and_(role == WorkspaceRole.MEMBER.value, audience),
    )
    if editor_only:
        return sa.and_(d.workspace_id == workspace_id, editor)
    granted = sa.exists().where(
        g.workspace_id == workspace_id, g.dashboard_id == d.id, g.user_id == user_id
    )
    reader = sa.and_(
        role.is_not(None),
        d.published_version_id.is_not(None),
        sa.or_(audience, granted),
    )
    return sa.and_(d.workspace_id == workspace_id, sa.or_(editor, reader))


def conversation_visible(
    workspace_id: uuid.UUID, user_id: uuid.UUID | None
) -> sa.ColumnElement[bool]:
    """Ordinary chats are Dataset-scoped. An authoring chat also needs its Report.

    Keep the audience when an editor archives or trashes the Report. SQL NULL
    (for example a missing creator) must never count as an affirmative grant.
    """
    d, c = dashboards_table.c, conversations_table.c
    return ~sa.exists().where(
        d.workspace_id == workspace_id,
        d.authoring_conversation_id == c.id,
        sa.or_(
            d.dataset_id != c.dataset_id,
            report_visible(workspace_id, user_id, editor_only=True).is_not(True),
        ),
    )
