from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import text

from backend.shared.db import get_engine, metadata_session


def run_conversations_test[T](awaitable: Awaitable[T]) -> T:
    async def runner() -> T:
        get_engine.cache_clear()
        try:
            return await awaitable
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    return asyncio.run(runner())


async def _seed_workspace(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Conversations', 'conversations', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.commit()


async def _seed_connection(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO connections (
                    id,
                    workspace_id,
                    name,
                    host,
                    port,
                    database_name,
                    username,
                    password_ciphertext,
                    password_nonce,
                    password_key_version
                ) VALUES (
                    :id,
                    :workspace_id,
                    'Warehouse',
                    'warehouse.internal',
                    5432,
                    'analytics',
                    'readonly',
                    :password_ciphertext,
                    :password_nonce,
                    'v1'
                )
                """
            ),
            {
                "id": connection_id,
                "workspace_id": workspace_id,
                "password_ciphertext": b"ciphertext",
                "password_nonce": b"nonce",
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
                    id,
                    workspace_id,
                    connection_id,
                    schema_name,
                    table_name,
                    kind
                ) VALUES (
                    :id,
                    :workspace_id,
                    :connection_id,
                    'sales',
                    'orders',
                    'table'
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


async def _cleanup_workspace(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                DELETE FROM conversation_turns
                WHERE conversation_id IN (
                    SELECT id FROM conversations WHERE workspace_id = :workspace_id
                )
                """
            ),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM conversations WHERE workspace_id = :workspace_id"),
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


def test_create_and_append_turns_round_trip_full_trace_payloads() -> None:
    from backend.storage.conversations import (
        AssistantTurnDraft,
        UserTurnDraft,
        append_assistant_turn,
        append_user_turn,
        create_conversation,
        get_conversation,
        list_turns,
    )

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        try:
            conversation = await create_conversation(workspace_id, dataset_id)
            user_turn = await append_user_turn(
                workspace_id,
                conversation.id,
                UserTurnDraft(content="How did revenue trend last month?"),
            )
            assistant_turn = await append_assistant_turn(
                workspace_id,
                conversation.id,
                AssistantTurnDraft(
                    content="Revenue climbed in the final week of the month.",
                    sql_runs=[
                        {
                            "sql": "SELECT ordered_at, revenue FROM daily_revenue",
                            "purpose": "answer_question",
                            "row_count": 31,
                            "duration_ms": 143,
                            "result_sample": [
                                {"ordered_at": "2026-04-01", "revenue": 123}
                            ],
                        }
                    ],
                    widget_spec={
                        "widget": "time_trend",
                        "version": 1,
                        "eyebrow": "Revenue",
                        "title": "Revenue by day",
                        "x_label": "Day",
                        "y_label": "Revenue",
                        "series": {
                            "name": "Revenue",
                            "points": [
                                {"x": "2026-04-01", "y": 123},
                                {"x": "2026-04-02", "y": 156},
                            ],
                        },
                    },
                    visuals=[
                        {
                            "id": "answer",
                            "title": "Revenue by day",
                            "sql": "SELECT ordered_at, revenue FROM daily_revenue",
                            "chart": {
                                "type": "line",
                                "x": "ordered_at",
                                "y": ["revenue"],
                            },
                            "query_id": "q-1",
                            "widget_spec": {"widget": "time_trend", "version": 1},
                        }
                    ],
                    thinking_trace=[
                        {"text": "I should inspect the daily revenue trend first."},
                        {
                            "text": (
                                "The result is dense enough to summarize with a"
                                " line chart."
                            )
                        },
                    ],
                    follow_ups=[
                        {
                            "label": "Break that down by region",
                            "prefill": "Break revenue down by region.",
                        }
                    ],
                    state="complete",
                ),
            )

            loaded_conversation = await get_conversation(workspace_id, conversation.id)
            loaded_turns = await list_turns(workspace_id, conversation.id)

            assert loaded_conversation is not None
            assert loaded_conversation.id == conversation.id
            assert loaded_conversation.workspace_id == workspace_id
            assert loaded_conversation.dataset_id == dataset_id
            assert loaded_conversation.title is None
            assert loaded_turns == [
                user_turn,
                assistant_turn,
            ]
            assert loaded_turns[0].sequence == 0
            assert loaded_turns[0].role == "user"
            assert loaded_turns[0].content == "How did revenue trend last month?"
            assert loaded_turns[0].sql_runs == []
            assert loaded_turns[0].widget_spec is None
            # A turn without visuals (every turn written before visual blocks).
            assert loaded_turns[0].visuals is None
            assert loaded_turns[0].thinking_trace == []
            assert loaded_turns[0].state == "complete"
            assert loaded_turns[1].sequence == 1
            assert loaded_turns[1].visuals == [
                {
                    "id": "answer",
                    "title": "Revenue by day",
                    "sql": "SELECT ordered_at, revenue FROM daily_revenue",
                    "chart": {"type": "line", "x": "ordered_at", "y": ["revenue"]},
                    "query_id": "q-1",
                    "widget_spec": {"widget": "time_trend", "version": 1},
                }
            ]
            assert loaded_turns[1].role == "assistant"
            assert loaded_turns[1].state == "complete"
            assert loaded_turns[1].widget_spec is not None
            assert loaded_turns[1].widget_spec["widget"] == "time_trend"
            assert loaded_turns[1].thinking_trace == [
                {"text": "I should inspect the daily revenue trend first."},
                {"text": "The result is dense enough to summarize with a line chart."},
            ]
            assert loaded_turns[1].follow_ups == [
                {
                    "label": "Break that down by region",
                    "prefill": "Break revenue down by region.",
                }
            ]
            assert loaded_turns[1].sql_runs[0]["duration_ms"] == 143
        finally:
            await _cleanup_workspace(workspace_id)

    run_conversations_test(scenario())


def test_append_seeded_turns_round_trip_metadata() -> None:
    from backend.storage.conversations import (
        AssistantTurnDraft,
        UserTurnDraft,
        append_assistant_turn,
        append_user_turn,
        create_conversation,
        list_turns,
    )
    from backend.storage.pins import PinDraft, create_pin

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        try:
            seeded_pin = await create_pin(
                workspace_id,
                PinDraft(
                    dataset_id=dataset_id,
                    conversation_id=None,
                    turn_id=None,
                    title="Revenue by month",
                    original_question="Show me revenue by month.",
                    sql="SELECT month, revenue FROM monthly_revenue",
                    widget_spec={
                        "widget": "time_trend",
                        "version": 1,
                        "eyebrow": "Revenue",
                        "title": "Revenue by month",
                        "x_label": "Month",
                        "y_label": "Revenue",
                        "series": {
                            "name": "Revenue",
                            "points": [
                                {"x": "2026-04", "y": 1200},
                                {"x": "2026-05", "y": 1600},
                            ],
                        },
                    },
                    prose="Revenue climbed in the back half of the quarter.",
                    widget_catalog_version="v1",
                    skill_version="analytics-viz/v2",
                    time_reference_mode="rolling_30d",
                    created_by=None,
                ),
            )
            conversation = await create_conversation(workspace_id, dataset_id)
            await append_user_turn(
                workspace_id,
                conversation.id,
                UserTurnDraft(
                    content="Show me revenue by month.",
                    seeded_from_pin_id=seeded_pin.id,
                    seeded_mode="open",
                ),
            )
            await append_assistant_turn(
                workspace_id,
                conversation.id,
                AssistantTurnDraft(
                    content="Revenue climbed in the back half of the quarter.",
                    sql_runs=[
                        {
                            "sql": "SELECT month, revenue FROM monthly_revenue",
                            "purpose": "seeded_from_pin",
                            "row_count": 2,
                            "duration_ms": 18,
                            "result_sample": [
                                {"month": "2026-04", "revenue": 1200},
                                {"month": "2026-05", "revenue": 1600},
                            ],
                        }
                    ],
                    widget_spec={
                        "widget": "time_trend",
                        "version": 1,
                        "eyebrow": "Revenue",
                        "title": "Revenue by month",
                        "x_label": "Month",
                        "y_label": "Revenue",
                        "series": {
                            "name": "Revenue",
                            "points": [
                                {"x": "2026-04", "y": 1200},
                                {"x": "2026-05", "y": 1600},
                            ],
                        },
                    },
                    thinking_trace=[],
                    follow_ups=[],
                    state="complete",
                    seeded_from_pin_id=seeded_pin.id,
                    seeded_mode="open",
                ),
            )

            loaded_turns = await list_turns(workspace_id, conversation.id)

            assert [turn.seeded_from_pin_id for turn in loaded_turns] == [
                seeded_pin.id,
                seeded_pin.id,
            ]
            assert [turn.seeded_mode for turn in loaded_turns] == ["open", "open"]
        finally:
            await _cleanup_workspace(workspace_id)

    run_conversations_test(scenario())


def test_append_assistant_turn_stringifies_decimal_sql_results() -> None:
    from backend.storage.conversations import (
        AssistantTurnDraft,
        append_assistant_turn,
        create_conversation,
        list_turns,
    )

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        try:
            conversation = await create_conversation(workspace_id, dataset_id)
            await append_assistant_turn(
                workspace_id,
                conversation.id,
                AssistantTurnDraft(
                    content="Total revenue is $551.50.",
                    sql_runs=[
                        {
                            "sql": "SELECT SUM(total_usd) AS total_revenue FROM orders",
                            "purpose": "Calculate total revenue across all orders",
                            "row_count": 1,
                            "duration_ms": 52,
                            "result_sample": [{"total_revenue": Decimal("551.50")}],
                        }
                    ],
                    widget_spec=None,
                    thinking_trace=[{"text": "I checked the aggregate first."}],
                    state="incomplete",
                ),
            )

            loaded_turns = await list_turns(workspace_id, conversation.id)
            assert loaded_turns[0].sql_runs[0]["result_sample"] == [
                {"total_revenue": "551.50"}
            ]
        finally:
            await _cleanup_workspace(workspace_id)

    run_conversations_test(scenario())


def test_append_assistant_turn_strips_result_rows_from_persisted_sql_runs() -> None:
    """Slice 18: result_rows (up to the 10k pool cap) and model_preview (the
    labeled preview dict) are model/build-time concerns -- they must NOT be
    persisted into conversation_turns.sql_runs, which would bloat the JSONB
    column, the GET /conversations API response, and SSE diagnostics.

    Only the lightweight result_sample (<=20 rows) is persisted."""
    from backend.storage.conversations import (
        AssistantTurnDraft,
        append_assistant_turn,
        create_conversation,
        list_turns,
    )

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        try:
            conversation = await create_conversation(workspace_id, dataset_id)
            full_rows = [{"id": i, "val": f"v{i}"} for i in range(500)]
            await append_assistant_turn(
                workspace_id,
                conversation.id,
                AssistantTurnDraft(
                    content="Summarized.",
                    sql_runs=[
                        {
                            "query_id": "query-1",
                            "timeline_seq": 1,
                            "trace_timeline_seq": 0,
                            "sql": "SELECT id, val FROM t",
                            "purpose": "fetch",
                            "row_count": 500,
                            "duration_ms": 10,
                            "result_sample": full_rows[:20],
                            "result_rows": full_rows,
                            "model_preview": {
                                "rows": full_rows[:20],
                                "preview_label": (
                                    "rows 1-20 of 500 - a preview, not a row limit"
                                ),
                            },
                        },
                        {
                            "query_id": "query-2",
                            "timeline_seq": 2,
                            "trace_timeline_seq": None,
                            "sql": "SELECT 1",
                            "purpose": "tool-only query",
                            "row_count": 1,
                            "duration_ms": 1,
                            "result_sample": [{"value": 1}],
                        },
                    ],
                    widget_spec=None,
                    thinking_trace=[],
                    state="complete",
                ),
            )

            loaded_turns = await list_turns(workspace_id, conversation.id)
            run = loaded_turns[0].sql_runs[0]
            # The lightweight sample is retained.
            sample = run["result_sample"]
            assert isinstance(sample, list) and len(sample) == 20
            # The heavyweight keys are stripped -- no bloat in the JSONB column.
            assert "result_rows" not in run, (
                "result_rows (up to 10k rows) must not be persisted"
            )
            assert "model_preview" not in run, (
                "model_preview is model-facing only; must not be persisted"
            )
            # Essential metadata is preserved.
            assert run["row_count"] == 500
            assert run["sql"] == "SELECT id, val FROM t"
            assert run["query_id"] == "query-1"
            assert run["timeline_seq"] == 1
            assert run["trace_timeline_seq"] == 0
            tool_only_run = loaded_turns[0].sql_runs[1]
            assert tool_only_run["query_id"] == "query-2"
            assert tool_only_run["timeline_seq"] == 2
            assert tool_only_run["trace_timeline_seq"] is None
        finally:
            await _cleanup_workspace(workspace_id)

    run_conversations_test(scenario())


def test_persistable_sql_runs_extends_sample_to_cover_painted_bars() -> None:
    """Keep must not freeze a 5-row prefix of a 6-bar breakdown."""
    from backend.storage.conversations import _persistable_sql_runs

    regions = [
        ("Nordics", 3312),
        ("DACH", 2200),
        ("LATAM", 1489),
        ("UKI", 1007),
        ("Iberia", 398),
        ("Benelux", 382),
    ]
    full_rows = [{"region": name, "ftds": value} for name, value in regions]
    widget_spec = {
        "widget": "ranked_breakdown",
        "version": 1,
        "eyebrow": "Region",
        "title": "FTDs by region",
        "x_label": "FTDs",
        "items": [{"label": name, "value": value} for name, value in regions],
    }
    persisted = _persistable_sql_runs(
        [
            {
                "sql": "SELECT region, SUM(ftd) AS ftds FROM t GROUP BY 1",
                "result_sample": full_rows[:5],
                "result_rows": full_rows,
                "row_count": 6,
            }
        ],
        widget_spec=widget_spec,
    )
    assert "result_rows" not in persisted[0]
    sample = persisted[0]["result_sample"]
    assert isinstance(sample, list)
    assert sample == full_rows


def test_persistable_sql_runs_keeps_the_declared_formats_and_totals() -> None:
    """A later turn's history re-renders display strings from the stored formats."""
    from backend.storage.conversations import _persistable_sql_runs

    persisted = _persistable_sql_runs(
        [
            {
                "sql": "SELECT squad, SUM(a) / SUM(b) AS s2d FROM t GROUP BY 1",
                "row_count": 2,
                "result_sample": [{"squad": "Core", "s2d": 0.6597}],
                "column_totals": {"n": 2},
                "formats": {"s2d": "percent"},
                "share_columns": ["n"],
            }
        ]
    )

    assert persisted[0]["formats"] == {"s2d": "percent"}
    assert persisted[0]["column_totals"] == {"n": 2}
    assert persisted[0]["share_columns"] == ["n"]


def test_soft_delete_hides_conversation_from_default_reads() -> None:
    from backend.storage.conversations import (
        create_conversation,
        get_conversation,
        list_for_dataset,
        soft_delete,
    )

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        try:
            conversation = await create_conversation(workspace_id, dataset_id)

            assert await list_for_dataset(workspace_id, dataset_id) == [conversation]

            deleted = await soft_delete(
                workspace_id,
                conversation.id,
                dataset_id=dataset_id,
            )

            assert deleted is True
            assert await get_conversation(workspace_id, conversation.id) is None
            assert await list_for_dataset(workspace_id, dataset_id) == []
        finally:
            await _cleanup_workspace(workspace_id)

    run_conversations_test(scenario())


def test_archive_keeps_history_and_requires_reopening_for_default_listing() -> None:
    from backend.storage.conversations import (
        create_conversation,
        get_conversation,
        list_for_dataset,
        set_archived,
    )

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)
        try:
            conversation = await create_conversation(workspace_id, dataset_id)
            archived = await set_archived(
                workspace_id, conversation.id, dataset_id=dataset_id, archived=True
            )
            assert archived is not None and archived.archived_at is not None
            assert await get_conversation(workspace_id, conversation.id) == archived
            assert await list_for_dataset(workspace_id, dataset_id) == []
            assert await list_for_dataset(
                workspace_id, dataset_id, include_archived=True
            ) == [archived]

            reopened = await set_archived(
                workspace_id, conversation.id, dataset_id=dataset_id, archived=False
            )
            assert reopened is not None and reopened.archived_at is None
            assert await list_for_dataset(workspace_id, dataset_id) == [reopened]
        finally:
            await _cleanup_workspace(workspace_id)

    run_conversations_test(scenario())


