"""The public default password of the migration-seeded bootstrap admin.

Migration 0012 gives the bootstrap admin this hash, and its password is published in
the README. Outside dev that password is not a credential: such a user cannot sign in,
and an install is not set up until the bootstrap rows are claimed
(`backend/storage/setup.py`). The migration keeps its own copy of the value, because
migrations are frozen; the test suite asserts the two match.
"""

from __future__ import annotations

import uuid

from backend.shared.config import Settings

# The ids the phase-1 migration seeds when ETCHBI_BOOTSTRAP_* is unset.
BOOTSTRAP_WORKSPACE_ID = uuid.UUID("11111111-1111-1111-1111-111111111111")
BOOTSTRAP_USER_ID = uuid.UUID("22222222-2222-2222-2222-222222222222")

BOOTSTRAP_PASSWORD_HASH = (
    "pbkdf2_sha256$600000$0fc445e3d3d7738e9cf3f0da94b26840$"
    "96923bf318f3bd037b05c8e1ee415ddd7e1cf05ce108bece6a4a69a03d0d9e11"
)


def sign_in_refused_for_default_hash(stored_hash: str, settings: Settings) -> bool:
    """True when this stored hash must not authenticate under these settings.

    Dev keeps the public default so local installs keep working. Everywhere else the
    default hash is refused.
    """
    return (
        not settings.etchbi_development_auth_enabled
        and stored_hash == BOOTSTRAP_PASSWORD_HASH
    )
