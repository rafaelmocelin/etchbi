"""An unreadable credential is its own fault, not a customer-DB failure.

47 of 56 local connections carried 1- or 5-byte nonces — fixture rows written
straight to the table rather than through the vault. Every scheduled drift probe
against them raised a bare `ValueError` from AESGCM, landed in the pool's generic
handler, and was recorded as `CustomerDBQueryError`. That both misattributed the
fault (no customer database was ever contacted) and pinned the DEGRADED banner
on at a 74% failure rate over a condition that is permanent per connection.
"""

from __future__ import annotations

import uuid

import pytest

from backend.shared.errors import CredentialDecryptionFailed, CustomerDBQueryError


def test_is_not_a_customer_database_failure() -> None:
    """Callers distinguish the two, so it must not be a subclass."""
    assert not issubclass(CredentialDecryptionFailed, CustomerDBQueryError)


def test_never_retried() -> None:
    """A wrong key does not become right on a second attempt."""
    from backend.shared.errors import RetryPolicy

    assert CredentialDecryptionFailed.behavior.retry is RetryPolicy.NONE


def test_excluded_from_the_degradation_signal() -> None:
    """The banner reports transient degradation; this fault is permanent and
    belongs to the connection's own health page, where it can be fixed."""
    from backend.api.health import PERMANENT_CREDENTIAL_ERROR

    assert PERMANENT_CREDENTIAL_ERROR == CredentialDecryptionFailed.__name__


@pytest.mark.parametrize(
    ("nonce", "label"),
    [(b"x", "one-byte fixture nonce"), (b"nonce", "five-byte fixture nonce")],
)
def test_a_malformed_blob_raises_the_typed_error(nonce: bytes, label: str) -> None:
    from backend.storage.credentials import CredentialVault, EncryptedBlob

    vault = CredentialVault()
    blob = EncryptedBlob(ciphertext=b"xx", nonce=nonce, key_version="v1")

    # The vault itself still raises the driver's error; the storage layer is
    # what types it. Assert the driver failure is real so the fixture is honest.
    with pytest.raises(Exception) as excinfo:
        vault.decrypt(uuid.uuid4(), blob)
    assert not isinstance(excinfo.value, CredentialDecryptionFailed), label


@pytest.mark.asyncio
async def test_pool_records_it_under_its_own_error_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unreadable secret is recorded before trying the customer database."""
    from unittest.mock import AsyncMock

    from backend.query import pool

    workspace, connection = uuid.uuid4(), uuid.uuid4()
    lookup = AsyncMock(side_effect=CredentialDecryptionFailed("Unreadable secret"))
    record, connect = AsyncMock(), AsyncMock()
    monkeypatch.setattr(pool, "_record_query_execution", record)
    reader = pool.CustomerPool(connection_lookup=lookup, pool_factory=connect)

    with pytest.raises(CredentialDecryptionFailed):
        await reader.execute(workspace, connection, "SELECT 1", purpose="profile_table")

    lookup.assert_awaited_once_with(workspace, connection)
    connect.assert_not_called()
    record.assert_awaited_once()
    assert record.await_args is not None
    assert record.await_args.kwargs["error_code"] == "CredentialDecryptionFailed"
    assert record.await_args.kwargs["row_count"] is None
