"""Kept Answer recipe versioning — external-behavior tests against the DB.

Exercises `backend.storage.pins.create_pin` / `update_pin` / `revise_pin_recipe`
together with `backend.storage.kept_answer_versions.list_versions` /
`get_version`: a refresh must never mint a version, a recipe change always
does (once), and an archived Kept Answer refuses to change meaning.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable

import pytest
from sqlalchemy import text

from backend.shared.db import get_engine, metadata_session
from backend.storage.kept_answer_versions import get_version, list_versions
from backend.storage.pins import (
    KeptAnswerArchived,
    PinDraft,
    create_pin,
    get_pin,
    revise_pin_recipe,
    update_pin,
)


def run(awaitable: Awaitable[object]) -> object:
    async def runner() -> object:
        get_engine.cache_clear()
        try:
            return await awaitable
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    return asyncio.run(runner())


# ---------------------------------------------------------------------------
# Seed helpers (mirrors backend/storage/tests/test_pins.py)
# ---------------------------------------------------------------------------


async def _seed_workspace(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Kept Answers', 'kept-answers', 'internal')"
            ),
            {"id": workspace_id},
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
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    dataset_id: uuid.UUID,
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


async def _cleanup(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        # kept_answer_versions cascades from pins; pins from datasets/connections.
        await session.execute(
            text("DELETE FROM pins WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM datasets WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM connections WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.commit()


async def _mark_verified(pin_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("UPDATE pins SET verification_status = 'verified' WHERE id = :id"),
            {"id": pin_id},
        )
        await session.commit()


async def _archive(pin_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("UPDATE pins SET archived_at = CURRENT_TIMESTAMP WHERE id = :id"),
            {"id": pin_id},
        )
        await session.commit()


def _draft(dataset_id: uuid.UUID, **overrides: object) -> PinDraft:
    defaults: dict[str, object] = {
        "dataset_id": dataset_id,
        "conversation_id": None,
        "turn_id": None,
        "title": "Revenue by day",
        "original_question": "How much revenue per day?",
        "sql": "SELECT day, SUM(total) AS revenue FROM orders GROUP BY 1",
        "widget_spec": {"widget": "time_trend", "version": 1},
        "prose": "Revenue by day.",
        "widget_catalog_version": "v1",
        "skill_version": "analytics-viz/v1",
        "time_reference_mode": "as_written",
        "created_by": None,
        "semantic_layer_version": "sl-v1",
    }
    defaults.update(overrides)
    return PinDraft(**defaults)  # type: ignore[arg-type]


# A different SQL from `_draft`'s — used wherever a test needs a meaning
# change without caring which field carries it.
_REGENERATED_SQL = (
    "SELECT day, SUM(total) AS revenue FROM orders WHERE total > 0 GROUP BY 1"
)


async def _setup(
    workspace_id: uuid.UUID, connection_id: uuid.UUID, dataset_id: uuid.UUID
) -> None:
    await _seed_workspace(workspace_id)
    await _seed_connection(workspace_id, connection_id)
    await _seed_dataset(workspace_id, connection_id, dataset_id)


# ---------------------------------------------------------------------------
# create_pin writes version 1 in the same transaction
# ---------------------------------------------------------------------------


def test_create_pin_leaves_current_version_id_pointing_at_version_1() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _setup(workspace_id, connection_id, dataset_id)

        try:
            pin = await create_pin(workspace_id, _draft(dataset_id))

            assert pin.current_version_id is not None

            version = await get_version(workspace_id, pin.current_version_id)
            assert version is not None
            assert version.pin_id == pin.id
            assert version.version == 1
            assert version.change_reason == "created"
            assert version.changed_fields == []
            assert version.sql == pin.sql

            versions = await list_versions(workspace_id, pin.id)
            assert [v.id for v in versions] == [pin.current_version_id]
        finally:
            await _cleanup(workspace_id)

    run(scenario())


# ---------------------------------------------------------------------------
# update_pin (the refresh shape) never mints a version
# ---------------------------------------------------------------------------


def test_a_refresh_does_not_create_a_new_version() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _setup(workspace_id, connection_id, dataset_id)

        try:
            pin = await create_pin(workspace_id, _draft(dataset_id))
            original_version_id = pin.current_version_id

            # Shaped exactly like backend/pin_refresh/engine.py's successful
            # refresh call: a rewritten widget_spec plus fresh rows.
            refreshed = await update_pin(
                workspace_id,
                pin.id,
                widget_spec={"widget": "time_trend", "version": 1, "rows": 2},
                last_result_rows=[{"day": "2026-05-01", "revenue": 100}],
            )

            assert refreshed is not None
            assert refreshed.current_version_id == original_version_id
            assert refreshed.last_result_version_id == original_version_id

            versions = await list_versions(workspace_id, pin.id)
            assert len(versions) == 1
        finally:
            await _cleanup(workspace_id)

    run(scenario())


@pytest.mark.parametrize("rows", [[], None], ids=["empty", "none"])
def test_update_pin_stamps_last_result_version_id_even_for_empty_or_cleared_rows(
    rows: list[dict[str, object]] | None,
) -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _setup(workspace_id, connection_id, dataset_id)

        try:
            pin = await create_pin(workspace_id, _draft(dataset_id))

            updated = await update_pin(workspace_id, pin.id, last_result_rows=rows)

            assert updated is not None
            assert updated.last_result_rows == rows
            assert updated.last_result_version_id == pin.current_version_id
        finally:
            await _cleanup(workspace_id)

    run(scenario())


def test_update_pin_without_rows_leaves_last_result_version_id_alone() -> None:
    """A title-only edit is not a refresh and must not claim to attribute one."""

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _setup(workspace_id, connection_id, dataset_id)

        try:
            pin = await create_pin(workspace_id, _draft(dataset_id))
            updated = await update_pin(workspace_id, pin.id, title="Renamed")

            assert updated is not None
            assert updated.title == "Renamed"
            assert updated.last_result_version_id is None
        finally:
            await _cleanup(workspace_id)

    run(scenario())


# ---------------------------------------------------------------------------
# revise_pin_recipe (the regenerate shape) mints a version on a meaning change
# ---------------------------------------------------------------------------


def test_a_regenerate_creates_version_2_and_clears_cached_result() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _setup(workspace_id, connection_id, dataset_id)

        try:
            pin = await create_pin(workspace_id, _draft(dataset_id))
            await update_pin(
                workspace_id,
                pin.id,
                last_result_rows=[{"day": "2026-05-01", "revenue": 100}],
                last_refreshed_at=None,
            )

            result = await revise_pin_recipe(
                workspace_id,
                pin.id,
                change_reason="regenerated",
                changed_by=None,
                sql=_REGENERATED_SQL,
            )

            assert result is not None
            revised_pin, version = result
            assert version is not None
            assert version.version == 2
            assert version.change_reason == "regenerated"
            assert "sql" in version.changed_fields

            assert revised_pin.current_version_id == version.id
            assert revised_pin.current_version_id != pin.current_version_id
            # A result computed under the old meaning must never be shown as
            # the new meaning's answer.
            assert revised_pin.last_result_rows is None
            assert revised_pin.last_result_version_id is None
            assert revised_pin.last_refresh_error is None
            assert revised_pin.consecutive_failures == 0

            versions = await list_versions(workspace_id, pin.id)
            assert [v.version for v in versions] == [2, 1]  # newest first
        finally:
            await _cleanup(workspace_id)

    run(scenario())


def test_revise_with_the_same_meaning_twice_creates_no_second_version() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _setup(workspace_id, connection_id, dataset_id)

        try:
            pin = await create_pin(workspace_id, _draft(dataset_id))

            first = await revise_pin_recipe(
                workspace_id,
                pin.id,
                change_reason="regenerated",
                changed_by=None,
                sql=_REGENERATED_SQL,
            )
            assert first is not None
            _, first_version = first
            assert first_version is not None
            assert first_version.version == 2

            second = await revise_pin_recipe(
                workspace_id,
                pin.id,
                change_reason="regenerated",
                changed_by=None,
                sql=_REGENERATED_SQL,
            )
            assert second is not None
            second_pin, second_version = second
            assert second_version is None
            assert second_pin.current_version_id == first_version.id

            versions = await list_versions(workspace_id, pin.id)
            assert len(versions) == 2
        finally:
            await _cleanup(workspace_id)

    run(scenario())


def test_revise_pin_recipe_with_only_a_widget_spec_change_creates_no_version() -> None:
    """`widget_spec` is not part of a recipe's meaning — see recipe.py."""

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _setup(workspace_id, connection_id, dataset_id)

        try:
            pin = await create_pin(workspace_id, _draft(dataset_id))

            result = await revise_pin_recipe(
                workspace_id,
                pin.id,
                change_reason="edited",
                changed_by=None,
                widget_spec={"widget": "single_number", "version": 1},
            )

            assert result is not None
            revised_pin, version = result
            assert version is None
            assert revised_pin.current_version_id == pin.current_version_id
            assert revised_pin.widget_spec == {"widget": "single_number", "version": 1}

            versions = await list_versions(workspace_id, pin.id)
            assert len(versions) == 1
        finally:
            await _cleanup(workspace_id)

    run(scenario())


