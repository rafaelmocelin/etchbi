from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable
from unittest.mock import patch

from backend.kept_answers import verification
from backend.kept_answers.verification import (
    VERIFICATION_NEEDS_REVERIFICATION,
    VERIFICATION_NONE,
    VERIFICATION_VERIFIED,
    VerificationRefused,
    effective_verification_status,
    mark_needs_reverification_for_dataset,
    promote,
    review_for_promotion,
    revoke,
)
from backend.shared.db import get_engine, metadata_session
from backend.shared.errors import PinNotFoundError
from backend.storage.datasets import build_semantic_layer_etag
from backend.storage.datasets import get as get_dataset
from backend.storage.pins import PinDraft, create_pin, get_pin, revise_pin_recipe
from sqlalchemy import text


def run[T](coro: Awaitable[T]) -> T:
    async def runner() -> T:
        get_engine.cache_clear()
        try:
            return await coro
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    return asyncio.run(runner())


# ---------------------------------------------------------------------------
# Seed helpers
# ---------------------------------------------------------------------------


async def _seed_workspace(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Verification', 'verification', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.commit()


async def _seed_user(user_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Steward', 'x')"
            ),
            {"id": user_id, "email": f"{user_id}@example.com"},
        )
        await session.commit()


async def _seed_connection(workspace_id: uuid.UUID, connection_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO connections (
                    id, workspace_id, name, host, port,
                    database_name, username,
                    password_ciphertext, password_nonce, password_key_version
                ) VALUES (
                    :id, :workspace_id, 'Warehouse', 'warehouse.internal', 5432,
                    'analytics', 'readonly',
                    :ciphertext, :nonce, 'v1'
                )
                """
            ),
            {
                "id": connection_id,
                "workspace_id": workspace_id,
                "ciphertext": b"ciphertext",
                "nonce": b"nonce",
            },
        )
        await session.commit()


async def _seed_dataset(
    workspace_id: uuid.UUID, connection_id: uuid.UUID, dataset_id: uuid.UUID
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO datasets (
                    id, workspace_id, connection_id, schema_name, table_name, kind
                ) VALUES (
                    :id, :workspace_id, :connection_id, 'sales', 'orders', 'table'
                )
                """
            ),
            {
                "id": dataset_id,
                "workspace_id": workspace_id,
                "connection_id": connection_id,
            },
        )
        await session.commit()


async def _change_semantic_layer(dataset_id: uuid.UUID) -> None:
    """Move the Dataset's meaning without touching any Kept Answer -- the
    drift a hookless reader still has to notice."""
    async with metadata_session() as session:
        await session.execute(
            text(
                "UPDATE datasets SET semantic_layer = '{\"changed\": true}'::jsonb"
                " WHERE id = :id"
            ),
            {"id": dataset_id},
        )
        await session.commit()


async def _cleanup(workspace_id: uuid.UUID, user_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM pins WHERE workspace_id = :ws"), {"ws": workspace_id}
        )
        await session.execute(
            text("DELETE FROM datasets WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM connections WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :ws"), {"ws": workspace_id}
        )
        await session.execute(text("DELETE FROM users WHERE id = :id"), {"id": user_id})
        await session.commit()


def _draft(
    dataset_id: uuid.UUID, *, semantic_layer_version: str | None, **overrides: object
) -> PinDraft:
    defaults: dict[str, object] = {
        "dataset_id": dataset_id,
        "conversation_id": None,
        "turn_id": None,
        "title": "Total revenue",
        "original_question": "What is total revenue?",
        "sql": "SELECT sum(revenue) AS revenue FROM orders",
        "widget_spec": {"widget": "single_number", "version": 1},
        "prose": "Total revenue is $100.",
        "widget_catalog_version": "v1",
        "skill_version": "answer/v1",
        "created_by": None,
        "semantic_layer_version": semantic_layer_version,
    }
    defaults.update(overrides)
    return PinDraft(**defaults)  # type: ignore[arg-type]


async def _current_etag(workspace_id: uuid.UUID, dataset_id: uuid.UUID) -> str:
    dataset = await get_dataset(workspace_id, dataset_id)
    assert dataset is not None
    return build_semantic_layer_etag(
        schema_version=dataset.schema_version, semantic_layer=dataset.semantic_layer
    )


