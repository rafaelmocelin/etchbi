"""Authenticator codes (RFC 6238) and single-use backup codes.

Pure helpers with no clock or storage: callers pass the time and the last
accepted step. Codes are standard TOTP: HMAC-SHA1, 30-second steps, six
digits, so any common authenticator app works. One step of skew either way
covers clock drift and typing time.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
from datetime import datetime
from urllib.parse import quote, urlencode

STEP_SECONDS = 30
DIGITS = 6
SKEW_STEPS = 1
SEED_BYTES = 20
ISSUER = "EtchBI"

BACKUP_CODE_COUNT = 10
# 16 symbols from a 32-symbol alphabet: 80 random bits per code. No 0/o or 1/l.
_BACKUP_ALPHABET = "abcdefghijkmnpqrstuvwxyz23456789"
_BACKUP_GROUPS = 4
_BACKUP_GROUP_LENGTH = 4
_BACKUP_LENGTH = _BACKUP_GROUPS * _BACKUP_GROUP_LENGTH


def new_seed() -> bytes:
    return secrets.token_bytes(SEED_BYTES)


def seed_to_base32(seed: bytes) -> str:
    """The secret as authenticator apps expect it: base32, no padding."""
    return base64.b32encode(seed).decode("ascii").rstrip("=")


def provisioning_uri(seed: bytes, account: str) -> str:
    label = quote(f"{ISSUER}:{account}", safe="@:")
    query = urlencode(
        {
            "secret": seed_to_base32(seed),
            "issuer": ISSUER,
            "algorithm": "SHA1",
            "digits": DIGITS,
            "period": STEP_SECONDS,
        }
    )
    return f"otpauth://totp/{label}?{query}"


def time_step(moment: datetime) -> int:
    return int(moment.timestamp()) // STEP_SECONDS


def code_at(seed: bytes, step: int) -> str:
    digest = hmac.new(seed, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(value % 10**DIGITS).zfill(DIGITS)


def normalize_code(code: str) -> str:
    """Drop spaces and hyphens people copy along with a code; lower-case it."""
    return "".join(code.split()).replace("-", "").lower()


def looks_like_authenticator_code(normalized: str) -> bool:
    return len(normalized) == DIGITS and normalized.isascii() and normalized.isdigit()


def matching_step(
    seed: bytes, code: str, moment: datetime, *, after_step: int | None
) -> int | None:
    """The step `code` belongs to, if it is current and newer than `after_step`.

    A step at or before the last accepted one is refused, so a code can be used
    once and an older code cannot follow a newer one.
    """
    normalized = normalize_code(code)
    if not looks_like_authenticator_code(normalized):
        return None
    current = time_step(moment)
    found: int | None = None
    # Compare every candidate so timing does not depend on which one matches.
    for step in range(current - SKEW_STEPS, current + SKEW_STEPS + 1):
        if hmac.compare_digest(code_at(seed, step), normalized) and (
            after_step is None or step > after_step
        ):
            found = step if found is None else found
    return found


def new_backup_codes() -> list[str]:
    codes = []
    for _ in range(BACKUP_CODE_COUNT):
        raw = "".join(secrets.choice(_BACKUP_ALPHABET) for _ in range(_BACKUP_LENGTH))
        codes.append(
            "-".join(
                raw[index : index + _BACKUP_GROUP_LENGTH]
                for index in range(0, _BACKUP_LENGTH, _BACKUP_GROUP_LENGTH)
            )
        )
    return codes


def looks_like_backup_code(normalized: str) -> bool:
    return len(normalized) == _BACKUP_LENGTH and all(
        symbol in _BACKUP_ALPHABET for symbol in normalized
    )