def test_restore_makes_recent_soft_deleted_conversation_visible_again() -> None:
    from backend.storage.conversations import (
        create_conversation,
        list_for_dataset,
        restore,
        soft_delete,
    )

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
            conversation = await create_conversation(workspace_id, dataset_id)
            await soft_delete(
                workspace_id,
                conversation.id,
                dataset_id=dataset_id,
                deleted_at=deleted_at,
            )

            restored = await restore(
                workspace_id,
                conversation.id,
                dataset_id=dataset_id,
                now=restore_now,
            )

            assert restored == "restored"
            assert await list_for_dataset(workspace_id, dataset_id) == [conversation]
        finally:
            await _cleanup_workspace(workspace_id)

    run_conversations_test(scenario())


def test_restore_rejects_soft_deleted_conversation_after_30_days() -> None:
    from backend.storage.conversations import create_conversation, restore, soft_delete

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
            conversation = await create_conversation(workspace_id, dataset_id)
            await soft_delete(
                workspace_id,
                conversation.id,
                dataset_id=dataset_id,
                deleted_at=deleted_at,
            )

            restored = await restore(
                workspace_id,
                conversation.id,
                dataset_id=dataset_id,
                now=restore_now,
            )

            assert restored == "expired"
        finally:
            await _cleanup_workspace(workspace_id)

    run_conversations_test(scenario())


