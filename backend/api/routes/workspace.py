from __future__ import annotations

import csv
import io
import json
import uuid
from datetime import datetime
from typing import Literal, cast

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from pydantic import BaseModel

from backend.api.middleware.auth import require_active_session, require_workspace_scope
from backend.models.schema import (
    AuditLogEntry,
    WorkspaceRole,
    WorkspaceTagging,
    users_table,
    workspace_members_table,
    workspaces_table,
)
from backend.permissions import require_capability
from backend.permissions.resolver import Capability
from backend.report_exports import spreadsheet_cell
from backend.shared.config import get_settings
from backend.shared.db import metadata_session
from backend.storage import audit_log
from backend.storage.invitations import (
    InvitationDraft,
    list_pending_for_workspace,
    revoke_pending,
)
from backend.storage.invitations import (
    create as create_invitation,
)
from backend.storage.workspaces import change_membership, set_tagging

router = APIRouter(prefix="/api/workspaces/{workspace_id}")


class WorkspaceIdentityResponse(BaseModel):
    workspace_name: str
    user_email: str


class WorkspaceSettingsWorkspaceResponse(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    tagging: str
    created_at: datetime


class WorkspaceSettingsMemberResponse(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str
    role: str
    joined_at: datetime


class WorkspaceSettingsResponse(BaseModel):
    workspace: WorkspaceSettingsWorkspaceResponse
    members: list[WorkspaceSettingsMemberResponse]


class AuditLogEntryResponse(BaseModel):
    id: uuid.UUID
    actor_user_id: uuid.UUID | None
    actor_email: str | None
    actor_display_name: str | None
    event_type: str
    target_type: str
    target_id: str
    payload: dict[str, object]
    created_at: datetime


class AuditLogListResponse(BaseModel):
    items: list[AuditLogEntryResponse]
    next_before_id: uuid.UUID | None


class CreateInvitationRequest(BaseModel):
    email: str
    role: WorkspaceRole
    expires_in_days: Literal[7, 14, 30]


class CreateInvitationResponse(BaseModel):
    id: uuid.UUID
    email: str
    role: WorkspaceRole
    created_at: datetime
    expires_at: datetime
    invite_url: str


class PendingInvitationResponse(BaseModel):
    id: uuid.UUID
    email: str
    role: WorkspaceRole
    created_at: datetime
    expires_at: datetime


class PatchWorkspaceRequest(BaseModel):
    tagging: WorkspaceTagging


class UpdateWorkspaceMemberRoleRequest(BaseModel):
    role: WorkspaceRole


async def _audit_log_actor_map(
    actor_ids: set[uuid.UUID],
) -> dict[uuid.UUID, sa.engine.row.RowMapping]:
    if not actor_ids:
        return {}

    async with metadata_session() as session:
        actor_rows = await session.execute(
            sa.select(
                users_table.c.id,
                users_table.c.email,
                users_table.c.display_name,
            ).where(users_table.c.id.in_(actor_ids))
        )
        return {row["id"]: row for row in actor_rows.mappings().all()}


def _audit_log_actor_field(
    actor_map: dict[uuid.UUID, sa.engine.row.RowMapping],
    actor_user_id: uuid.UUID | None,
    field: str,
) -> str | None:
    if actor_user_id is None:
        return None
    actor = actor_map.get(actor_user_id)
    if actor is None:
        return None
    return cast(str | None, actor[field])


def _serialize_audit_log_entry(
    entry: AuditLogEntry,
    actor_map: dict[uuid.UUID, sa.engine.row.RowMapping],
) -> AuditLogEntryResponse:
    return AuditLogEntryResponse(
        id=entry.id,
        actor_user_id=entry.actor_user_id,
        actor_email=_audit_log_actor_field(actor_map, entry.actor_user_id, "email"),
        actor_display_name=_audit_log_actor_field(
            actor_map,
            entry.actor_user_id,
            "display_name",
        ),
        event_type=entry.event_type,
        target_type=entry.target_type,
        target_id=entry.target_id,
        payload=entry.payload,
        created_at=entry.created_at,
    )


@router.get(
    "/me",
    response_model=WorkspaceIdentityResponse,
    dependencies=[require_workspace_scope(), require_active_session()],
)
async def get_workspace_identity(
    workspace_id: uuid.UUID,
    request: Request,
) -> WorkspaceIdentityResponse:
    user_id: uuid.UUID = request.state.user_id

    async with metadata_session() as session:
        workspace_row = await session.execute(
            sa.select(workspaces_table.c.name).where(
                workspaces_table.c.id == workspace_id
            )
        )
        workspace = workspace_row.mappings().one_or_none()
        if workspace is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Workspace not found",
            )

        user_row = await session.execute(
            sa.select(users_table.c.email).where(
                users_table.c.id == user_id
            )
        )
        user = user_row.mappings().one_or_none()
        if user is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found",
            )

    return WorkspaceIdentityResponse(
        workspace_name=workspace["name"],
        user_email=user["email"],
    )


