"""Per-workspace model provider records (ADR 0027).

One record per workspace. The API key or AWS credentials are encrypted with the
credential vault, bound to the workspace id. Every query filters by
``workspace_id``.

Only ``decrypt_secret`` returns plaintext, and it exists for the resolver, not
for API responses. ``StoredModelProvider`` carries ``has_secret`` and never the
secret or its blob.
"""

from __future__ import annotations

import enum
import uuid
from dataclasses import dataclass, fields
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

import sqlalchemy as sa

from backend.models.schema import ModelProvider, model_providers_table
from backend.shared.db import metadata_session
from backend.shared.errors import CredentialDecryptionFailed, ModelConfigurationError
from backend.storage.credentials import CredentialVault, EncryptedBlob


class KeepSecret(enum.Enum):
    """Sentinel: ``upsert(secret=KEEP_SECRET)`` leaves the stored secret alone."""

    KEEP = "keep"


KEEP_SECRET = KeepSecret.KEEP


@dataclass(frozen=True, slots=True)
class ModelProviderDraft:
    kind: str
    preset: str | None
    base_url: str | None
    region: str | None
    auth_mode: str
    model_id: str
    reasoning_effort: str | None
    max_output_tokens: int
    strict_tools: bool
    cache_points: bool
    extra_request_fields: dict[str, object] | None
    price_input_per_mtok: Decimal | None
    price_cached_input_per_mtok: Decimal | None
    price_output_per_mtok: Decimal | None


@dataclass(frozen=True, slots=True)
class StoredModelProvider:
    id: uuid.UUID
    workspace_id: uuid.UUID
    kind: str
    preset: str | None
    base_url: str | None
    region: str | None
    auth_mode: str
    model_id: str
    reasoning_effort: str | None
    max_output_tokens: int
    strict_tools: bool
    cache_points: bool
    extra_request_fields: dict[str, object] | None
    price_input_per_mtok: Decimal | None
    price_cached_input_per_mtok: Decimal | None
    price_output_per_mtok: Decimal | None
    has_secret: bool
    version: int
    updated_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


_DRAFT_FIELDS = tuple(field.name for field in fields(ModelProviderDraft))


def _to_stored(model: ModelProvider) -> StoredModelProvider:
    return StoredModelProvider(
        id=model.id,
        workspace_id=model.workspace_id,
        kind=model.kind,
        preset=model.preset,
        base_url=model.base_url,
        region=model.region,
        auth_mode=model.auth_mode,
        model_id=model.model_id,
        reasoning_effort=model.reasoning_effort,
        max_output_tokens=model.max_output_tokens,
        strict_tools=model.strict_tools,
        cache_points=model.cache_points,
        extra_request_fields=model.extra_request_fields,
        price_input_per_mtok=model.price_input_per_mtok,
        price_cached_input_per_mtok=model.price_cached_input_per_mtok,
        price_output_per_mtok=model.price_output_per_mtok,
        has_secret=model.secret_ciphertext is not None,
        version=model.version,
        updated_by=model.updated_by,
        created_at=model.created_at,
        updated_at=model.updated_at,
    )


async def is_configured(workspace_id: uuid.UUID) -> bool:
    """Saved providers have already supplied their required settings and auth."""
    async with metadata_session() as session:
        return bool(
            await session.scalar(
                sa.select(
                    sa.exists().where(
                        model_providers_table.c.workspace_id == workspace_id
                    )
                )
            )
        )


async def get(workspace_id: uuid.UUID) -> StoredModelProvider | None:
    async with metadata_session() as session:
        row = await session.execute(
            sa.select(ModelProvider).where(
                model_providers_table.c.workspace_id == workspace_id
            )
        )
        model = row.scalar_one_or_none()

    if model is None:
        return None
    return _to_stored(model)


