from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from backend.reports.tests.test_build_report import run_db
from backend.shared.db import metadata_session
from backend.storage import model_providers
from backend.storage.model_providers import (
    KEEP_SECRET,
    ModelProviderDraft,
)


def _draft(**overrides: object) -> ModelProviderDraft:
    values: dict[str, object] = {
        "kind": "openai_compatible",
        "preset": "opper",
        "base_url": "https://api.opper.example/v2",
        "region": None,
        "auth_mode": "api_key",
        "model_id": "openai/gpt-6.1-sol",
        "reasoning_effort": "low",
        "max_output_tokens": 32768,
        "strict_tools": True,
        "cache_points": True,
        "extra_request_fields": None,
        "price_input_per_mtok": Decimal("1.250000"),
        "price_cached_input_per_mtok": None,
        "price_output_per_mtok": Decimal("10.000000"),
    }
    values.update(overrides)
    return ModelProviderDraft(**values)  # type: ignore[arg-type]


async def _seed_workspace(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Model providers', :slug, 'internal')"
            ),
            {"id": workspace_id, "slug": f"mp-{workspace_id.hex[:10]}"},
        )
        await session.commit()


async def _cleanup_workspaces(*workspace_ids: uuid.UUID) -> None:
    async with metadata_session() as session:
        for workspace_id in workspace_ids:
            await session.execute(
                text("DELETE FROM workspaces WHERE id = :id"), {"id": workspace_id}
            )
        await session.commit()


async def _raw_secret_ciphertext(workspace_id: uuid.UUID) -> bytes | None:
    async with metadata_session() as session:
        return await session.scalar(
            text(
                "SELECT secret_ciphertext FROM model_providers WHERE workspace_id = :ws"
            ),
            {"ws": workspace_id},
        )


def test_upsert_then_get_round_trips_every_field() -> None:
    workspace_id, actor_id = uuid.uuid4(), uuid.uuid4()
    extra = {"thinking": {"type": "enabled"}}

    async def scenario() -> None:
        await _seed_workspace(workspace_id)
        try:
            draft = _draft(
                kind="bedrock",
                preset="bedrock",
                base_url=None,
                region="eu-west-1",
                auth_mode="aws_keys",
                model_id="eu.anthropic.claude-sonnet-5-5",
                reasoning_effort=None,
                max_output_tokens=8192,
                strict_tools=False,
                cache_points=False,
                extra_request_fields=extra,
                price_input_per_mtok=Decimal("3.000000"),
                price_cached_input_per_mtok=Decimal("0.300000"),
                price_output_per_mtok=Decimal("15.000000"),
            )
            saved = await model_providers.upsert(
                workspace_id, draft, secret="AKIA-test", actor_id=actor_id
            )
            assert saved.workspace_id == workspace_id
            assert saved.version == 1
            assert saved.has_secret is True
            assert saved.updated_by == actor_id
            assert saved.created_at is not None
            assert saved.updated_at is not None

            fetched = await model_providers.get(workspace_id)
            assert fetched is not None
            assert fetched.id == saved.id
            for name in (
                "kind",
                "preset",
                "base_url",
                "region",
                "auth_mode",
                "model_id",
                "reasoning_effort",
                "max_output_tokens",
                "strict_tools",
                "cache_points",
                "extra_request_fields",
                "price_input_per_mtok",
                "price_cached_input_per_mtok",
                "price_output_per_mtok",
            ):
                assert getattr(fetched, name) == getattr(draft, name), name
        finally:
            await _cleanup_workspaces(workspace_id)

    run_db(scenario())


def test_get_is_none_when_workspace_has_no_record() -> None:
    workspace_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed_workspace(workspace_id)
        try:
            assert await model_providers.get(workspace_id) is None
            assert await model_providers.decrypt_secret(workspace_id) is None
        finally:
            await _cleanup_workspaces(workspace_id)

    run_db(scenario())


