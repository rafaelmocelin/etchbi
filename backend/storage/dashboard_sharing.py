from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert

from backend.models.schema import (
    WorkspaceRole,
    dashboard_members_table,
    dashboard_share_links_table,
    dashboards_table,
    dataset_members_table,
    datasets_table,
    users_table,
    workspace_members_table,
    workspaces_table,
)
from backend.shared.db import metadata_session

# The fixed set of read-only actions an anonymous public-share visitor may
# perform. There is no per-link capability grant in v1 (see ux-003 non-goals:
# no editing from a public link) — every live share link grants exactly this
# scope, so it is a module constant rather than a stored/derived value.
PUBLIC_SHARE_READ_CAPABILITIES: frozenset[str] = frozenset(
    {"dashboard.view", "tile_data.view", "filter_values.view"}
)


@dataclass(frozen=True, slots=True)
class StoredDashboardViewerGrant:
    dashboard_id: uuid.UUID
    user_id: uuid.UUID
    workspace_id: uuid.UUID
    granted_by: uuid.UUID | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class StoredDashboardViewerAccess:
    user_id: uuid.UUID
    email: str
    display_name: str
    role: WorkspaceRole
    has_viewer_grant: bool
    dataset_admin_only: bool
    dataset_can_view: bool | None
    dataset_can_chat: bool | None
    granted_by: uuid.UUID | None
    granted_at: datetime | None


@dataclass(frozen=True, slots=True)
class CreatedDashboardShareLink:
    id: uuid.UUID
    dashboard_id: uuid.UUID
    workspace_id: uuid.UUID
    share_token: str
    saved_view: dict[str, object] | None
    created_by: uuid.UUID | None
    created_at: datetime
    expires_at: datetime | None


@dataclass(frozen=True, slots=True)
class StoredDashboardShareLink:
    id: uuid.UUID
    dashboard_id: uuid.UUID
    workspace_id: uuid.UUID
    saved_view: dict[str, object] | None
    created_by: uuid.UUID | None
    created_at: datetime
    expires_at: datetime | None
    revoked_at: datetime | None


@dataclass(frozen=True, slots=True)
class PublicDashboardContext:
    """Everything a public share link may disclose to an anonymous caller.

    Resolved by hashed token ALONE (see ``resolve_share_token_globally``) —
    never by a caller-supplied ``workspace_id``/``dashboard_id`` — so a
    recipient's ambient/default Workspace can never substitute for the
    Workspace the link actually belongs to.

    Deliberately excludes: workspace membership, credentials, raw Dataset
    schema beyond what the dashboard's own widgets already expose, and the
    token/token hash itself. ``workspace_name`` is the one piece of Workspace
    identity surfaced — enough to show provenance ("Shared from Acme Corp")
    on a public page — because a name alone identifies no member and grants
    no access; anything that could identify *who* is in the Workspace is not
    part of this contract.
    """

    workspace_id: uuid.UUID
    workspace_name: str
    dashboard_id: uuid.UUID
    dataset_id: uuid.UUID
    saved_view: dict[str, object] | None
    created_at: datetime
    expires_at: datetime | None
    capabilities: frozenset[str] = PUBLIC_SHARE_READ_CAPABILITIES


async def get_viewer_grant(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    user_id: uuid.UUID,
) -> StoredDashboardViewerGrant | None:
    async with metadata_session() as session:
        row = await session.execute(
            sa.select(dashboard_members_table).where(
                dashboard_members_table.c.workspace_id == workspace_id,
                dashboard_members_table.c.dashboard_id == dashboard_id,
                dashboard_members_table.c.user_id == user_id,
            )
        )
        record = row.mappings().one_or_none()

    if record is None:
        return None

    return _to_stored_viewer_grant(record)


async def set_viewer_grant(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    granted_by: uuid.UUID | None,
) -> StoredDashboardViewerGrant:
    async with metadata_session() as session:
        statement = pg_insert(dashboard_members_table).values(
            dashboard_id=dashboard_id,
            user_id=user_id,
            workspace_id=workspace_id,
            granted_by=granted_by,
        )
        await session.execute(
            statement.on_conflict_do_update(
                index_elements=[
                    dashboard_members_table.c.dashboard_id,
                    dashboard_members_table.c.user_id,
                ],
                set_={
                    "workspace_id": workspace_id,
                    "granted_by": granted_by,
                },
            )
        )
        await session.commit()

    grant = await get_viewer_grant(workspace_id, dashboard_id, user_id)
    if grant is None:
        raise RuntimeError("Viewer-grant upsert completed without a persisted row.")
    return grant


async def revoke_viewer_grant(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    user_id: uuid.UUID,
) -> bool:
    async with metadata_session() as session:
        result = await session.execute(
            sa.delete(dashboard_members_table)
            .where(
                dashboard_members_table.c.workspace_id == workspace_id,
                dashboard_members_table.c.dashboard_id == dashboard_id,
                dashboard_members_table.c.user_id == user_id,
            )
            .returning(dashboard_members_table.c.dashboard_id)
        )
        await session.commit()

    return result.scalar_one_or_none() is not None


