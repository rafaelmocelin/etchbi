from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import text

from backend.shared.db import get_engine, metadata_session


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
# Seed helpers
# ---------------------------------------------------------------------------


async def _seed_workspace(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Pins', 'pins', 'internal')"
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
    *,
    table_name: str = "orders",
) -> None:
    """``table_name`` is overridable because a workspace can hold only one
    dataset per (schema, table) — tests that seed several need distinct names.
    """
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO datasets (
                    id, workspace_id, connection_id, schema_name, table_name, kind
                ) VALUES (
                    :id, :workspace_id, :connection_id, 'sales', :table_name, 'table'
                )
                """
            ),
            {
                "id": dataset_id,
                "workspace_id": workspace_id,
                "connection_id": connection_id,
                "table_name": table_name,
            },
        )
        await session.commit()


async def _cleanup(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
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


def _draft(dataset_id: uuid.UUID, **overrides: object) -> object:
    from backend.storage.pins import PinDraft

    defaults: dict[str, object] = {
        "dataset_id": dataset_id,
        "conversation_id": None,
        "turn_id": None,
        "title": "Top customers by revenue",
        "original_question": "Who are the top customers?",
        "sql": (
            "SELECT customer_id, SUM(total) AS revenue FROM orders "
            "GROUP BY 1 ORDER BY 2 DESC LIMIT 10"
        ),
        "widget_spec": {"widget": "ranked_breakdown", "version": 1},
        "prose": "The top 10 customers account for 40% of revenue.",
        "widget_catalog_version": "v1",
        "skill_version": "analytics-viz/v1",
        "time_reference_mode": "rolling",
        "created_by": None,
    }
    defaults.update(overrides)
    return PinDraft(**defaults)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Slice 1: create_pin round-trips all fields
# ---------------------------------------------------------------------------


def test_create_pin_round_trips_all_fields() -> None:
    from backend.storage.pins import PinDraft, create_pin

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        try:
            draft = PinDraft(
                dataset_id=dataset_id,
                conversation_id=None,
                turn_id=None,
                title="Top customers by revenue",
                original_question="Who are the top customers?",
                sql=(
                    "SELECT customer_id, SUM(total) AS revenue FROM orders "
                    "GROUP BY 1 ORDER BY 2 DESC LIMIT 10"
                ),
                widget_spec={"widget": "ranked_breakdown", "version": 1},
                prose="The top 10 customers account for 40% of revenue.",
                widget_catalog_version="v1",
                skill_version="analytics-viz/v1",
                time_reference_mode="rolling",
                created_by=None,
            )
            pin = await create_pin(workspace_id, draft)

            assert pin.workspace_id == workspace_id
            assert pin.dataset_id == dataset_id
            assert pin.conversation_id is None
            assert pin.turn_id is None
            assert pin.title == "Top customers by revenue"
            assert pin.original_question == "Who are the top customers?"
            assert "SELECT customer_id" in pin.sql
            assert pin.widget_spec["widget"] == "ranked_breakdown"
            assert pin.prose == "The top 10 customers account for 40% of revenue."
            assert pin.widget_catalog_version == "v1"
            assert pin.skill_version == "analytics-viz/v1"
            assert pin.time_reference_mode == "rolling"
            assert pin.last_refreshed_at is None
            assert pin.last_refresh_started_at is None
            assert pin.last_result_rows is None
            assert pin.last_refresh_error is None
            assert pin.consecutive_failures == 0
            assert pin.refresh_paused is False
            assert pin.soft_deleted_at is None
            assert pin.created_by is None
            assert isinstance(pin.created_at, datetime)
        finally:
            await _cleanup(workspace_id)

    run(scenario())


# ---------------------------------------------------------------------------
# Slice 2: get_pin with workspace scoping
# ---------------------------------------------------------------------------


def test_get_pin_returns_none_for_wrong_workspace() -> None:
    from backend.storage.pins import create_pin, get_pin

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        other_workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_workspace(other_workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        try:
            pin = await create_pin(workspace_id, _draft(dataset_id))  # type: ignore[arg-type]

            found = await get_pin(workspace_id, pin.id)
            wrong = await get_pin(other_workspace_id, pin.id)

            assert found is not None
            assert found.id == pin.id
            assert wrong is None
        finally:
            await _cleanup(workspace_id)
            await _cleanup(other_workspace_id)

    run(scenario())


# ---------------------------------------------------------------------------
# Slice 3: list_pins_for_dataset excludes soft-deleted by default
# ---------------------------------------------------------------------------


def test_list_pins_for_dataset_excludes_soft_deleted_by_default() -> None:
    from backend.storage.pins import create_pin, list_pins_for_dataset, soft_delete_pin

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        try:
            pin_a = await create_pin(workspace_id, _draft(dataset_id, title="Pin A"))  # type: ignore[arg-type]
            pin_b = await create_pin(workspace_id, _draft(dataset_id, title="Pin B"))  # type: ignore[arg-type]
            await soft_delete_pin(workspace_id, pin_b.id)

            visible = await list_pins_for_dataset(workspace_id, dataset_id)
            all_pins = await list_pins_for_dataset(
                workspace_id, dataset_id, include_deleted=True
            )

            assert [p.id for p in visible] == [pin_a.id]
            assert {p.id for p in all_pins} == {pin_a.id, pin_b.id}
        finally:
            await _cleanup(workspace_id)

    run(scenario())


# ---------------------------------------------------------------------------
# Slice 4a: update_pin updates editable fields and clears nullable refresh state
# ---------------------------------------------------------------------------


def test_update_pin_updates_time_reference_mode_and_clears_refresh_error() -> None:
    from backend.storage.pins import create_pin, update_pin

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        try:
            pin = await create_pin(workspace_id, _draft(dataset_id))  # type: ignore[arg-type]
            failed = await update_pin(
                workspace_id,
                pin.id,
                last_refresh_error="statement timed out",
                consecutive_failures=1,
                refresh_paused=True,
            )
            assert failed is not None
            assert failed.last_refresh_error == "statement timed out"
            assert failed.consecutive_failures == 1
            assert failed.refresh_paused is True

            refreshed_at = datetime(2026, 5, 18, 12, 0, 0, tzinfo=UTC)
            updated = await update_pin(
                workspace_id,
                pin.id,
                title="Updated title",
                time_reference_mode="fixed",
                last_refreshed_at=refreshed_at,
                last_refresh_started_at=None,
                last_result_rows=[{"revenue": 100}],
                last_refresh_error=None,
                consecutive_failures=0,
                refresh_paused=False,
            )

            assert updated is not None
            assert updated.title == "Updated title"
            assert updated.time_reference_mode == "fixed"
            assert updated.last_refreshed_at == refreshed_at
            assert updated.last_refresh_started_at is None
            assert updated.last_result_rows == [{"revenue": 100}]
            assert updated.last_refresh_error is None
            assert updated.consecutive_failures == 0
            assert updated.refresh_paused is False
        finally:
            await _cleanup(workspace_id)

    run(scenario())


# ---------------------------------------------------------------------------
# Slice 4b: soft_delete_pin hides pin from default reads
# ---------------------------------------------------------------------------


def test_soft_delete_pin_hides_from_default_reads() -> None:
    from backend.storage.pins import create_pin, get_pin, soft_delete_pin

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        try:
            pin = await create_pin(workspace_id, _draft(dataset_id))  # type: ignore[arg-type]

            deleted = await soft_delete_pin(workspace_id, pin.id)
            assert deleted is True

            # get_pin with default exclude-deleted behaviour returns None
            assert await get_pin(workspace_id, pin.id) is None

            # idempotent — second delete returns False
            assert await soft_delete_pin(workspace_id, pin.id) is False
        finally:
            await _cleanup(workspace_id)

    run(scenario())


# ---------------------------------------------------------------------------
# Slice 5a: restore_pin within 30 days
# ---------------------------------------------------------------------------


def test_restore_pin_within_30_days() -> None:
    from backend.storage.pins import create_pin, get_pin, restore_pin, soft_delete_pin

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        deleted_at = datetime(2026, 5, 1, tzinfo=UTC)
        restore_now = deleted_at + timedelta(days=29)
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        try:
            pin = await create_pin(workspace_id, _draft(dataset_id))  # type: ignore[arg-type]
            await soft_delete_pin(workspace_id, pin.id, deleted_at=deleted_at)

            result = await restore_pin(workspace_id, pin.id, now=restore_now)

            assert result == "restored"
            assert await get_pin(workspace_id, pin.id) is not None
        finally:
            await _cleanup(workspace_id)

    run(scenario())


# ---------------------------------------------------------------------------
# Slice 5b: restore_pin expired after 30 days
# ---------------------------------------------------------------------------


def test_restore_pin_expired_after_30_days() -> None:
    from backend.storage.pins import create_pin, restore_pin, soft_delete_pin

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        deleted_at = datetime(2026, 4, 1, tzinfo=UTC)
        restore_now = deleted_at + timedelta(days=31)
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        try:
            pin = await create_pin(workspace_id, _draft(dataset_id))  # type: ignore[arg-type]
            await soft_delete_pin(workspace_id, pin.id, deleted_at=deleted_at)

            result = await restore_pin(workspace_id, pin.id, now=restore_now)
            assert result == "expired"
        finally:
            await _cleanup(workspace_id)

    run(scenario())


# ---------------------------------------------------------------------------
# Slice 5c: update_pin persists Decimal / datetime rows without serialization error
# ---------------------------------------------------------------------------


def test_a_dropped_comparison_keeps_its_explanation_across_updates() -> None:
    """`_UNSET` keeps the note; passing `None` is the explicit clear.

    A reader who pinned an answer partly for its delta is owed a reason when
    the delta is not there. That reason must survive an unrelated update — a
    retitle should not quietly turn "the comparison was not saved" into a
    tile that looks like it never had one.
    """
    from backend.storage.pins import create_pin, get_pin, update_pin

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)
        try:
            reason = "No saved query reproduces the delta that was shown."
            pin = await create_pin(
                workspace_id,
                _draft(dataset_id, comparison_unavailable_reason=reason),  # type: ignore[arg-type]
            )
            assert pin.comparison_unavailable_reason == reason

            kept = await update_pin(workspace_id, pin.id, title="Note must stay")
            assert kept is not None
            assert kept.title == "Note must stay"
            assert kept.comparison_unavailable_reason == reason

            cleared = await update_pin(
                workspace_id, pin.id, comparison_unavailable_reason=None
            )
            assert cleared is not None
            assert cleared.comparison_unavailable_reason is None

            fetched = await get_pin(workspace_id, pin.id)
            assert fetched is not None
            assert fetched.comparison_unavailable_reason is None
        finally:
            await _cleanup(workspace_id)

    run(scenario())


def test_update_pin_decimal_datetime_rows_persist_without_error() -> None:
    from backend.storage.pins import create_pin, get_pin, update_pin

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        try:
            pin = await create_pin(workspace_id, _draft(dataset_id))  # type: ignore[arg-type]

            rows: list[dict[str, object]] = [
                {
                    "revenue": Decimal("1234.56"),
                    "ordered_at": datetime(2024, 3, 15, 9, 30, 0, tzinfo=UTC),
                    "label": "Q1",
                },
            ]
            updated = await update_pin(workspace_id, pin.id, last_result_rows=rows)

            assert updated is not None
            assert updated.last_result_rows is not None
            assert len(updated.last_result_rows) == 1

            row = updated.last_result_rows[0]
            assert not isinstance(row["revenue"], Decimal), "revenue must be JSON-safe"
            assert not isinstance(row["ordered_at"], datetime), (
                "ordered_at must be JSON-safe"
            )
            assert row["label"] == "Q1"

            # Round-trip: fetching again should also return safe primitives
            fetched = await get_pin(workspace_id, pin.id)
            assert fetched is not None
            assert fetched.last_result_rows is not None
            assert not isinstance(fetched.last_result_rows[0]["revenue"], Decimal)
        finally:
            await _cleanup(workspace_id)

    run(scenario())


# ---------------------------------------------------------------------------
# Slice 5d: list_stale_pins — stale vs current vs soft-deleted vs admin_only
# ---------------------------------------------------------------------------


def test_list_stale_pins_returns_only_non_deleted_non_admin_stale_pins() -> None:
    from backend.storage.pins import (
        PinDraft,
        create_pin,
        list_stale_pins,
        soft_delete_pin,
    )

    CURRENT = "analytics-viz/v2"

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        try:
            # stale and alive — should appear
            stale_pin = await create_pin(
                workspace_id,
                PinDraft(
                    dataset_id=dataset_id,
                    conversation_id=None,
                    turn_id=None,
                    title="Stale pin",
                    original_question="How much revenue?",
                    sql="SELECT SUM(total) FROM orders",
                    widget_spec={"widget": "single_number", "version": 1},
                    prose=None,
                    widget_catalog_version="v1",
                    skill_version="analytics-viz/v1",
                    time_reference_mode="rolling",
                    created_by=None,
                ),
            )

            # current skill version — should NOT appear
            await create_pin(
                workspace_id,
                PinDraft(
                    dataset_id=dataset_id,
                    conversation_id=None,
                    turn_id=None,
                    title="Current pin",
                    original_question="Current?",
                    sql="SELECT SUM(total) FROM orders",
                    widget_spec={"widget": "single_number", "version": 1},
                    prose=None,
                    widget_catalog_version="v1",
                    skill_version=CURRENT,
                    time_reference_mode="rolling",
                    created_by=None,
                ),
            )

            # stale but soft-deleted — should NOT appear
            deleted_pin = await create_pin(
                workspace_id,
                PinDraft(
                    dataset_id=dataset_id,
                    conversation_id=None,
                    turn_id=None,
                    title="Deleted stale pin",
                    original_question="Deleted?",
                    sql="SELECT SUM(total) FROM orders",
                    widget_spec={"widget": "single_number", "version": 1},
                    prose=None,
                    widget_catalog_version="v1",
                    skill_version="analytics-viz/v1",
                    time_reference_mode="rolling",
                    created_by=None,
                ),
            )
            await soft_delete_pin(workspace_id, deleted_pin.id)

            stale = await list_stale_pins(workspace_id, CURRENT)

            assert len(stale) == 1
            assert stale[0].id == stale_pin.id
            assert stale[0].dataset_name == "orders"
            assert stale[0].skill_version == "analytics-viz/v1"
        finally:
            await _cleanup(workspace_id)

    run(scenario())


# ---------------------------------------------------------------------------
# Slice 6: get_pins_due_for_refresh excludes paused / deleted / recently-refreshed
# ---------------------------------------------------------------------------


def test_get_pins_due_for_refresh_excludes_paused_deleted_recently_refreshed() -> None:
    from backend.storage.pins import (
        create_pin,
        get_pins_due_for_refresh,
        soft_delete_pin,
        update_pin,
    )

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        now = datetime(2026, 5, 18, 12, 0, 0, tzinfo=UTC)
        one_hour_ago = now - timedelta(hours=1)
        two_hours_ago = now - timedelta(hours=2)
        refresh_before = now - timedelta(hours=1, minutes=30)  # cutoff: 90 min ago
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        try:
            # eligible — never refreshed
            eligible_never = await create_pin(
                workspace_id,
                _draft(dataset_id, title="Never refreshed"),  # type: ignore[arg-type]
            )
            # eligible — last refreshed 2h ago (before cutoff)
            eligible_old = await create_pin(
                workspace_id,
                _draft(dataset_id, title="Old refresh"),  # type: ignore[arg-type]
            )
            await update_pin(
                workspace_id, eligible_old.id, last_refreshed_at=two_hours_ago
            )
            # excluded — refreshed 1h ago (after cutoff)
            excluded_recent = await create_pin(
                workspace_id,
                _draft(dataset_id, title="Recent refresh"),  # type: ignore[arg-type]
            )
            await update_pin(
                workspace_id, excluded_recent.id, last_refreshed_at=one_hour_ago
            )
            # excluded — paused
            excluded_paused = await create_pin(
                workspace_id,
                _draft(dataset_id, title="Paused"),  # type: ignore[arg-type]
            )
            await update_pin(workspace_id, excluded_paused.id, refresh_paused=True)
            # excluded — soft-deleted
            excluded_deleted = await create_pin(
                workspace_id,
                _draft(dataset_id, title="Deleted"),  # type: ignore[arg-type]
            )
            await soft_delete_pin(workspace_id, excluded_deleted.id)
            # excluded — the scheduler's give-up threshold, applied here rather
            # than stored, so that a broken Pin stops being re-run without
            # overwriting the flag that records a human's own choice.
            excluded_broken = await create_pin(
                workspace_id,
                _draft(dataset_id, title="Broken"),  # type: ignore[arg-type]
            )
            await update_pin(workspace_id, excluded_broken.id, consecutive_failures=7)
            # eligible — failing, but not yet past the threshold
            eligible_failing = await create_pin(
                workspace_id,
                _draft(dataset_id, title="Failing"),  # type: ignore[arg-type]
            )
            await update_pin(workspace_id, eligible_failing.id, consecutive_failures=6)

            due = await get_pins_due_for_refresh(refresh_before=refresh_before)
            due_ids = {p.id for p in due}

            assert eligible_never.id in due_ids
            assert eligible_old.id in due_ids
            assert eligible_failing.id in due_ids
            assert excluded_recent.id not in due_ids
            assert excluded_paused.id not in due_ids
            assert excluded_deleted.id not in due_ids
            assert excluded_broken.id not in due_ids
        finally:
            await _cleanup(workspace_id)

    run(scenario())


def test_list_refreshable_pin_ids_scopes_by_connection_and_respects_pause() -> None:
    """Backs "Refresh all" on a connection and the per-row dataset refresh.

    A paused pin stays paused: a human silenced it, and "refresh everything on
    this connection" is not consent to override that.
    """
    from backend.storage.pins import (
        create_pin,
        list_refreshable_pin_ids,
        soft_delete_pin,
        update_pin,
    )

    workspace_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    other_connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    sibling_dataset_id = uuid.uuid4()
    other_dataset_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_connection(workspace_id, other_connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)
        await _seed_dataset(
            workspace_id, connection_id, sibling_dataset_id, table_name="refunds"
        )
        await _seed_dataset(
            workspace_id, other_connection_id, other_dataset_id, table_name="shipments"
        )

        try:
            included = await create_pin(
                workspace_id,
                _draft(dataset_id, title="Included"),  # type: ignore[arg-type]
            )
            sibling = await create_pin(
                workspace_id,
                _draft(sibling_dataset_id, title="Sibling dataset"),  # type: ignore[arg-type]
            )
            paused = await create_pin(
                workspace_id,
                _draft(dataset_id, title="Paused"),  # type: ignore[arg-type]
            )
            await update_pin(workspace_id, paused.id, refresh_paused=True)
            deleted = await create_pin(
                workspace_id,
                _draft(dataset_id, title="Deleted"),  # type: ignore[arg-type]
            )
            await soft_delete_pin(workspace_id, deleted.id)
            elsewhere = await create_pin(
                workspace_id,
                _draft(other_dataset_id, title="Other connection"),  # type: ignore[arg-type]
            )

            whole_connection = set(
                await list_refreshable_pin_ids(workspace_id, connection_id)
            )
            one_dataset = set(
                await list_refreshable_pin_ids(
                    workspace_id, connection_id, dataset_id=dataset_id
                )
            )

            assert whole_connection == {included.id, sibling.id}
            assert paused.id not in whole_connection
            assert deleted.id not in whole_connection
            assert elsewhere.id not in whole_connection
            # Scoping to one dataset drops the sibling but keeps the same rules.
            assert one_dataset == {included.id}
        finally:
            await _cleanup(workspace_id)

    run(scenario())


# ---------------------------------------------------------------------------
# P8: Kept Answer versioning columns — create_pin's defaults and round-trip.
# The version-minting behaviour itself (refresh vs. revise_pin_recipe) lives
# in backend/storage/tests/test_kept_answer_versions.py; these tests only
# cover that pins.py wires the new columns correctly.
# ---------------------------------------------------------------------------


def test_create_pin_leaves_reuse_governance_state_at_its_defaults() -> None:
    """A freshly created Kept Answer has a version but no verification history.

    `current_version_id` must never be `None` — a Pin reachable without one
    is a bug (see `create_pin`'s docstring-level comment). Everything else
    here starts unset until a human archives, verifies, or refreshes it.
    """
    from backend.storage.pins import create_pin

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        try:
            pin = await create_pin(workspace_id, _draft(dataset_id))  # type: ignore[arg-type]

            assert pin.current_version_id is not None
            assert pin.last_result_version_id is None
            assert pin.archived_at is None
            assert pin.verification_status == "none"
            assert pin.verified_version_id is None
            assert pin.verified_at is None
            assert pin.verified_by is None
            assert pin.verified_semantic_layer_version is None
            assert pin.accepted_paraphrases == []
        finally:
            await _cleanup(workspace_id)

    run(scenario())


def test_get_pin_round_trips_the_current_version_id_set_by_create_pin() -> None:
    """A pin fetched back out, not just the one `create_pin` hands back."""
    from backend.storage.pins import create_pin, get_pin

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        try:
            created = await create_pin(workspace_id, _draft(dataset_id))  # type: ignore[arg-type]

            fetched = await get_pin(workspace_id, created.id)

            assert fetched is not None
            assert fetched.current_version_id == created.current_version_id
        finally:
            await _cleanup(workspace_id)

    run(scenario())
