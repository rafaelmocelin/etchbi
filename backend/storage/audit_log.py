from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa

from backend.models.schema import (
    AuditLogEntry,
    audit_log_entries_table,
    dashboard_audit_table,
)
from backend.shared.db import metadata_session

DEFAULT_RETENTION_WINDOW_DAYS = 365


async def record(
    workspace_id: uuid.UUID,
    actor_user_id: uuid.UUID | None,
    event_type: str,
    target_type: str,
    target_id: str,
    payload: dict[str, object],
) -> AuditLogEntry:
    entry = AuditLogEntry(
        workspace_id=workspace_id,
        actor_user_id=actor_user_id,
        event_type=event_type,
        target_type=target_type,
        target_id=target_id,
        payload=payload,
    )

    async with metadata_session() as session:
        session.add(entry)
        await session.commit()

    return entry


# Report history contains controls, explanations and error details. Only
# these governance events and fields belong in the workspace audit feed.
_REPORT_FIELDS = {
    "dashboard.visibility_changed": ("from_visibility", "to_visibility"),
    "dashboard.viewer_granted": ("user_id",),
    "dashboard.viewer_revoked": ("user_id",),
    "dashboard.share_link_created": ("link_id", "has_saved_view"),
    "dashboard.share_link_revoked": ("link_id",),
    "dashboard.published": ("report_version",),
    "dashboard.version_restored": ("report_version", "new_draft_version"),
    "dashboard.published_refreshed": ("report_version", "status"),
    "dashboard.publication_revoked": (),
    "dashboard.exported": ("format", "source", "report_version"),
}


def _workspace_events(workspace_id: uuid.UUID, cutoff: datetime) -> sa.Subquery:
    w, r = audit_log_entries_table.c, dashboard_audit_table.c
    # Project fields in PostgreSQL so the admin endpoint never loads a
    # Report's raw payload. Link IDs identify grants, not bearer credentials.
    safe_payload = sa.case(
        {
            event: sa.func.jsonb_build_object(
                *(arg for key in keys for arg in (sa.literal(key), r.payload[key]))
            )
            for event, keys in _REPORT_FIELDS.items()
        },
        value=r.event,
    )
    reports = sa.select(
        r.id,
        r.workspace_id,
        r.created_by.label("actor_user_id"),
        r.event.label("event_type"),
        sa.literal("report").label("target_type"),
        sa.cast(r.dashboard_id, sa.String).label("target_id"),
        sa.func.jsonb_strip_nulls(safe_payload).label("payload"),
        r.created_at,
    ).where(
        r.workspace_id == workspace_id,
        r.created_at >= cutoff,
        r.event.in_(_REPORT_FIELDS.keys()),
    )
    workspace = sa.select(
        w.id,
        w.workspace_id,
        w.actor_user_id,
        w.event_type,
        w.target_type,
        w.target_id,
        w.payload,
        w.created_at,
    ).where(w.workspace_id == workspace_id, w.created_at >= cutoff)
    return workspace.union_all(reports).subquery()


async def list_for_workspace(
    workspace_id: uuid.UUID,
    *,
    limit: int | None = 50,
    before_id: uuid.UUID | None = None,
    retention_window_days: int = DEFAULT_RETENTION_WINDOW_DAYS,
    now: datetime | None = None,
) -> list[AuditLogEntry]:
    cutoff = (now or datetime.now(UTC)) - timedelta(days=retention_window_days)
    events = _workspace_events(workspace_id, cutoff)
    statement = sa.select(events).order_by(
        events.c.created_at.desc(), events.c.id.desc()
    )
    if before_id is not None:
        # A missing, expired or foreign anchor yields NULL and an empty page.
        anchor = events.alias()
        timestamp = sa.select(anchor.c.created_at).where(anchor.c.id == before_id)
        statement = statement.where(
            sa.tuple_(events.c.created_at, events.c.id)
            < sa.tuple_(timestamp.scalar_subquery(), sa.literal(before_id))
        )
    if limit is not None:
        statement = statement.limit(limit)
    async with metadata_session() as session:
        rows = await session.execute(statement)
        return [AuditLogEntry(**row) for row in rows.mappings()]