def test_lifecycle_mutations_require_the_authorized_dataset_predicate() -> None:
    from backend.storage.conversations import (
        create_conversation,
        list_for_dataset,
        restore,
        soft_delete,
    )

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        other_connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        other_dataset_id = uuid.uuid4()
        deleted_at = datetime(2026, 5, 1, tzinfo=UTC)
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_connection(workspace_id, other_connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)
        await _seed_dataset(workspace_id, other_connection_id, other_dataset_id)

        try:
            conversation = await create_conversation(workspace_id, dataset_id)

            wrong_delete = await soft_delete(
                workspace_id,
                conversation.id,
                dataset_id=other_dataset_id,
                deleted_at=deleted_at,
            )
            assert wrong_delete is False
            assert await list_for_dataset(workspace_id, dataset_id) == [conversation]

            assert await soft_delete(
                workspace_id,
                conversation.id,
                dataset_id=dataset_id,
                deleted_at=deleted_at,
            )
            wrong_restore = await restore(
                workspace_id,
                conversation.id,
                dataset_id=other_dataset_id,
                now=deleted_at + timedelta(days=1),
            )
            assert wrong_restore == "not_found"
            deleted_rows = await list_for_dataset(
                workspace_id,
                dataset_id,
                include_deleted=True,
            )
            assert deleted_rows[0].soft_deleted_at == deleted_at
        finally:
            await _cleanup_workspace(workspace_id)

    run_conversations_test(scenario())