# ---------------------------------------------------------------------------
# Verification status
# ---------------------------------------------------------------------------


def test_a_verified_pin_whose_recipe_changes_becomes_needs_reverification() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _setup(workspace_id, connection_id, dataset_id)

        try:
            pin = await create_pin(workspace_id, _draft(dataset_id))
            await _mark_verified(pin.id)
            verified = await get_pin(workspace_id, pin.id)
            assert verified is not None
            assert verified.verification_status == "verified"

            result = await revise_pin_recipe(
                workspace_id,
                pin.id,
                change_reason="regenerated",
                changed_by=None,
                sql=_REGENERATED_SQL,
            )

            assert result is not None
            revised_pin, version = result
            assert version is not None
            assert revised_pin.verification_status == "needs_reverification"
        finally:
            await _cleanup(workspace_id)

    run(scenario())


def test_a_meaning_preserving_revise_does_not_disturb_verification_status() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _setup(workspace_id, connection_id, dataset_id)

        try:
            pin = await create_pin(workspace_id, _draft(dataset_id))
            await _mark_verified(pin.id)

            result = await revise_pin_recipe(
                workspace_id,
                pin.id,
                change_reason="edited",
                changed_by=None,
                title="A better title",
            )

            assert result is not None
            revised_pin, version = result
            assert version is None
            assert revised_pin.verification_status == "verified"
        finally:
            await _cleanup(workspace_id)

    run(scenario())


