from __future__ import annotations

import os
import uuid
from dataclasses import dataclass

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from backend.shared.config import get_settings

HKDF_INFO = b"etchbi:credential-vault"
NONCE_BYTES = 12
KEY_BYTES = 32
DEV_ENV_KEY_VERSION = "dev-env-v1"


@dataclass(frozen=True, slots=True)
class EncryptedBlob:
    ciphertext: bytes
    nonce: bytes
    key_version: str


class CredentialVault:
    def __init__(self, *, key_version: str = DEV_ENV_KEY_VERSION) -> None:
        self._master_key = _load_master_key()
        self._key_version = key_version

    def encrypt(self, workspace_id: uuid.UUID, plaintext: bytes) -> EncryptedBlob:
        nonce = os.urandom(NONCE_BYTES)
        ciphertext = AESGCM(self._workspace_key(workspace_id)).encrypt(
            nonce,
            plaintext,
            None,
        )
        return EncryptedBlob(
            ciphertext=ciphertext,
            nonce=nonce,
            key_version=self._key_version,
        )

    def decrypt(self, workspace_id: uuid.UUID, blob: EncryptedBlob) -> bytes:
        return AESGCM(self._workspace_key(workspace_id)).decrypt(
            blob.nonce,
            blob.ciphertext,
            None,
        )

    def _workspace_key(self, workspace_id: uuid.UUID) -> bytes:
        hkdf = HKDF(
            algorithm=SHA256(),
            length=KEY_BYTES,
            salt=workspace_id.bytes,
            info=HKDF_INFO,
        )
        return hkdf.derive(self._master_key)


def _load_master_key() -> bytes:
    raw_key = get_settings().kms_master_key
    try:
        master_key = bytes.fromhex(raw_key)
    except ValueError as exc:
        raise ValueError("KMS_MASTER_KEY must be a 32-byte hex string.") from exc

    if len(master_key) != KEY_BYTES:
        raise ValueError("KMS_MASTER_KEY must be a 32-byte hex string.")

    return master_key
