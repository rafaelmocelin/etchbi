from __future__ import annotations

import uuid
from dataclasses import dataclass

import sqlalchemy as sa

from backend.models.schema import (
    AuditLogEntry,
    WorkspaceRole,
    users_table,
    workspace_members_table,
    workspaces_table,
)
from backend.permissions.resolver import Capability, has_capability
from backend.shared.db import metadata_session
from backend.shared.errors import (
    PermissionDenied,
    SessionInvalidCode,
    SessionInvalidError,
)


async def change_membership(
    workspace_id: uuid.UUID,
    actor_id: uuid.UUID,
    member_id: uuid.UUID,
    *,
    new_role: WorkspaceRole | None,
) -> sa.engine.RowMapping | None:
    """Change a colleague's role, or revoke membership when new_role is None.

    Lock both memberships in the same order for every decision. If two
    administrators change each other, the second sees its current role
    after the first commits. The acting Admin must still belong to the
    workspace and cannot be the member being removed.
    """
    if actor_id == member_id:
        raise PermissionDenied("Admins cannot change their own membership.")
    m, u = workspace_members_table.c, users_table.c
    async with metadata_session() as session:
        rows = await session.execute(
            sa.select(
                u.id, u.email, u.display_name, m.role, m.created_at.label("joined_at")
            )
            .join_from(workspace_members_table, users_table, u.id == m.user_id)
            .where(m.workspace_id == workspace_id, m.user_id.in_((actor_id, member_id)))
            .order_by(m.user_id)
            .with_for_update(of=workspace_members_table)
        )
        members = {r["id"]: r for r in rows.mappings()}
        actor = members.get(actor_id)
        if actor is None:
            raise SessionInvalidError(
                SessionInvalidCode.MEMBERSHIP_REVOKED,
                "Membership in this Workspace was revoked.",
            )
        if not has_capability(
            WorkspaceRole(actor["role"]), Capability.MANAGE_WORKSPACE
        ):
            raise PermissionDenied("Only a workspace admin can change memberships.")
        member = members.get(member_id)
        if member is None or member["role"] == new_role:
            return member

        target = sa.and_(m.workspace_id == workspace_id, m.user_id == member_id)
        payload: dict[str, object] = {"email": member["email"]}
        if new_role is None:
            await session.execute(sa.delete(workspace_members_table).where(target))
            event = "workspace.member_revoked"
            payload["role"] = member["role"]
        else:
            await session.execute(
                sa.update(workspace_members_table)
                .where(target)
                .values(role=new_role.value)
            )
            event = "workspace.member_role_changed"
            payload.update(previous_role=member["role"], new_role=new_role.value)
        session.add(
            AuditLogEntry(
                workspace_id=workspace_id,
                actor_user_id=actor_id,
                event_type=event,
                target_type="workspace_member",
                target_id=str(member_id),
                payload=payload,
            )
        )
        await session.commit()
        return member


async def set_tagging(workspace_id: uuid.UUID, tagging: str) -> None:
    async with metadata_session() as session:
        await session.execute(
            sa.update(workspaces_table)
            .where(workspaces_table.c.id == workspace_id)
            .values(tagging=tagging)
        )
        await session.commit()


@dataclass(frozen=True, slots=True)
class MembershipSummary:
    workspace_id: uuid.UUID
    workspace_name: str
    role: str


async def list_memberships_for_user(user_id: uuid.UUID) -> list[MembershipSummary]:
    """Every Workspace this User currently, actively belongs to.

    UX-004's membership-list endpoint. Deliberately a fresh, direct query
    rather than reusing `SessionContext.other_memberships`
    (`backend/auth/session_context.py`): that field is scoped to "every
    OTHER Workspace besides the one signed in right now" by design, so
    `resolve_session_context` can offer it as a switch target on both its
    success and failure paths without ever including the Workspace that is
    itself the subject of that call. The membership-list endpoint's
    contract is different — the plain, complete list, including the
    current Workspace, so the client can render "current" inline instead of
    reconciling two separate payloads — and this function also skips the
    two `users`/`workspaces` existence checks `resolve_session_context`
    does to validate one SPECIFIC (user, workspace) pair, which is not this
    function's job: the caller here is already known to be a real signed-in
    User (the route enforces that beforehand).

    `workspace_members` rows are hard-deleted on revoke (no soft-delete
    column — see `DELETE /api/workspaces/{id}/members/{member_id}`), so
    "currently an active member" is exactly "a row exists"; no status
    filter is needed or possible.
    """
    async with metadata_session() as session:
        rows = await session.execute(
            sa.select(
                workspace_members_table.c.workspace_id,
                workspace_members_table.c.role,
                workspaces_table.c.name.label("workspace_name"),
            )
            .select_from(
                workspace_members_table.join(
                    workspaces_table,
                    workspaces_table.c.id == workspace_members_table.c.workspace_id,
                )
            )
            .where(workspace_members_table.c.user_id == user_id)
            .order_by(workspaces_table.c.name.asc())
        )
        memberships = rows.mappings().all()

    return [
        MembershipSummary(
            workspace_id=m["workspace_id"],
            workspace_name=m["workspace_name"],
            role=m["role"],
        )
        for m in memberships
    ]