def test_lifecycle_mutations_are_idempotent_under_concurrent_retries() -> None:
    from backend.storage.conversations import (
        create_conversation,
        list_for_dataset,
        restore,
        soft_delete,
    )

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        deleted_at = datetime(2026, 5, 1, tzinfo=UTC)
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        try:
            conversation = await create_conversation(workspace_id, dataset_id)
            assert await soft_delete(
                workspace_id,
                conversation.id,
                dataset_id=dataset_id,
                deleted_at=deleted_at,
            )
            delete_results = await asyncio.gather(
                soft_delete(
                    workspace_id,
                    conversation.id,
                    dataset_id=dataset_id,
                    deleted_at=deleted_at + timedelta(hours=1),
                ),
                soft_delete(
                    workspace_id,
                    conversation.id,
                    dataset_id=dataset_id,
                    deleted_at=deleted_at + timedelta(hours=2),
                ),
            )
            assert delete_results == [True, True]
            deleted_rows = await list_for_dataset(
                workspace_id,
                dataset_id,
                include_deleted=True,
            )
            assert deleted_rows[0].soft_deleted_at == deleted_at

            restore_results = await asyncio.gather(
                restore(
                    workspace_id,
                    conversation.id,
                    dataset_id=dataset_id,
                    now=deleted_at + timedelta(days=1),
                ),
                restore(
                    workspace_id,
                    conversation.id,
                    dataset_id=dataset_id,
                    now=deleted_at + timedelta(days=1),
                ),
            )
            assert restore_results == ["restored", "restored"]
            assert len(await list_for_dataset(workspace_id, dataset_id)) == 1
        finally:
            await _cleanup_workspace(workspace_id)

    run_conversations_test(scenario())


