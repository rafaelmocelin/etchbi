"""Second factor storage: an encrypted authenticator seed and backup code digests.

Every function runs in the caller's transaction and locks the User's factor
row before reading it, so concurrent requests on any route consume a code at
most once. Callers hold the sign-in throttle lock for the User's email first
(see `backend.storage.sign_in_throttle`), which orders these locks the same
way on every path and counts wrong codes against the password budget.

The seed is encrypted with AES-GCM under a key derived from the installation
master key for this User, and the User id is bound as associated data, so a
ciphertext copied to another User does not decrypt. Backup codes are kept
only as keyed digests and are marked used, never reused.
"""

from __future__ import annotations

import enum
import hashlib
import hmac
import os
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

import sqlalchemy as sa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.auth import totp
from backend.models.schema import user_mfa_backup_codes_table, user_mfa_table
from backend.shared.errors import (
    InvalidCredentials,
    InvalidSecondFactor,
    SecondFactorRequired,
    SecondFactorStateConflict,
)
from backend.storage.credentials import (
    DEV_ENV_KEY_VERSION,
    KEY_BYTES,
    NONCE_BYTES,
    _load_master_key,
)
from backend.storage.sign_in_throttle import (
    authenticator_attempts,
    record_authenticator_failure,
)

if TYPE_CHECKING:
    from backend.storage.sign_in_throttle import PasswordCheck

ENROLLMENT_LIFETIME = timedelta(minutes=10)

_SEED_INFO = b"etchbi:mfa-seed:v1"
_BACKUP_INFO = b"etchbi:mfa-backup-code:v1"

_factors = user_mfa_table
_backup = user_mfa_backup_codes_table


class FactorOutcome(enum.Enum):
    NOT_ENROLLED = "not_enrolled"
    MISSING = "missing"
    INVALID = "invalid"
    VERIFIED = "verified"


@dataclass(frozen=True, slots=True)
class FactorStatus:
    enabled: bool
    backup_codes_remaining: int


def _user_key(user_id: uuid.UUID, info: bytes) -> bytes:
    return HKDF(
        algorithm=SHA256(), length=KEY_BYTES, salt=user_id.bytes, info=info
    ).derive(_load_master_key())


def _seed_context(user_id: uuid.UUID) -> bytes:
    return _SEED_INFO + b"\0" + user_id.bytes


def encrypt_seed(user_id: uuid.UUID, seed: bytes) -> tuple[bytes, bytes]:
    nonce = os.urandom(NONCE_BYTES)
    ciphertext = AESGCM(_user_key(user_id, _SEED_INFO)).encrypt(
        nonce, seed, _seed_context(user_id)
    )
    return ciphertext, nonce


def decrypt_seed(user_id: uuid.UUID, ciphertext: bytes, nonce: bytes) -> bytes:
    return AESGCM(_user_key(user_id, _SEED_INFO)).decrypt(
        nonce, ciphertext, _seed_context(user_id)
    )


def backup_code_digest(user_id: uuid.UUID, code: str) -> bytes:
    key = _user_key(user_id, _BACKUP_INFO)
    return hmac.new(
        key, totp.normalize_code(code).encode("ascii", "replace"), hashlib.sha256
    ).digest()


async def status(session: AsyncSession, user_id: uuid.UUID) -> FactorStatus:
    enabled = (
        await session.execute(
            sa.select(_factors.c.enabled_at).where(_factors.c.user_id == user_id)
        )
    ).scalar_one_or_none() is not None
    remaining = 0
    if enabled:
        remaining = (
            await session.execute(
                sa.select(sa.func.count()).where(
                    _backup.c.user_id == user_id, _backup.c.used_at.is_(None)
                )
            )
        ).scalar_one()
    return FactorStatus(enabled=enabled, backup_codes_remaining=remaining)


async def _locked_factor(
    session: AsyncSession, user_id: uuid.UUID
) -> sa.RowMapping | None:
    return (
        (
            await session.execute(
                sa.select(_factors)
                .where(_factors.c.user_id == user_id)
                .with_for_update()
            )
        )
        .mappings()
        .one_or_none()
    )


