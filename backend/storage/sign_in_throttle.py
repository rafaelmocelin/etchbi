"""One password-failure budget per sign-in identity, shared by every API process.

Login and existing-account invitation acceptance both verify a password for a
normalized email. Each check holds the identity's row lock, in the caller's own
transaction, from before the lookup until the result is recorded, so
concurrent checks run one at a time and cannot overspend the budget. Unknown
emails get the same budget, so a 429 does not reveal whether an account exists.

At most `FAILURE_LIMIT` failures are allowed within any `WINDOW`, measured on
the database clock. A refused attempt records nothing, so retrying while
refused does not push recovery back. A wrong authenticator or backup code
counts as a failure. Only a fully verified sign-in (password and any second
factor) clears the row.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.auth.bootstrap import (
    BOOTSTRAP_PASSWORD_HASH,
    sign_in_refused_for_default_hash,
)
from backend.auth.passwords import verify_password
from backend.models.schema import sign_in_throttles_table
from backend.shared.config import get_settings
from backend.shared.errors import SignInThrottled

FAILURE_LIMIT = 5
WINDOW = timedelta(seconds=60)
AUTHENTICATOR_WINDOW = timedelta(days=1)
AUTHENTICATOR_LIMIT = 12
# Expired rows removed per recorded failure; keeps the table near the number of
# identities that failed within the last window.
PRUNE_BATCH = 100

_table = sign_in_throttles_table


def identity_key(email: str) -> str:
    """A keyed digest of the normalized email; the email is never stored."""
    secret = get_settings().etchbi_session_secret.encode("utf-8")
    normalized = email.strip().lower().encode("utf-8")
    digest = hmac.new(secret, b"sign-in-throttle\0" + normalized, hashlib.sha256)
    return digest.hexdigest()


def authenticator_key(user_id: UUID) -> str:
    secret = get_settings().etchbi_session_secret.encode("utf-8")
    return hmac.new(
        secret, b"authenticator-limit\0" + user_id.bytes, hashlib.sha256
    ).hexdigest()


async def authenticator_attempts(
    session: AsyncSession, user_id: UUID, now: datetime
) -> list[datetime]:
    """Called under the user's factor lock, before comparing any six-digit code."""
    times = await session.scalar(
        sa.select(_table.c.failed_at)
        .where(_table.c.identity_key == authenticator_key(user_id))
        .with_for_update()
    )
    recent = sorted(t for t in times or [] if t > now - AUTHENTICATOR_WINDOW)
    if len(recent) >= AUTHENTICATOR_LIMIT:
        wait = recent[0] + AUTHENTICATOR_WINDOW - now
        raise SignInThrottled(
            max(1, math.ceil(wait.total_seconds())), authenticator_only=True
        )
    return recent


async def record_authenticator_failure(
    session: AsyncSession, user_id: UUID, now: datetime, recent: list[datetime]
) -> None:
    """Commit both failures together. Success clears only the short window."""
    values = dict(failed_at=[*recent, now], expires_at=now + AUTHENTICATOR_WINDOW)
    await session.execute(
        insert(_table)
        .values(identity_key=authenticator_key(user_id), **values)
        .on_conflict_do_update(index_elements=[_table.c.identity_key], set_=values)
    )


@dataclass(slots=True)
class PasswordCheck:
    """A locked budget for one password check; resolve it exactly once."""

    session: AsyncSession
    key: str
    now: datetime
    recent: list[datetime]

    async def password_matches(self, password: str, stored_hash: str | None) -> bool:
        """Use the same hashing work and credential policy on both sign-in paths.

        A mismatch is recorded and committed. A match clears nothing: a
        second factor may still be needed, and an omitted or wrong code must
        not reset earlier failures. Call `succeed` once every factor passes.
        """
        # Unknown identities get a real hash comparison but can never authenticate.
        # Keep PBKDF2 off the API event loop while the row is locked.
        matches = await asyncio.to_thread(
            verify_password, password, stored_hash or BOOTSTRAP_PASSWORD_HASH
        )
        if (
            not matches
            or not stored_hash
            or sign_in_refused_for_default_hash(stored_hash, get_settings())
        ):
            await self._failed()
            return False
        return True

    async def fail(self) -> None:
        """Count a wrong second-factor code against the same budget."""
        await self._failed()

    async def succeed(self) -> None:
        """Clear the budget; the caller commits this with its other changes."""
        await self.session.execute(
            _table.delete().where(_table.c.identity_key == self.key)
        )

    async def _failed(self) -> None:
        """Record the failure and commit it.

        Committing here means the caller's later rollback (for example the
        aborted invitation acceptance) cannot undo the count. Call it before
        the transaction has any other writes that must not be committed.
        """
        failures = [*self.recent, self.now][-FAILURE_LIMIT:]
        await self.session.execute(
            _table.update()
            .where(_table.c.identity_key == self.key)
            .values(failed_at=failures, expires_at=self.now + WINDOW)
        )
        expired = (
            sa.select(_table.c.identity_key)
            .where(_table.c.expires_at <= self.now)
            .limit(PRUNE_BATCH)
            .with_for_update(skip_locked=True)
        )
        await self.session.execute(
            _table.delete().where(_table.c.identity_key.in_(expired.scalar_subquery()))
        )
        await self.session.commit()


async def begin_password_check(session: AsyncSession, email: str) -> PasswordCheck:
    """Lock the identity's budget, or raise `SignInThrottled` if it is spent."""
    key = identity_key(email)
    row = insert(_table).values(identity_key=key, expires_at=sa.func.clock_timestamp())
    # The no-op update takes the row lock; clock_timestamp() in RETURNING is
    # read after any wait for a concurrent check of the same identity.
    locked = row.on_conflict_do_update(
        index_elements=[_table.c.identity_key],
        set_={"identity_key": row.excluded.identity_key},
    ).returning(_table.c.failed_at, sa.func.clock_timestamp())
    failed_at, now = (await session.execute(locked)).one()
    recent = sorted(moment for moment in failed_at if moment > now - WINDOW)
    if len(recent) >= FAILURE_LIMIT:
        wait = recent[-FAILURE_LIMIT] + WINDOW - now
        raise SignInThrottled(max(1, math.ceil(wait.total_seconds())))
    return PasswordCheck(session=session, key=key, now=now, recent=recent)
