"""Probe history storage — append-only, bounded to a 7-day retention window.

Public interface:
  record(workspace_id, connection_id, verdict) -> None
  recent(connection_id, since=...) -> list[ProbeSample]

Written in the same transaction as cached health so every probe — from
``POST /{id}/test`` or the re-probe inside a credential PATCH — is appended
here without any call site having to remember to do it separately.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.schema import connection_probes_table
from backend.query.connection_health import HealthVerdict
from backend.query.probe_history import ProbeSample
from backend.shared.db import metadata_session

RETENTION_WINDOW = timedelta(days=7)


async def record(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    verdict: HealthVerdict,
    *,
    now: datetime | None = None,
) -> None:
    async with metadata_session() as session:
        await record_in(session, workspace_id, connection_id, verdict, now=now)
        await session.commit()


async def record_in(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    verdict: HealthVerdict,
    *,
    now: datetime | None = None,
) -> None:
    """Append one probe row, then prune this connection's rows past retention.

    The prune is a single bounded ``DELETE ... WHERE probed_at < cutoff`` —
    not a loop, not a row-count check — so growth stays cheap regardless of
    probe frequency.
    """
    probed_at = now or datetime.now(UTC)
    cutoff = probed_at - RETENTION_WINDOW

    await session.execute(
        sa.insert(connection_probes_table).values(
            id=uuid.uuid4(),
            workspace_id=workspace_id,
            connection_id=connection_id,
            probed_at=probed_at,
            ok=verdict.ok,
            latency_ms=verdict.latency_ms,
            health_status=verdict.health.value,
            error_code=verdict.error_code,
        )
    )
    await session.execute(
        sa.delete(connection_probes_table).where(
            connection_probes_table.c.connection_id == connection_id,
            connection_probes_table.c.workspace_id == workspace_id,
            connection_probes_table.c.probed_at < cutoff,
        )
    )


async def recent(
    connection_id: uuid.UUID,
    *,
    since: datetime,
) -> list[ProbeSample]:
    async with metadata_session() as session:
        rows = await session.execute(
            sa.select(
                connection_probes_table.c.probed_at,
                connection_probes_table.c.ok,
                connection_probes_table.c.latency_ms,
                connection_probes_table.c.health_status,
                connection_probes_table.c.error_code,
            )
            .where(
                connection_probes_table.c.connection_id == connection_id,
                connection_probes_table.c.probed_at >= since,
            )
            .order_by(connection_probes_table.c.probed_at.asc())
        )
        return [
            ProbeSample(
                probed_at=row.probed_at,
                ok=row.ok,
                latency_ms=row.latency_ms,
                health_status=row.health_status,
                error_code=row.error_code,
            )
            for row in rows
        ]
