from __future__ import annotations

import uuid

import sqlalchemy as sa

from backend.models.schema import DashboardAuditRecord, dashboard_audit_table
from backend.shared.db import metadata_session


async def record_event(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    event: str,
    *,
    pin_id: uuid.UUID | None = None,
    conversation_id: uuid.UUID | None = None,
    turn_id: uuid.UUID | None = None,
    payload: dict[str, object] | None = None,
    created_by: uuid.UUID | None = None,
) -> None:
    """Append an event row to the dashboard_audit table.

    The table is append-only and workspace-scoped.  All keyword
    arguments beyond ``event`` are optional metadata that callers
    may include for audit traceability.
    """
    effective_payload: dict[str, object] = {}
    if pin_id is not None:
        effective_payload["pin_id"] = str(pin_id)
    if conversation_id is not None:
        effective_payload["conversation_id"] = str(conversation_id)
    if turn_id is not None:
        effective_payload["turn_id"] = str(turn_id)
    if payload is not None:
        effective_payload.update(payload)

    async with metadata_session() as session:
        model = DashboardAuditRecord(
            workspace_id=workspace_id,
            dashboard_id=dashboard_id,
            event=event,
            payload=effective_payload,
            created_by=created_by,
        )
        session.add(model)
        await session.commit()


async def latest_event_payload(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    event: str,
) -> dict[str, object] | None:
    """Payload of the most recent matching event, or None.

    Lets a short-lived hand-off — "which replacement did the preview build?" —
    reuse the append-only log instead of adding a table for state that lives for
    one exchange and is already durable as an unplaced pin.
    """
    async with metadata_session() as session:
        row = await session.execute(
            sa.select(dashboard_audit_table.c.payload)
            .where(
                dashboard_audit_table.c.workspace_id == workspace_id,
                dashboard_audit_table.c.dashboard_id == dashboard_id,
                dashboard_audit_table.c.event == event,
            )
            .order_by(dashboard_audit_table.c.created_at.desc())
            .limit(1)
        )
        payload = row.scalar_one_or_none()
    return dict(payload) if isinstance(payload, dict) else None