@router.patch(
    "",
    response_model=WorkspaceSettingsWorkspaceResponse,
    dependencies=[
        require_workspace_scope(),
        require_active_session(),
        require_capability(Capability.MANAGE_WORKSPACE),
    ],
)
async def patch_workspace(
    workspace_id: uuid.UUID,
    payload: PatchWorkspaceRequest,
    request: Request,
) -> WorkspaceSettingsWorkspaceResponse:
    async with metadata_session() as session:
        row = await session.execute(
            sa.select(
                workspaces_table.c.id,
                workspaces_table.c.name,
                workspaces_table.c.slug,
                workspaces_table.c.tagging,
                workspaces_table.c.created_at,
            ).where(workspaces_table.c.id == workspace_id)
        )
        workspace = row.mappings().one_or_none()
    if workspace is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found",
        )

    previous_tagging = workspace["tagging"]
    await set_tagging(workspace_id, payload.tagging.value)

    await audit_log.record(
        workspace_id,
        request.state.user_id,
        "workspace.tagging_changed",
        "workspace",
        str(workspace_id),
        {
            "previous_tagging": previous_tagging,
            "new_tagging": payload.tagging.value,
        },
    )

    return WorkspaceSettingsWorkspaceResponse(
        id=workspace["id"],
        name=workspace["name"],
        slug=workspace["slug"],
        tagging=payload.tagging.value,
        created_at=workspace["created_at"],
    )


@router.get(
    "/settings",
    response_model=WorkspaceSettingsResponse,
    dependencies=[
        require_workspace_scope(),
        require_active_session(),
        require_capability(Capability.MANAGE_WORKSPACE),
    ],
)
async def get_workspace_settings(workspace_id: uuid.UUID) -> WorkspaceSettingsResponse:
    async with metadata_session() as session:
        workspace_row = await session.execute(
            sa.select(
                workspaces_table.c.id,
                workspaces_table.c.name,
                workspaces_table.c.slug,
                workspaces_table.c.tagging,
                workspaces_table.c.created_at,
            ).where(workspaces_table.c.id == workspace_id)
        )
        workspace = workspace_row.mappings().one_or_none()
        if workspace is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Workspace not found",
            )

        members_row = await session.execute(
            sa.select(
                users_table.c.id,
                users_table.c.email,
                users_table.c.display_name,
                workspace_members_table.c.role,
                workspace_members_table.c.created_at.label("joined_at"),
            )
            .select_from(
                workspace_members_table.join(
                    users_table,
                    users_table.c.id == workspace_members_table.c.user_id,
                )
            )
            .where(workspace_members_table.c.workspace_id == workspace_id)
            .order_by(users_table.c.email.asc())
        )
        members = members_row.mappings().all()

    return WorkspaceSettingsResponse(
        workspace=WorkspaceSettingsWorkspaceResponse.model_validate(workspace),
        members=[
            WorkspaceSettingsMemberResponse.model_validate(member)
            for member in members
        ],
    )


@router.get(
    "/audit-log",
    response_model=AuditLogListResponse,
    dependencies=[
        require_workspace_scope(),
        require_active_session(),
        require_capability(Capability.VIEW_AUDIT_LOG),
    ],
)
async def get_workspace_audit_log(
    workspace_id: uuid.UUID,
    before_id: uuid.UUID | None = None,
    limit: int = Query(default=50, ge=1, le=100),
) -> AuditLogListResponse:
    entries = await audit_log.list_for_workspace(
        workspace_id,
        before_id=before_id,
        limit=limit + 1,
    )
    has_more = len(entries) > limit
    page_entries = entries[:limit]

    actor_ids = {
        entry.actor_user_id
        for entry in page_entries
        if entry.actor_user_id is not None
    }
    actor_map = await _audit_log_actor_map(actor_ids)

    return AuditLogListResponse(
        items=[_serialize_audit_log_entry(entry, actor_map) for entry in page_entries],
        next_before_id=page_entries[-1].id if has_more and page_entries else None,
    )


@router.get(
    "/audit-log/export",
    dependencies=[
        require_workspace_scope(),
        require_active_session(),
        require_capability(Capability.VIEW_AUDIT_LOG),
    ],
)
async def export_workspace_audit_log_csv(workspace_id: uuid.UUID) -> Response:
    entries = await audit_log.list_for_workspace(workspace_id, limit=None)
    actor_ids = {
        entry.actor_user_id
        for entry in entries
        if entry.actor_user_id is not None
    }
    actor_map = await _audit_log_actor_map(actor_ids)

    buffer = io.StringIO()
    writer = csv.DictWriter(
        buffer,
        fieldnames=[
            "id",
            "created_at",
            "actor_user_id",
            "actor_email",
            "actor_display_name",
            "event_type",
            "target_type",
            "target_id",
            "payload",
        ],
    )
    writer.writeheader()

    for entry in entries:
        serialized = _serialize_audit_log_entry(entry, actor_map)
        writer.writerow(
            {
                "id": str(serialized.id),
                "created_at": serialized.created_at.isoformat(),
                "actor_user_id": (
                    str(serialized.actor_user_id)
                    if serialized.actor_user_id is not None
                    else ""
                ),
                "actor_email": spreadsheet_cell(serialized.actor_email or ""),
                "actor_display_name": spreadsheet_cell(
                    serialized.actor_display_name or ""
                ),
                "event_type": spreadsheet_cell(serialized.event_type),
                "target_type": spreadsheet_cell(serialized.target_type),
                "target_id": spreadsheet_cell(serialized.target_id),
                "payload": json.dumps(
                    serialized.payload,
                    separators=(",", ":"),
                    sort_keys=True,
                ),
            }
        )

    return Response(
        content=buffer.getvalue(),
        media_type="text/csv",
        headers={
            "Content-Disposition": (
                f'attachment; filename="workspace-audit-log-{workspace_id}.csv"'
            )
        },
    )