async def list_viewer_grants(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
) -> list[StoredDashboardViewerAccess]:
    """Read named grants and their Dataset permissions in the same snapshot."""
    w = workspace_members_table.c
    r = dashboards_table.c
    g = dashboard_members_table.c
    d = datasets_table.c
    m = dataset_members_table.c
    people = (
        workspace_members_table.join(users_table, users_table.c.id == w.user_id)
        .join(
            dashboards_table,
            sa.and_(r.workspace_id == w.workspace_id, r.id == dashboard_id),
        )
        .join(
            datasets_table,
            sa.and_(d.workspace_id == w.workspace_id, d.id == r.dataset_id),
        )
        .outerjoin(
            dashboard_members_table,
            sa.and_(
                g.workspace_id == w.workspace_id,
                g.dashboard_id == r.id,
                g.user_id == w.user_id,
            ),
        )
        .outerjoin(
            dataset_members_table,
            sa.and_(
                m.workspace_id == w.workspace_id,
                m.dataset_id == d.id,
                m.user_id == w.user_id,
            ),
        )
    )
    async with metadata_session() as session:
        rows = await session.execute(
            sa.select(
                users_table.c.id.label("user_id"),
                users_table.c.email,
                users_table.c.display_name,
                w.role,
                g.granted_by,
                g.created_at.label("granted_at"),
                d.admin_only,
                m.can_view,
                m.can_chat,
            )
            .select_from(people)
            .where(
                w.workspace_id == workspace_id,
                w.role != WorkspaceRole.ADMIN.value,
                r.soft_deleted_at.is_(None),
            )
            .order_by(users_table.c.display_name.asc(), users_table.c.email.asc())
        )
        return [_to_viewer_access(record) for record in rows.mappings().all()]


async def create_share_link(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    *,
    created_by: uuid.UUID | None,
    expires_at: datetime | None = None,
    saved_view: dict[str, object] | None = None,
) -> CreatedDashboardShareLink:
    share_token = secrets.token_urlsafe(32)
    async with metadata_session() as session:
        result = await session.execute(
            sa.insert(dashboard_share_links_table)
            .values(
                dashboard_id=dashboard_id,
                workspace_id=workspace_id,
                token_hash=_hash_token(share_token),
                saved_view=saved_view,
                created_by=created_by,
                expires_at=expires_at,
            )
            .returning(
                dashboard_share_links_table.c.id,
                dashboard_share_links_table.c.dashboard_id,
                dashboard_share_links_table.c.workspace_id,
                dashboard_share_links_table.c.saved_view,
                dashboard_share_links_table.c.created_by,
                dashboard_share_links_table.c.created_at,
                dashboard_share_links_table.c.expires_at,
            )
        )
        await session.commit()

    row = result.mappings().one()
    return CreatedDashboardShareLink(
        id=row["id"],
        dashboard_id=row["dashboard_id"],
        workspace_id=row["workspace_id"],
        share_token=share_token,
        saved_view=dict(row["saved_view"]) if row["saved_view"] is not None else None,
        created_by=row["created_by"],
        created_at=row["created_at"],
        expires_at=row["expires_at"],
    )


async def revoke_share_link(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    link_id: uuid.UUID,
) -> StoredDashboardShareLink | None:
    now = datetime.now(UTC)
    async with metadata_session() as session:
        result = await session.execute(
            sa.update(dashboard_share_links_table)
            .where(
                dashboard_share_links_table.c.workspace_id == workspace_id,
                dashboard_share_links_table.c.dashboard_id == dashboard_id,
                dashboard_share_links_table.c.id == link_id,
                dashboard_share_links_table.c.revoked_at.is_(None),
            )
            .values(revoked_at=now)
            .returning(dashboard_share_links_table)
        )
        await session.commit()

    row = result.mappings().one_or_none()
    if row is None:
        return None
    return _to_stored_share_link(row)


async def list_share_links(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
) -> list[StoredDashboardShareLink]:
    now = datetime.now(UTC)
    async with metadata_session() as session:
        rows = await session.execute(
            sa.select(dashboard_share_links_table)
            .where(
                dashboard_share_links_table.c.workspace_id == workspace_id,
                dashboard_share_links_table.c.dashboard_id == dashboard_id,
                dashboard_share_links_table.c.revoked_at.is_(None),
                sa.or_(
                    dashboard_share_links_table.c.expires_at.is_(None),
                    dashboard_share_links_table.c.expires_at > now,
                ),
            )
            .order_by(
                dashboard_share_links_table.c.created_at.desc(),
                dashboard_share_links_table.c.id.desc(),
            )
        )
        return [_to_stored_share_link(row) for row in rows.mappings().all()]


