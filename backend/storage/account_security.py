"""Account-wide security changes span all memberships of the same User."""

from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from backend.auth.session_cookie import SessionData
from backend.models.schema import password_resets_table, user_mfa_table, users_table
from backend.shared.errors import SessionInvalidCode, SessionInvalidError


async def lock_current_credentials(
    session: AsyncSession, user_id: UUID, cookie: SessionData | None
) -> None:
    """A sign-in checked before a reset cannot create a fresh grant after it.

    Keep the share lock through grant creation. Development identities with
    no browser cookie are confined to version zero.
    """
    version = await session.scalar(
        sa.select(users_table.c.auth_version)
        .where(users_table.c.id == user_id)
        .with_for_update(read=True)
    )
    if version != (cookie.auth_version if cookie else 0):
        raise SessionInvalidError(SessionInvalidCode.SESSION_INVALID, "Sign in again.")


async def invalidate_access(session: AsyncSession, user_id: UUID) -> None:
    """Commit together with the credential mutation. Leave memberships intact."""
    await session.execute(
        users_table.update()
        .where(users_table.c.id == user_id)
        .values(auth_version=users_table.c.auth_version + 1)
    )
    await session.execute(
        password_resets_table.delete().where(password_resets_table.c.user_id == user_id)
    )
    # A setup key issued before a password change must never become a
    # second factor afterwards. Retain confirmed factors and spent codes.
    await session.execute(
        user_mfa_table.delete().where(
            user_mfa_table.c.user_id == user_id,
            user_mfa_table.c.enabled_at.is_(None),
        )
    )
    # Keep spent consent request IDs until their normal expiry. An in-flight
    # exchange owns its consent row, so wait for it before deleting the tokens
    # in a separate statement with a fresh READ COMMITTED snapshot.
    await session.execute(
        sa.text(
            "UPDATE mcp_consents SET code_hash = NULL "
            "WHERE user_id = :user AND code_hash IS NOT NULL"
        ),
        {"user": user_id},
    )
    await session.execute(
        sa.text("DELETE FROM mcp_tokens WHERE user_id = :user"), {"user": user_id}
    )
