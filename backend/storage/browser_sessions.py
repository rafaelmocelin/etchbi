"""Browser sign-outs, scoped to the user across their workspace switches."""

from datetime import datetime, timedelta
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert

from backend.models.schema import (
    ended_browser_sessions_table,
    users_table,
    workspace_members_table,
)
from backend.shared.config import MAX_SESSION_HOURS
from backend.shared.db import metadata_session


async def browser_access(
    user_id: UUID, workspace_id: UUID, session_id: UUID, auth_version: int
) -> tuple[datetime | None, bool]:
    """One read, including when the active membership was removed."""
    member = workspace_members_table.c
    ended = ended_browser_sessions_table.c
    joined = sa.select(member.created_at).where(
        member.workspace_id == workspace_id, member.user_id == user_id
    )
    signed_out = sa.exists().where(
        ended.user_id == user_id, ended.session_id == session_id
    )
    credentials_changed = sa.exists().where(
        users_table.c.id == user_id, users_table.c.auth_version != auth_version
    )
    async with metadata_session() as session:
        row = (
            await session.execute(
                sa.select(joined.scalar_subquery(), signed_out | credentials_changed)
            )
        ).one()
    return row[0], row[1]


async def end_browser_session(
    user_id: UUID, session_id: UUID, issued_at: datetime
) -> None:
    # Keep the marker until even earlier copies from before a policy change
    # cannot authenticate. Signing out again or after user deletion is safe.
    ended = ended_browser_sessions_table
    discard_at = issued_at + timedelta(hours=MAX_SESSION_HOURS)
    rows = sa.select(
        users_table.c.id, sa.literal(session_id), sa.literal(discard_at)
    ).where(users_table.c.id == user_id)
    async with metadata_session() as session, session.begin():
        await session.execute(ended.delete().where(ended.c.discard_at <= sa.func.now()))
        await session.execute(
            insert(ended)
            .from_select(["user_id", "session_id", "discard_at"], rows)
            .on_conflict_do_nothing()
        )
