from __future__ import annotations

import uuid

import pytest
from cryptography.exceptions import InvalidTag

from backend.shared.config import get_settings
from backend.storage.credentials import CredentialVault


def _configure_dev_master_key(monkeypatch) -> None:
    monkeypatch.setenv(
        "KMS_MASTER_KEY",
        "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
    )
    get_settings.cache_clear()


def test_encrypt_decrypt_round_trip(monkeypatch) -> None:
    _configure_dev_master_key(monkeypatch)

    vault = CredentialVault()
    plaintext = b"postgres://readonly:secret@example.internal/warehouse"
    workspace_id = uuid.uuid4()

    blob = vault.encrypt(workspace_id, plaintext)

    assert blob.ciphertext != plaintext
    assert vault.decrypt(workspace_id, blob) == plaintext


def test_encrypt_uses_unique_nonce_per_blob(monkeypatch) -> None:
    _configure_dev_master_key(monkeypatch)

    vault = CredentialVault()
    plaintext = b"same secret"
    workspace_id = uuid.uuid4()

    first = vault.encrypt(workspace_id, plaintext)
    second = vault.encrypt(workspace_id, plaintext)

    assert first.nonce != second.nonce
    assert first.ciphertext != second.ciphertext
    assert vault.decrypt(workspace_id, first) == plaintext
    assert vault.decrypt(workspace_id, second) == plaintext


def test_decrypt_rejects_wrong_workspace_scope(monkeypatch) -> None:
    _configure_dev_master_key(monkeypatch)

    vault = CredentialVault()
    blob = vault.encrypt(uuid.uuid4(), b"wrong workspace should fail")

    with pytest.raises(InvalidTag):
        vault.decrypt(uuid.uuid4(), blob)