async def upsert(
    workspace_id: uuid.UUID,
    draft: ModelProviderDraft,
    *,
    secret: str | None | Literal[KeepSecret.KEEP],
    actor_id: uuid.UUID | None,
    expected: StoredModelProvider | None = None,
) -> StoredModelProvider:
    """Insert or update the workspace's record.

    ``version`` starts at 1 and is bumped on every update. ``secret`` is a
    plaintext string to encrypt, ``None`` to clear the stored secret, or
    ``KEEP_SECRET`` to leave it unchanged.
    """
    now = datetime.now(UTC)
    async with metadata_session() as session:
        row = await session.execute(
            sa.select(ModelProvider)
            .where(model_providers_table.c.workspace_id == workspace_id)
            .with_for_update()
        )
        model = row.scalar_one_or_none()

        if secret is KEEP_SECRET and expected is not None:
            _require_expected(model, expected)

        if model is None:
            model = ModelProvider(
                id=uuid.uuid4(),
                workspace_id=workspace_id,
                version=1,
                created_at=now,
                updated_at=now,
                updated_by=actor_id,
                **{name: getattr(draft, name) for name in _DRAFT_FIELDS},
            )
            session.add(model)
        else:
            for name in _DRAFT_FIELDS:
                setattr(model, name, getattr(draft, name))
            model.version += 1
            model.updated_at = now
            model.updated_by = actor_id

        if secret is not KEEP_SECRET:
            _write_secret(workspace_id, model, secret)

        await session.commit()
        await session.refresh(model)

    return _to_stored(model)


def _write_secret(
    workspace_id: uuid.UUID,
    model: ModelProvider,
    secret: str | None,
) -> None:
    if secret is None:
        model.secret_ciphertext = None
        model.secret_nonce = None
        model.secret_key_version = None
        return

    encrypted = CredentialVault().encrypt(workspace_id, secret.encode("utf-8"))
    model.secret_ciphertext = encrypted.ciphertext
    model.secret_nonce = encrypted.nonce
    model.secret_key_version = encrypted.key_version


async def delete(workspace_id: uuid.UUID) -> bool:
    """Remove the workspace's record. Returns False when there was none."""
    async with metadata_session() as session:
        deleted = (
            await session.scalars(
                sa.delete(model_providers_table)
                .where(model_providers_table.c.workspace_id == workspace_id)
                .returning(model_providers_table.c.id)
            )
        ).all()
        await session.commit()
    return bool(deleted)


def _require_expected(
    model: ModelProvider | None, expected: StoredModelProvider
) -> None:
    if model is None or model.id != expected.id or model.version != expected.version:
        raise ModelConfigurationError(
            "The model settings changed during this request; reload and try again."
        )


async def decrypt_secret(
    workspace_id: uuid.UUID, *, expected: StoredModelProvider | None = None
) -> str | None:
    """Return the plaintext secret for the resolver. Internal use only.

    Do not expose this through an API response or a log line. Returns None when
    the workspace has no record or no stored secret.
    """
    async with metadata_session() as session:
        row = await session.execute(
            sa.select(ModelProvider).where(
                model_providers_table.c.workspace_id == workspace_id
            )
        )
        model = row.scalar_one_or_none()

    if expected is not None:
        _require_expected(model, expected)
    if model is None or model.secret_ciphertext is None:
        return None
    if model.secret_nonce is None or model.secret_key_version is None:
        raise CredentialDecryptionFailed(
            "Stored model provider secret is missing its nonce or key version."
        )

    blob = EncryptedBlob(
        ciphertext=model.secret_ciphertext,
        nonce=model.secret_nonce,
        key_version=model.secret_key_version,
    )
    try:
        plaintext = CredentialVault().decrypt(workspace_id, blob)
        return plaintext.decode("utf-8")
    except Exception as exc:  # noqa: BLE001 — any decode failure means the same fault
        raise CredentialDecryptionFailed(
            "Stored model provider secret could not be decrypted. The encryption "
            "key may have changed since it was saved."
        ) from exc
