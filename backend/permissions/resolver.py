from __future__ import annotations

import uuid
from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType

import sqlalchemy as sa

from backend.models.schema import WorkspaceRole, workspace_members_table
from backend.shared.db import metadata_session

__all__ = ["Capability", "Role", "has_capability", "resolve", "resolve_role"]

# Re-export the canonical role enum under the permissions-namespace alias.
# This avoids a parallel definition that could drift from models/schema.py.
Role = WorkspaceRole


class Capability(StrEnum):
    MANAGE_WORKSPACE = "manage_workspace"
    MANAGE_CONNECTIONS = "manage_connections"
    VIEW_CONNECTIONS = "view_connections"
    MANAGE_DATASETS = "manage_datasets"
    VIEW_DATASET = "view_dataset"
    EDIT_SEMANTIC_LAYER = "edit_semantic_layer"
    VIEW_TRACE = "view_trace"
    CHAT_DATASET = "chat_dataset"
    PIN_CREATE = "pin_create"
    DASHBOARD_EDIT = "dashboard_edit"
    DASHBOARD_VIEW = "dashboard_view"
    VIEW_AUDIT_LOG = "view_audit_log"
    VIEW_OPERATIONS = "view_operations"
    RUN_CONFIGURATOR = "run_configurator"


# Role × Capability matrix — every role's allowed capabilities are explicit.
# Admin has all capabilities; Member can view connections and use datasets/dashboards;
# Viewer is strictly read-only. VIEW_CONNECTIONS lets non-admins see (but not modify)
# connection metadata so they can reference connections in datasets.
# MappingProxyType + frozenset keeps the table frozen.
_MATRIX: Mapping[Role, frozenset[Capability]] = MappingProxyType({
    Role.ADMIN: frozenset({
        Capability.MANAGE_WORKSPACE,
        Capability.MANAGE_CONNECTIONS,
        Capability.VIEW_CONNECTIONS,
        Capability.MANAGE_DATASETS,
        Capability.VIEW_DATASET,
        Capability.EDIT_SEMANTIC_LAYER,
        Capability.VIEW_TRACE,
        Capability.CHAT_DATASET,
        Capability.PIN_CREATE,
        Capability.DASHBOARD_EDIT,
        Capability.DASHBOARD_VIEW,
        Capability.VIEW_AUDIT_LOG,
        Capability.VIEW_OPERATIONS,
        Capability.RUN_CONFIGURATOR,
    }),
    Role.MEMBER: frozenset({
        Capability.VIEW_CONNECTIONS,
        Capability.VIEW_DATASET,
        Capability.CHAT_DATASET,
        Capability.PIN_CREATE,
        Capability.DASHBOARD_EDIT,
        Capability.DASHBOARD_VIEW,
    }),
    Role.VIEWER: frozenset({
        Capability.VIEW_CONNECTIONS,
        Capability.VIEW_DATASET,
        Capability.DASHBOARD_VIEW,
    }),
})


def has_capability(role: Role, capability: Capability) -> bool:
    return capability in _MATRIX[role]


async def resolve_role(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
) -> Role | None:
    """The caller's role for this Workspace, or `None` with no active
    `workspace_members` row for the pair.

    This is the single query behind `resolve()` below. It is exposed
    separately — rather than changing `resolve()`'s return type — because
    some callers need to distinguish two genuinely different denials that a
    bare bool collapses:

    - no active membership at all (UX-016: the session itself is dead, not
      an ordinary capability denial — see `SessionInvalidError`);
    - an active member whose role simply lacks the capability (an ordinary,
      legitimate 403).

    `resolve()` has many callers — inside `require_capability`, but also
    directly from several route handlers for ad-hoc feature-flag checks —
    that only ever wanted the collapsed bool and must keep getting exactly
    that, so its signature and behavior are unchanged; it now just delegates
    to this function instead of re-running its own copy of the query.
    """
    async with metadata_session() as session:
        row = await session.execute(
            sa.select(workspace_members_table.c.role).where(
                workspace_members_table.c.workspace_id == workspace_id,
                workspace_members_table.c.user_id == user_id,
            )
        )
        role_value = row.scalar_one_or_none()

    if role_value is None:
        return None

    return Role(role_value)


async def resolve(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    capability: Capability,
) -> bool:
    role = await resolve_role(workspace_id, user_id)
    if role is None:
        return False

    return has_capability(role, capability)