async def verify(
    session: AsyncSession,
    user_id: uuid.UUID,
    code: str | None,
    *,
    now: datetime,
    allow_last_backup: bool = False,
) -> FactorOutcome:
    """Check and consume a code for an enabled factor.

    `now` is the database clock from the caller's throttle check. A verified
    authenticator code records its step; a verified backup code is marked used.
    Both writes commit with the caller's change, so a rolled-back request
    consumes nothing.
    """
    factor = await _locked_factor(session, user_id)
    if factor is None or factor["enabled_at"] is None:
        return FactorOutcome.NOT_ENROLLED
    if code is None or not totp.normalize_code(code):
        return FactorOutcome.MISSING
    normalized = totp.normalize_code(code)
    if totp.looks_like_authenticator_code(normalized):
        recent = await authenticator_attempts(session, user_id, now)
        seed = decrypt_seed(user_id, factor["seed_ciphertext"], factor["seed_nonce"])
        step = totp.matching_step(
            seed, normalized, now, after_step=factor["last_used_step"]
        )
        if step is None:
            await record_authenticator_failure(session, user_id, now, recent)
            return FactorOutcome.INVALID
        await session.execute(
            sa.update(_factors)
            .where(_factors.c.user_id == user_id)
            .values(last_used_step=step)
        )
        return FactorOutcome.VERIFIED
    if not totp.looks_like_backup_code(normalized):
        return FactorOutcome.INVALID
    digest = backup_code_digest(user_id, normalized)
    if not allow_last_backup:
        # The factor lock serializes all consumption and replacement. Reserve
        # the last valid code for recovery, even on sign-in via an invitation.
        unused = (
            await session.scalars(
                sa.select(_backup.c.code_digest)
                .where(_backup.c.user_id == user_id, _backup.c.used_at.is_(None))
                .limit(2)
            )
        ).all()
        if len(unused) == 1 and hmac.compare_digest(unused[0], digest):
            raise InvalidCredentials("last_backup_code")
    used = await session.execute(
        sa.update(_backup)
        .where(
            _backup.c.user_id == user_id,
            _backup.c.code_digest == digest,
            _backup.c.used_at.is_(None),
        )
        .values(used_at=now)
        .returning(_backup.c.user_id)
    )
    if used.first() is None:
        return FactorOutcome.INVALID
    return FactorOutcome.VERIFIED


async def require_second_factor(
    check: PasswordCheck,
    user_id: uuid.UUID,
    code: str | None,
    *,
    allow_last_backup: bool = False,
) -> bool:
    """After a correct password, demand and consume any enabled second factor.

    Returns whether a factor was verified (False when none is enabled).
    Raises `SecondFactorRequired` for an omitted code, recording nothing and
    clearing nothing. Raises `InvalidSecondFactor` for a wrong or reused code
    after counting it as a failure in the shared budget.
    """
    outcome = await verify(
        check.session, user_id, code, now=check.now, allow_last_backup=allow_last_backup
    )
    if outcome is FactorOutcome.MISSING:
        raise SecondFactorRequired()
    if outcome is FactorOutcome.INVALID:
        await check.fail()
        raise InvalidSecondFactor()
    return outcome is FactorOutcome.VERIFIED


async def start_enrollment(
    session: AsyncSession, user_id: uuid.UUID, *, now: datetime
) -> bytes:
    """Replace any pending enrollment with a new seed; refuse if already enabled."""
    factor = await _locked_factor(session, user_id)
    if factor is not None and factor["enabled_at"] is not None:
        raise SecondFactorStateConflict("Two-step verification is already on.")
    seed = totp.new_seed()
    ciphertext, nonce = encrypt_seed(user_id, seed)
    values = {
        "seed_ciphertext": ciphertext,
        "seed_nonce": nonce,
        "key_version": DEV_ENV_KEY_VERSION,
        "enabled_at": None,
        "pending_expires_at": now + ENROLLMENT_LIFETIME,
        "last_used_step": None,
    }
    statement = insert(_factors).values(user_id=user_id, **values)
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=[_factors.c.user_id], set_=values
        )
    )
    return seed


async def confirm_enrollment(
    session: AsyncSession, user_id: uuid.UUID, code: str, *, now: datetime
) -> list[str] | None:
    """Enable a pending factor after a matching code; return new backup codes.

    Returns None for a wrong code so the caller can count the failure.
    Raises `SecondFactorStateConflict` when nothing is pending or it expired.
    """
    factor = await _locked_factor(session, user_id)
    if (
        factor is None
        or factor["enabled_at"] is not None
        or factor["pending_expires_at"] <= now
    ):
        raise SecondFactorStateConflict("Start two-step verification setup again.")
    seed = decrypt_seed(user_id, factor["seed_ciphertext"], factor["seed_nonce"])
    step = totp.matching_step(seed, code, now, after_step=None)
    if step is None:
        return None
    await session.execute(
        sa.update(_factors)
        .where(_factors.c.user_id == user_id)
        .values(enabled_at=now, pending_expires_at=None, last_used_step=step)
    )
    return await issue_backup_codes(session, user_id)


async def issue_backup_codes(session: AsyncSession, user_id: uuid.UUID) -> list[str]:
    """Replace the entire set while the verified factor is locked."""
    codes = totp.new_backup_codes()
    await session.execute(sa.delete(_backup).where(_backup.c.user_id == user_id))
    await session.execute(
        sa.insert(_backup),
        [
            {"user_id": user_id, "code_digest": backup_code_digest(user_id, code)}
            for code in codes
        ],
    )
    return codes


async def remove(session: AsyncSession, user_id: uuid.UUID) -> None:
    await session.execute(sa.delete(_backup).where(_backup.c.user_id == user_id))
    await session.execute(sa.delete(_factors).where(_factors.c.user_id == user_id))
