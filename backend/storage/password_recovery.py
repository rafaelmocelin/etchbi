"""One short-lived reset code per account. Only the installation CLI can issue one."""

from __future__ import annotations

import asyncio
import hashlib
import secrets
from datetime import timedelta

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert

from backend.auth.bootstrap import BOOTSTRAP_PASSWORD_HASH
from backend.auth.passwords import check_new_password, hash_password
from backend.evaluation.model_check.ids import MODEL_CHECK_USER_ID
from backend.models.schema import password_resets_table as resets
from backend.models.schema import users_table as users
from backend.shared.db import metadata_session
from backend.storage.account_security import invalidate_access

RESET_MINUTES = 15


def _digest(code: str) -> bytes:
    return hashlib.sha256(code.encode("utf-8")).digest()


async def issue_reset_code(email: str) -> str | None:
    """Refuse ambiguous addresses and the unclaimed installation identity."""
    identity = email.strip().lower()
    if not identity:
        return None
    async with metadata_session() as session, session.begin():
        matches = (
            await session.execute(
                sa.select(users.c.id, users.c.hashed_password)
                .where(sa.func.lower(users.c.email) == identity)
                .limit(2)
                .with_for_update()
            )
        ).all()
        if (
            len(matches) != 1
            or matches[0].id == MODEL_CHECK_USER_ID
            or matches[0].hashed_password == BOOTSTRAP_PASSWORD_HASH
        ):
            return None

        code = secrets.token_urlsafe(32)
        values = {
            "digest": _digest(code),
            "expires_at": sa.func.clock_timestamp() + timedelta(minutes=RESET_MINUTES),
        }
        await session.execute(
            insert(resets)
            .values(user_id=matches[0].id, **values)
            .on_conflict_do_update(index_elements=[resets.c.user_id], set_=values)
        )
    return code


async def reset_password(email: str, code: str, new_password: str) -> bool:
    """A valid code replaces only the password. MFA continues to apply at login."""
    check_new_password(new_password)
    digest = _digest(code)
    async with metadata_session() as session, session.begin():
        # Reject guesses before any expensive hashing. Serialize with issuance
        # and security changes by locking the user before the reset record.
        user_id = await session.scalar(
            sa.select(users.c.id)
            .join(resets, resets.c.user_id == users.c.id)
            .where(
                sa.func.lower(users.c.email) == email.strip().lower(),
                resets.c.digest == digest,
                resets.c.expires_at > sa.func.clock_timestamp(),
            )
            .with_for_update(of=users)
        )
        if user_id is None:
            return False
        # A reissue or concurrent redemption may have won while we waited.
        consumed = await session.scalar(
            resets.delete()
            .where(
                resets.c.user_id == user_id,
                resets.c.digest == digest,
                resets.c.expires_at > sa.func.clock_timestamp(),
            )
            .returning(resets.c.user_id)
        )
        if consumed is None:
            return False
        hashed = await asyncio.to_thread(hash_password, new_password)
        await session.execute(
            users.update().where(users.c.id == user_id).values(hashed_password=hashed)
        )
        await invalidate_access(session, user_id)
    return True
