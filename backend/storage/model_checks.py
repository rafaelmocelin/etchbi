"""Model check rows: one per run of the built-in model check (MP-6a).

Every query filters by ``workspace_id``, so a check is only ever visible to the
workspace that asked for it. ``update_progress`` only writes rows still ``running``,
so a finished row is never rewritten.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.schema import ModelCheck, model_checks_table
from backend.shared.db import metadata_session

TERMINAL_STATES = frozenset({"passed", "failed", "error", "cancelled"})
ALL_STATES = frozenset({"queued", "running"} | TERMINAL_STATES)


@dataclass(frozen=True, slots=True)
class StoredModelCheck:
    id: uuid.UUID
    workspace_id: uuid.UUID
    config_fingerprint: str
    model_id: str
    state: str
    result: dict[str, Any] | None
    total_cost: Decimal | None
    started_at: datetime | None
    finished_at: datetime | None
    created_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


def _to_stored(model: ModelCheck) -> StoredModelCheck:
    return StoredModelCheck(
        id=model.id,
        workspace_id=model.workspace_id,
        config_fingerprint=model.config_fingerprint,
        model_id=model.model_id,
        state=model.state,
        result=model.result,
        total_cost=model.total_cost,
        started_at=model.started_at,
        finished_at=model.finished_at,
        created_by=model.created_by,
        created_at=model.created_at,
        updated_at=model.updated_at,
    )


async def create(
    workspace_id: uuid.UUID,
    *,
    config_fingerprint: str,
    model_id: str,
    created_by: uuid.UUID | None,
    state: str = "running",
) -> StoredModelCheck:
    """Insert a check row. ``started_at`` is set now; the row starts ``running``."""
    if state not in ALL_STATES:
        raise ValueError(f"Unknown model check state {state!r}")
    now = datetime.now(UTC)
    async with metadata_session() as session:
        model = ModelCheck(
            id=uuid.uuid4(),
            workspace_id=workspace_id,
            config_fingerprint=config_fingerprint,
            model_id=model_id,
            state=state,
            result=None,
            total_cost=None,
            started_at=now,
            finished_at=None,
            created_by=created_by,
            created_at=now,
            updated_at=now,
        )
        session.add(model)
        await session.commit()
        await session.refresh(model)
    return _to_stored(model)


async def get(workspace_id: uuid.UUID, check_id: uuid.UUID) -> StoredModelCheck | None:
    async with metadata_session() as session:
        model = (
            await session.execute(
                sa.select(ModelCheck).where(
                    model_checks_table.c.id == check_id,
                    model_checks_table.c.workspace_id == workspace_id,
                )
            )
        ).scalar_one_or_none()
    return None if model is None else _to_stored(model)


async def list_latest(
    workspace_id: uuid.UUID, *, limit: int = 20
) -> list[StoredModelCheck]:
    """The workspace's checks, newest first."""
    async with metadata_session() as session:
        rows = (
            await session.execute(
                sa.select(ModelCheck)
                .where(model_checks_table.c.workspace_id == workspace_id)
                .order_by(model_checks_table.c.created_at.desc())
                .limit(limit)
            )
        ).scalars()
        return [_to_stored(model) for model in rows]


async def update_progress(
    workspace_id: uuid.UUID,
    check_id: uuid.UUID,
    *,
    result: dict[str, Any],
) -> bool:
    """Store the partial result of a running check. False when no running row
    matched."""
    async with metadata_session() as session:
        updated = (
            await session.scalars(
                sa.update(model_checks_table)
                .where(
                    model_checks_table.c.id == check_id,
                    model_checks_table.c.workspace_id == workspace_id,
                    model_checks_table.c.state == "running",
                )
                .values(result=result, updated_at=datetime.now(UTC))
                .returning(model_checks_table.c.id)
            )
        ).all()
        await session.commit()
    return bool(updated)


async def finish(
    workspace_id: uuid.UUID,
    check_id: uuid.UUID,
    *,
    state: str,
    result: dict[str, Any],
    total_cost: Decimal | None,
) -> bool:
    """Set the final state, result and cost of a running check.

    False when no running row matched (already finished, or another workspace's id).
    """
    if state not in TERMINAL_STATES:
        raise ValueError(f"A finished model check cannot be {state!r}")
    now = datetime.now(UTC)
    async with metadata_session() as session:
        updated = (
            await session.scalars(
                sa.update(model_checks_table)
                .where(
                    model_checks_table.c.id == check_id,
                    model_checks_table.c.workspace_id == workspace_id,
                    model_checks_table.c.state == "running",
                )
                .values(
                    state=state,
                    result=result,
                    total_cost=total_cost,
                    finished_at=now,
                    updated_at=now,
                )
                .returning(model_checks_table.c.id)
            )
        ).all()
        await session.commit()
    return bool(updated)


#: A check that has not moved for this long is taken to be abandoned (a worker died
#: mid-run, or its job failed before the handler could record anything). Progress
#: writes touch ``updated_at`` after every case, and a case takes minutes at most, so a
#: check that is still running is never this old.
STALE_AFTER = timedelta(minutes=45)
ACTIVE_STATES = ("queued", "running")
LABEL_STATES = ("passed", "failed", "error")