def test_set_title_persists_on_conversation() -> None:
    from backend.storage.conversations import (
        create_conversation,
        get_conversation,
        set_title,
    )

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        try:
            conversation = await create_conversation(workspace_id, dataset_id)

            updated = await set_title(
                workspace_id,
                conversation.id,
                "Revenue by week",
            )
            loaded = await get_conversation(workspace_id, conversation.id)

            assert updated is True
            assert loaded is not None
            assert loaded.title == "Revenue by week"
        finally:
            await _cleanup_workspace(workspace_id)

    run_conversations_test(scenario())


def test_a_tile_build_turn_is_provenance_not_dialogue() -> None:
    """A tile's build turn lives in the dashboard's authoring conversation so the
    tile has a durable trace, but it is not part of the conversation.

    Every reader that renders the dialogue, packs it for a model or judges its
    last state must keep meaning what it meant before build turns existed, so
    the default read excludes them and a caller that wants provenance asks.
    """
    from backend.storage.conversations import (
        AssistantTurnDraft,
        UserTurnDraft,
        append_assistant_turn,
        append_user_turn,
        create_conversation,
        get_turn,
        list_turns,
    )

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        connection_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_workspace(workspace_id)
        await _seed_connection(workspace_id, connection_id)
        await _seed_dataset(workspace_id, connection_id, dataset_id)

        try:
            conversation = await create_conversation(workspace_id, dataset_id)
            await append_user_turn(
                workspace_id,
                conversation.id,
                UserTurnDraft(content="Build me a conversion dashboard."),
            )
            plan_turn = await append_assistant_turn(
                workspace_id,
                conversation.id,
                AssistantTurnDraft(
                    content="Here is the plan.",
                    sql_runs=[],
                    widget_spec=None,
                    thinking_trace=[],
                    state="complete",
                ),
            )
            build_turn = await append_assistant_turn(
                workspace_id,
                conversation.id,
                AssistantTurnDraft(
                    content="Conversion held at 4.1%.",
                    sql_runs=[{"sql": "SELECT 1", "purpose": "build_dashboard_tile"}],
                    widget_spec={
                        "widget": "single_number",
                        "version": 1,
                        "eyebrow": "Conversion",
                        "label": "Click to deposit",
                        "value": "4.1%",
                    },
                    thinking_trace=[{"kind": "thought", "text": "one query is enough"}],
                    state="complete",
                    origin="tile_build",
                ),
            )

            dialogue = await list_turns(workspace_id, conversation.id)
            assert [turn.role for turn in dialogue] == ["user", "assistant"]
            assert build_turn.id not in {turn.id for turn in dialogue}
            assert dialogue[-1].id == plan_turn.id

            everything = await list_turns(
                workspace_id,
                conversation.id,
                include_tile_builds=True,
            )
            assert [turn.id for turn in everything][-1] == build_turn.id

            # The turn a Pin points at is reachable by id, which is how the
            # trace endpoint reads it.
            fetched = await get_turn(workspace_id, build_turn.id)
            assert fetched is not None
            assert fetched.origin == "tile_build"
            assert fetched.widget_spec is not None
            assert fetched.sql_runs

            assert plan_turn.origin is None
            assert dialogue[0].origin is None
        finally:
            await _cleanup_workspace(workspace_id)

    run_conversations_test(scenario())