async def resolve_share_token(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    share_token: str,
) -> StoredDashboardShareLink | None:
    now = datetime.now(UTC)
    async with metadata_session() as session:
        row = await session.execute(
            sa.select(dashboard_share_links_table).where(
                dashboard_share_links_table.c.workspace_id == workspace_id,
                dashboard_share_links_table.c.dashboard_id == dashboard_id,
                dashboard_share_links_table.c.token_hash == _hash_token(share_token),
                dashboard_share_links_table.c.revoked_at.is_(None),
                sa.or_(
                    dashboard_share_links_table.c.expires_at.is_(None),
                    dashboard_share_links_table.c.expires_at > now,
                ),
            )
        )
        record = row.mappings().one_or_none()

    if record is None:
        return None
    return _to_stored_share_link(record)


async def resolve_share_token_globally(
    share_token: str,
) -> PublicDashboardContext | None:
    """Resolve a share token to its owning context, across every Workspace.

    Takes NO workspace_id or dashboard_id — the hashed token is the only
    lookup key, backed by the unique index on ``token_hash``
    (``uq_dashboard_share_links_token_hash``). This is what lets a public
    link resolve correctly regardless of which Workspace a browser happens to
    have ambient (an anonymous visitor's default Workspace, or a signed-in
    user's currently-active one) — see ADR 0011's public-share-identity
    contract and ux-003.

    Returns ``None`` — the single, non-enumerating "not available" outcome —
    for an unknown token, a revoked link, an expired link, and a link whose
    Dashboard has been soft-deleted. Callers must not translate this into
    different responses per reason; doing so would let a caller distinguish
    "never existed" from "was revoked" from "Dashboard was deleted", each of
    which discloses something about a Workspace the caller has no access to.
    """
    now = datetime.now(UTC)
    async with metadata_session() as session:
        row = await session.execute(
            sa.select(
                dashboard_share_links_table.c.dashboard_id,
                dashboard_share_links_table.c.workspace_id,
                dashboard_share_links_table.c.saved_view,
                dashboard_share_links_table.c.created_at,
                dashboard_share_links_table.c.expires_at,
                dashboards_table.c.dataset_id,
                workspaces_table.c.name.label("workspace_name"),
            )
            .select_from(
                dashboard_share_links_table.join(
                    dashboards_table,
                    dashboards_table.c.id == dashboard_share_links_table.c.dashboard_id,
                ).join(
                    workspaces_table,
                    workspaces_table.c.id == dashboard_share_links_table.c.workspace_id,
                )
            )
            .where(
                dashboard_share_links_table.c.token_hash == _hash_token(share_token),
                dashboard_share_links_table.c.revoked_at.is_(None),
                sa.or_(
                    dashboard_share_links_table.c.expires_at.is_(None),
                    dashboard_share_links_table.c.expires_at > now,
                ),
                dashboards_table.c.soft_deleted_at.is_(None),
            )
        )
        record = row.mappings().one_or_none()

    if record is None:
        return None

    return PublicDashboardContext(
        workspace_id=record["workspace_id"],
        workspace_name=record["workspace_name"],
        dashboard_id=record["dashboard_id"],
        dataset_id=record["dataset_id"],
        saved_view=(
            dict(record["saved_view"]) if record["saved_view"] is not None else None
        ),
        created_at=record["created_at"],
        expires_at=record["expires_at"],
    )


def _to_stored_viewer_grant(record: sa.RowMapping) -> StoredDashboardViewerGrant:
    return StoredDashboardViewerGrant(
        dashboard_id=record["dashboard_id"],
        user_id=record["user_id"],
        workspace_id=record["workspace_id"],
        granted_by=record["granted_by"],
        created_at=record["created_at"],
    )


def _to_viewer_access(record: sa.RowMapping) -> StoredDashboardViewerAccess:
    return StoredDashboardViewerAccess(
        user_id=record["user_id"],
        email=record["email"],
        display_name=record["display_name"],
        role=WorkspaceRole(record["role"]),
        has_viewer_grant=record["granted_at"] is not None,
        dataset_admin_only=record["admin_only"],
        dataset_can_view=record["can_view"],
        dataset_can_chat=record["can_chat"],
        granted_by=record["granted_by"],
        granted_at=record["granted_at"],
    )


def _to_stored_share_link(record: sa.RowMapping) -> StoredDashboardShareLink:
    return StoredDashboardShareLink(
        id=record["id"],
        dashboard_id=record["dashboard_id"],
        workspace_id=record["workspace_id"],
        saved_view=(
            dict(record["saved_view"]) if record["saved_view"] is not None else None
        ),
        created_by=record["created_by"],
        created_at=record["created_at"],
        expires_at=record["expires_at"],
        revoked_at=record["revoked_at"],
    )


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
