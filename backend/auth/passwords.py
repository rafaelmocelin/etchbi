from __future__ import annotations

import hashlib
import hmac
import secrets

PBKDF2_ALGORITHM = "pbkdf2_sha256"
PBKDF2_ITERATIONS = 600_000
SALT_BYTES = 16

# New passwords (first Admin, invited new accounts) need at least this many Unicode
# code points. Python's `len` counts code points, and the password is checked exactly
# as typed: never trimmed or normalized. Existing passwords are not re-checked.
NEW_PASSWORD_MIN_CODE_POINTS = 12
NEW_PASSWORD_TOO_SHORT_MESSAGE = (
    f"Password must be at least {NEW_PASSWORD_MIN_CODE_POINTS} characters."
)


def check_new_password(password: str) -> str:
    """Return the password unchanged, or raise `ValueError` if it is too short.

    The error message never contains the password, so it is safe to return to the
    client as a validation message.
    """
    if len(password) < NEW_PASSWORD_MIN_CODE_POINTS:
        raise ValueError(NEW_PASSWORD_TOO_SHORT_MESSAGE)
    return password


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(SALT_BYTES)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        PBKDF2_ITERATIONS,
    )
    return (
        f"{PBKDF2_ALGORITHM}${PBKDF2_ITERATIONS}$"
        f"{salt.hex()}${digest.hex()}"
    )


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        algorithm, iterations_text, salt_hex, digest_hex = stored_hash.split("$", 3)
    except ValueError:
        return False

    if algorithm != PBKDF2_ALGORITHM:
        return False

    try:
        iterations = int(iterations_text)
        salt = bytes.fromhex(salt_hex)
        expected_digest = bytes.fromhex(digest_hex)
    except ValueError:
        return False

    actual_digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        iterations,
    )
    # Older invitations could create an account with an empty password.
    # Still perform the full comparison for these accounts.
    return hmac.compare_digest(actual_digest, expected_digest) and bool(password)