async def add_queued(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    *,
    config_fingerprint: str,
    model_id: str,
    created_by: uuid.UUID | None,
) -> StoredModelCheck:
    """Add a ``queued`` row to the caller's transaction. The caller commits."""
    now = datetime.now(UTC)
    model = ModelCheck(
        id=uuid.uuid4(),
        workspace_id=workspace_id,
        config_fingerprint=config_fingerprint,
        model_id=model_id,
        state="queued",
        result=None,
        total_cost=None,
        started_at=None,
        finished_at=None,
        created_by=created_by,
        created_at=now,
        updated_at=now,
    )
    session.add(model)
    return _to_stored(model)


async def expire_stale(session: AsyncSession, workspace_id: uuid.UUID) -> int:
    """Mark this workspace's stale queued or running checks as ``error``."""
    now = datetime.now(UTC)
    result = await session.execute(
        sa.update(model_checks_table)
        .where(
            model_checks_table.c.workspace_id == workspace_id,
            model_checks_table.c.state.in_(ACTIVE_STATES),
            model_checks_table.c.updated_at < now - STALE_AFTER,
        )
        .values(state="error", finished_at=now, updated_at=now)
        .returning(model_checks_table.c.id)
    )
    # Counts the ids this UPDATE returned; there is no cheaper count.
    # nosemgrep
    return len(result.scalars().all())


async def has_active(session: AsyncSession, workspace_id: uuid.UUID) -> bool:
    """True when the workspace has a queued or running check."""
    found = (
        await session.execute(
            sa.select(model_checks_table.c.id)
            .where(
                model_checks_table.c.workspace_id == workspace_id,
                model_checks_table.c.state.in_(ACTIVE_STATES),
            )
            .limit(1)
        )
    ).first()
    return found is not None


async def start(workspace_id: uuid.UUID, check_id: uuid.UUID) -> bool:
    """queued -> running. False unless the row was still queued (so a cancel wins)."""
    now = datetime.now(UTC)
    async with metadata_session() as session:
        updated = (
            await session.scalars(
                sa.update(model_checks_table)
                .where(
                    model_checks_table.c.id == check_id,
                    model_checks_table.c.workspace_id == workspace_id,
                    model_checks_table.c.state == "queued",
                )
                .values(state="running", started_at=now, updated_at=now)
                .returning(model_checks_table.c.id)
            )
        ).all()
        await session.commit()
    return bool(updated)


async def cancel(
    workspace_id: uuid.UUID,
    check_id: uuid.UUID,
    *,
    result: dict[str, Any] | None = None,
) -> bool:
    """queued or running -> cancelled. ``result`` replaces the stored result when given;
    otherwise the partial result of a running check is kept.

    False when the row is not queued or running (finished, cancelled, or another
    workspace's id).
    """
    now = datetime.now(UTC)
    values: dict[str, Any] = {
        "state": "cancelled",
        "finished_at": now,
        "updated_at": now,
    }
    if result is not None:
        values["result"] = result
    async with metadata_session() as session:
        updated = (
            await session.scalars(
                sa.update(model_checks_table)
                .where(
                    model_checks_table.c.id == check_id,
                    model_checks_table.c.workspace_id == workspace_id,
                    model_checks_table.c.state.in_(ACTIVE_STATES),
                )
                .values(**values)
                .returning(model_checks_table.c.id)
            )
        ).all()
        await session.commit()
    return bool(updated)


async def fail(
    workspace_id: uuid.UUID,
    check_id: uuid.UUID,
    *,
    result: dict[str, Any],
) -> bool:
    """queued or running -> error, with ``result``. False when the row is already
    finished (a cancel is never overwritten)."""
    now = datetime.now(UTC)
    async with metadata_session() as session:
        updated = (
            await session.scalars(
                sa.update(model_checks_table)
                .where(
                    model_checks_table.c.id == check_id,
                    model_checks_table.c.workspace_id == workspace_id,
                    model_checks_table.c.state.in_(ACTIVE_STATES),
                )
                .values(
                    state="error",
                    result=result,
                    finished_at=now,
                    updated_at=now,
                )
                .returning(model_checks_table.c.id)
            )
        ).all()
        await session.commit()
    return bool(updated)


async def latest_finished_for_fingerprint(
    workspace_id: uuid.UUID, config_fingerprint: str
) -> StoredModelCheck | None:
    """The newest passed, failed or errored check for one configuration."""
    async with metadata_session() as session:
        model = (
            await session.execute(
                sa.select(ModelCheck)
                .where(
                    model_checks_table.c.workspace_id == workspace_id,
                    model_checks_table.c.config_fingerprint == config_fingerprint,
                    model_checks_table.c.state.in_(LABEL_STATES),
                )
                .order_by(model_checks_table.c.finished_at.desc().nulls_last())
                .limit(1)
            )
        ).scalar_one_or_none()
    return None if model is None else _to_stored(model)