# ---------------------------------------------------------------------------
# Archived Kept Answers refuse a recipe change
# ---------------------------------------------------------------------------


def test_revise_pin_recipe_on_an_archived_pin_raises_kept_answer_archived() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _setup(workspace_id, connection_id, dataset_id)

        try:
            pin = await create_pin(workspace_id, _draft(dataset_id))
            await _archive(pin.id)

            with pytest.raises(KeptAnswerArchived):
                await revise_pin_recipe(
                    workspace_id,
                    pin.id,
                    change_reason="regenerated",
                    changed_by=None,
                    sql="SELECT 1",
                )

            # Nothing was written: still exactly one version, and the recipe
            # is untouched.
            versions = await list_versions(workspace_id, pin.id)
            assert len(versions) == 1

            unchanged = await get_pin(workspace_id, pin.id)
            assert unchanged is not None
            assert unchanged.sql == pin.sql
        finally:
            await _cleanup(workspace_id)

    run(scenario())


def test_revise_pin_recipe_returns_none_for_a_missing_pin() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        await _seed_workspace(workspace_id)

        try:
            result = await revise_pin_recipe(
                workspace_id,
                uuid.uuid4(),
                change_reason="regenerated",
                changed_by=None,
                sql="SELECT 1",
            )
            assert result is None
        finally:
            await _cleanup(workspace_id)

    run(scenario())
