from __future__ import annotations

from datetime import UTC, datetime

import sqlalchemy as sa

from backend.models.schema import conversations_table, pins_table
from backend.shared.db import metadata_session
from backend.shared.retention import RESTORE_WINDOW


def utc_now() -> datetime:
    return datetime.now(UTC)


async def handle_purge_soft_deletes(payload: dict[str, object]) -> None:
    del payload

    cutoff = utc_now() - RESTORE_WINDOW

    async with metadata_session() as session:
        await session.execute(
            sa.delete(conversations_table).where(
                conversations_table.c.soft_deleted_at.is_not(None),
                conversations_table.c.soft_deleted_at < cutoff,
            )
        )
        await session.execute(
            sa.delete(pins_table).where(
                pins_table.c.soft_deleted_at.is_not(None),
                pins_table.c.soft_deleted_at < cutoff,
            )
        )
        await session.commit()