# ---------------------------------------------------------------------------
# Drift: effective status never depends on reconciliation having run
# ---------------------------------------------------------------------------


def test_a_verified_answer_needs_reverification_after_the_semantic_layer_moves() -> (
    None
):
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        user_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_user(user_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        try:
            etag_before = await _current_etag(workspace_id, dataset_id)
            pin = await create_pin(
                workspace_id, _draft(dataset_id, semantic_layer_version=etag_before)
            )
            promoted = await promote(
                workspace_id,
                pin.id,
                user_id=user_id,
                accepted_paraphrases=["Revenue this month?"],
            )
            assert promoted.verification_status == VERIFICATION_VERIFIED

            await _change_semantic_layer(dataset_id)
            etag_after = await _current_etag(workspace_id, dataset_id)
            assert etag_after != etag_before

            # No reconciliation call anywhere in this scenario -- the stored
            # column is untouched, but the effective status has already moved.
            reloaded = await get_pin(workspace_id, pin.id)
            assert reloaded is not None
            assert reloaded.verification_status == VERIFICATION_VERIFIED

            assert (
                effective_verification_status(
                    reloaded, current_semantic_layer_version=etag_after
                )
                == VERIFICATION_NEEDS_REVERIFICATION
            )
            # Purely derived from the two fields it compares: against the
            # version it was actually verified under, it still reads verified.
            assert (
                effective_verification_status(
                    reloaded, current_semantic_layer_version=etag_before
                )
                == VERIFICATION_VERIFIED
            )
        finally:
            await _cleanup(workspace_id, user_id)

    run(scenario())


def test_concurrent_recipe_revision_cannot_be_overwritten_by_promotion() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        user_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_user(user_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        try:
            etag = await _current_etag(workspace_id, dataset_id)
            pin = await create_pin(
                workspace_id, _draft(dataset_id, semantic_layer_version=etag)
            )
            entered_locked_review = asyncio.Event()
            finish_locked_review = asyncio.Event()
            original_get_version = verification.get_version_in_session

            async def paused_get_version(*args: object, **kwargs: object):
                entered_locked_review.set()
                await finish_locked_review.wait()
                return await original_get_version(*args, **kwargs)  # type: ignore[arg-type]

            with patch.object(
                verification,
                "get_version_in_session",
                side_effect=paused_get_version,
            ):
                promotion = asyncio.create_task(
                    promote(
                        workspace_id,
                        pin.id,
                        user_id=user_id,
                        accepted_paraphrases=[],
                    )
                )
                await entered_locked_review.wait()
                revision = asyncio.create_task(
                    revise_pin_recipe(
                        workspace_id,
                        pin.id,
                        change_reason="correct aggregate",
                        changed_by=user_id,
                        sql=(
                            "SELECT sum(revenue) FILTER (WHERE revenue > 0) "
                            "AS revenue FROM orders"
                        ),
                    )
                )
                await asyncio.sleep(0.05)
                assert not revision.done()
                finish_locked_review.set()
                await promotion
                await revision

            final = await get_pin(workspace_id, pin.id)
            assert final is not None
            assert final.current_version_id != final.verified_version_id
            assert final.verification_status == VERIFICATION_NEEDS_REVERIFICATION
            assert (
                effective_verification_status(
                    final, current_semantic_layer_version=etag
                )
                == VERIFICATION_NEEDS_REVERIFICATION
            )
        finally:
            await _cleanup(workspace_id, user_id)

    run(scenario())


def test_mark_needs_reverification_for_dataset_reconciles_the_stored_column() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        user_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_user(user_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        try:
            etag_before = await _current_etag(workspace_id, dataset_id)
            pin = await create_pin(
                workspace_id, _draft(dataset_id, semantic_layer_version=etag_before)
            )
            await promote(
                workspace_id, pin.id, user_id=user_id, accepted_paraphrases=[]
            )

            await _change_semantic_layer(dataset_id)
            etag_after = await _current_etag(workspace_id, dataset_id)

            changed = await mark_needs_reverification_for_dataset(
                workspace_id, dataset_id, current_semantic_layer_version=etag_after
            )
            assert changed == 1

            reloaded = await get_pin(workspace_id, pin.id)
            assert reloaded is not None
            assert reloaded.verification_status == VERIFICATION_NEEDS_REVERIFICATION
        finally:
            await _cleanup(workspace_id, user_id)

    run(scenario())


# ---------------------------------------------------------------------------
# promote refusals
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# revoke
# ---------------------------------------------------------------------------


def test_revoke_returns_a_verified_answer_to_none() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        user_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_user(user_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        try:
            etag = await _current_etag(workspace_id, dataset_id)
            pin = await create_pin(
                workspace_id, _draft(dataset_id, semantic_layer_version=etag)
            )
            promoted = await promote(
                workspace_id,
                pin.id,
                user_id=user_id,
                accepted_paraphrases=["Revenue?"],
            )
            assert promoted.verification_status == VERIFICATION_VERIFIED

            revoked = await revoke(workspace_id, pin.id, user_id=user_id)

            assert revoked.verification_status == VERIFICATION_NONE
            assert revoked.verified_version_id is None
            assert revoked.verified_at is None
            assert revoked.verified_by is None
            assert revoked.verified_semantic_layer_version is None
        finally:
            await _cleanup(workspace_id, user_id)

    run(scenario())


def test_revoke_raises_for_an_unknown_pin() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        try:
            await revoke(workspace_id, uuid.uuid4(), user_id=uuid.uuid4())
            raise AssertionError("revoke should have raised")
        except PinNotFoundError:
            pass

    run(scenario())


# ---------------------------------------------------------------------------
# Nothing but `promote` ever sets `'verified'`
# ---------------------------------------------------------------------------


def test_nothing_sets_verification_status_to_verified_except_promote() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        user_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_user(user_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        try:
            etag = await _current_etag(workspace_id, dataset_id)
            pin = await create_pin(
                workspace_id,
                _draft(dataset_id, semantic_layer_version="a-stale-version"),
            )
            fresh = await get_pin(workspace_id, pin.id)
            assert fresh is not None
            assert fresh.verification_status == VERIFICATION_NONE

            # Revoking a never-promoted answer is a no-op, not a promotion.
            after_revoke = await revoke(workspace_id, pin.id, user_id=user_id)
            assert after_revoke.verification_status == VERIFICATION_NONE

            # A refused promotion (stale semantic version) leaves no trace of
            # 'verified'.
            try:
                await promote(
                    workspace_id, pin.id, user_id=user_id, accepted_paraphrases=[]
                )
                raise AssertionError("promote should have refused")
            except VerificationRefused:
                pass
            after_refusal = await get_pin(workspace_id, pin.id)
            assert after_refusal is not None
            assert after_refusal.verification_status == VERIFICATION_NONE

            # Only a fixed, promotable pin actually flips the status, and only
            # `promote` does it.
            fixable = await create_pin(
                workspace_id, _draft(dataset_id, semantic_layer_version=etag)
            )
            promoted = await promote(
                workspace_id, fixable.id, user_id=user_id, accepted_paraphrases=[]
            )
            assert promoted.verification_status == VERIFICATION_VERIFIED
        finally:
            await _cleanup(workspace_id, user_id)

    run(scenario())


# ---------------------------------------------------------------------------
# review_for_promotion
# ---------------------------------------------------------------------------


def test_review_for_promotion_reports_no_blocking_reasons_for_a_promotable_answer() -> (
    None
):
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        user_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_user(user_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        try:
            etag = await _current_etag(workspace_id, dataset_id)
            pin = await create_pin(
                workspace_id, _draft(dataset_id, semantic_layer_version=etag)
            )

            review = await review_for_promotion(workspace_id, pin.id)

            assert review.blocking_reasons == ()
            assert review.pin_id == pin.id
            assert review.version == 1
            assert review.semantic_version_matches is True
            assert review.current_semantic_layer_version == etag
            assert review.sql == pin.sql
            assert review.question == pin.original_question
        finally:
            await _cleanup(workspace_id, user_id)

    run(scenario())


def test_review_for_promotion_raises_for_an_unknown_pin() -> None:
    async def scenario() -> None:
        try:
            await review_for_promotion(uuid.uuid4(), uuid.uuid4())
            raise AssertionError("review_for_promotion should have raised")
        except PinNotFoundError:
            pass

    run(scenario())