@router.post(
    "/invitations",
    response_model=CreateInvitationResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[
        require_workspace_scope(),
        require_active_session(),
        require_capability(Capability.MANAGE_WORKSPACE),
    ],
)
async def post_workspace_invitation(
    workspace_id: uuid.UUID,
    payload: CreateInvitationRequest,
    request: Request,
) -> CreateInvitationResponse:
    created = await create_invitation(
        workspace_id,
        InvitationDraft(
            email=payload.email,
            role=payload.role.value,
            expires_in_days=payload.expires_in_days,
            invited_by=request.state.user_id,
        ),
    )
    await audit_log.record(
        workspace_id,
        request.state.user_id,
        "workspace.invitation_created",
        "invitation",
        str(created.id),
        {
            "email": created.email,
            "role": created.role,
            "expires_at": created.expires_at.isoformat(),
        },
    )

    base_url = get_settings().etchbi_public_app_url
    return CreateInvitationResponse(
        id=created.id,
        email=created.email,
        role=WorkspaceRole(created.role),
        created_at=created.created_at,
        expires_at=created.expires_at,
        invite_url=f"{base_url}/accept-invite?token={created.invite_token}",
    )


@router.get(
    "/invitations",
    response_model=list[PendingInvitationResponse],
    dependencies=[
        require_workspace_scope(),
        require_active_session(),
        require_capability(Capability.MANAGE_WORKSPACE),
    ],
)
async def get_workspace_invitations(
    workspace_id: uuid.UUID,
) -> list[PendingInvitationResponse]:
    invitations = await list_pending_for_workspace(workspace_id)
    return [
        PendingInvitationResponse(
            id=invitation.id,
            email=invitation.email,
            role=WorkspaceRole(invitation.role),
            created_at=invitation.created_at,
            expires_at=invitation.expires_at,
        )
        for invitation in invitations
    ]


@router.delete(
    "/invitations/{invitation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[
        require_workspace_scope(),
        require_active_session(),
        require_capability(Capability.MANAGE_WORKSPACE),
    ],
)
async def delete_workspace_invitation(
    workspace_id: uuid.UUID,
    invitation_id: uuid.UUID,
    request: Request,
) -> None:
    revoked = await revoke_pending(workspace_id, invitation_id)
    if revoked is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invitation not found",
        )

    await audit_log.record(
        workspace_id,
        request.state.user_id,
        "workspace.invitation_revoked",
        "invitation",
        str(revoked.id),
        {
            "email": revoked.email,
            "role": revoked.role,
            "revoked_at": revoked.revoked_at.isoformat(),
        },
    )


@router.patch(
    "/members/{member_id}",
    response_model=WorkspaceSettingsMemberResponse,
    dependencies=[
        require_workspace_scope(),
        require_active_session(),
        require_capability(Capability.MANAGE_WORKSPACE),
    ],
)
async def patch_workspace_member_role(
    workspace_id: uuid.UUID,
    member_id: uuid.UUID,
    payload: UpdateWorkspaceMemberRoleRequest,
    request: Request,
) -> WorkspaceSettingsMemberResponse:
    if request.state.user_id == member_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Admins cannot change their own workspace role.",
        )

    member = await change_membership(
        workspace_id, request.state.user_id, member_id, new_role=payload.role
    )
    if member is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Member not found"
        )

    return WorkspaceSettingsMemberResponse(
        id=member["id"],
        email=member["email"],
        display_name=member["display_name"],
        role=payload.role.value,
        joined_at=member["joined_at"],
    )


@router.delete(
    "/members/{member_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[
        require_workspace_scope(),
        require_active_session(),
        require_capability(Capability.MANAGE_WORKSPACE),
    ],
)
async def delete_workspace_member(
    workspace_id: uuid.UUID,
    member_id: uuid.UUID,
    request: Request,
) -> None:
    if request.state.user_id == member_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Admins cannot revoke their own workspace access.",
        )

    member = await change_membership(
        workspace_id, request.state.user_id, member_id, new_role=None
    )
    if member is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Member not found"
        )