def test_version_starts_at_one_and_bumps_on_every_update() -> None:
    workspace_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed_workspace(workspace_id)
        try:
            first = await model_providers.upsert(
                workspace_id, _draft(), secret="k", actor_id=None
            )
            second = await model_providers.upsert(
                workspace_id,
                _draft(model_id="openai/gpt-6.1-sol-mini"),
                secret=KEEP_SECRET,
                actor_id=None,
            )
            third = await model_providers.upsert(
                workspace_id, _draft(model_id="other"), secret=None, actor_id=None
            )
            assert [first.version, second.version, third.version] == [1, 2, 3]
            assert second.id == first.id
            assert second.created_at == first.created_at
            assert second.updated_at >= first.updated_at
            assert (await model_providers.get(workspace_id)).version == 3  # type: ignore[union-attr]
        finally:
            await _cleanup_workspaces(workspace_id)

    run_db(scenario())


def test_secret_is_encrypted_at_rest_and_decrypts_for_the_resolver() -> None:
    workspace_id = uuid.uuid4()
    plaintext = "sk-live-plaintext-1234"

    async def scenario() -> None:
        await _seed_workspace(workspace_id)
        try:
            saved = await model_providers.upsert(
                workspace_id, _draft(), secret=plaintext, actor_id=None
            )
            assert not hasattr(saved, "secret")
            assert saved.has_secret is True

            raw = await _raw_secret_ciphertext(workspace_id)
            assert raw is not None
            assert raw != plaintext.encode("utf-8")
            assert plaintext.encode("utf-8") not in raw

            assert await model_providers.decrypt_secret(workspace_id) == plaintext
        finally:
            await _cleanup_workspaces(workspace_id)

    run_db(scenario())


def test_keep_secret_leaves_it_and_none_clears_it() -> None:
    workspace_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed_workspace(workspace_id)
        try:
            await model_providers.upsert(
                workspace_id, _draft(), secret="kept-value", actor_id=None
            )
            before = await _raw_secret_ciphertext(workspace_id)

            kept = await model_providers.upsert(
                workspace_id,
                _draft(model_id="changed-model"),
                secret=KEEP_SECRET,
                actor_id=None,
            )
            assert kept.has_secret is True
            assert await _raw_secret_ciphertext(workspace_id) == before
            assert await model_providers.decrypt_secret(workspace_id) == "kept-value"

            cleared = await model_providers.upsert(
                workspace_id,
                _draft(model_id="changed-again"),
                secret=None,
                actor_id=None,
            )
            assert cleared.has_secret is False
            assert await _raw_secret_ciphertext(workspace_id) is None
            assert await model_providers.decrypt_secret(workspace_id) is None
        finally:
            await _cleanup_workspaces(workspace_id)

    run_db(scenario())


def test_another_workspace_cannot_read_or_touch_the_record() -> None:
    workspace_id, other_id = uuid.uuid4(), uuid.uuid4()

    async def scenario() -> None:
        await _seed_workspace(workspace_id)
        await _seed_workspace(other_id)
        try:
            await model_providers.upsert(
                workspace_id, _draft(), secret="owner-secret", actor_id=None
            )
            assert await model_providers.get(other_id) is None
            assert await model_providers.decrypt_secret(other_id) is None
            assert await model_providers.delete(other_id) is False
            assert await model_providers.get(workspace_id) is not None
        finally:
            await _cleanup_workspaces(workspace_id, other_id)

    run_db(scenario())


def test_delete_removes_the_record_and_reports_absence() -> None:
    workspace_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed_workspace(workspace_id)
        try:
            await model_providers.upsert(
                workspace_id, _draft(), secret="k", actor_id=None
            )
            assert await model_providers.delete(workspace_id) is True
            assert await model_providers.get(workspace_id) is None
            assert await model_providers.decrypt_secret(workspace_id) is None
            assert await model_providers.delete(workspace_id) is False
        finally:
            await _cleanup_workspaces(workspace_id)

    run_db(scenario())


def test_check_constraint_rejects_an_unknown_kind() -> None:
    workspace_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed_workspace(workspace_id)
        try:
            with pytest.raises(IntegrityError, match="ck_model_providers_kind"):
                await model_providers.upsert(
                    workspace_id,
                    _draft(kind="anthropic_direct"),
                    secret=None,
                    actor_id=None,
                )
            assert await model_providers.get(workspace_id) is None
        finally:
            await _cleanup_workspaces(workspace_id)

    run_db(scenario())
