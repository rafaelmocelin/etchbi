from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import text

from backend.observability.ops_views import OPS_SCHEMA, create_all_sql, drop_all_sql
from backend.shared.db import get_engine, metadata_session


def run_ops_views_test[T](awaitable: Awaitable[T]) -> T:
    async def runner() -> T:
        get_engine.cache_clear()
        try:
            return await awaitable
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    return asyncio.run(runner())


def test_create_all_sql_defines_all_operations_views() -> None:
    statements = create_all_sql()

    assert len(statements) == 6
    assert any(
        f"CREATE OR REPLACE VIEW {OPS_SCHEMA}.v_cost_daily" in s
        for s in statements
    )
    assert any(
        f"CREATE OR REPLACE VIEW {OPS_SCHEMA}.v_quality_by_dataset" in s
        for s in statements
    )
    assert any(
        f"CREATE OR REPLACE VIEW {OPS_SCHEMA}.v_agent_cache_hit" in s
        for s in statements
    )
    assert any(
        f"CREATE OR REPLACE VIEW {OPS_SCHEMA}.v_chat_turn_stats" in s
        for s in statements
    )
    assert any(
        f"CREATE OR REPLACE VIEW {OPS_SCHEMA}.v_configurator_completion" in s
        for s in statements
    )
    assert any(
        f"CREATE OR REPLACE VIEW {OPS_SCHEMA}.v_drift_events" in s
        for s in statements
    )
    assert any("cache_hit_ratio = cache_read_token_count" in s for s in statements)
    assert any("ttft_seconds proxies time-to-first-token" in s for s in statements)


def test_drop_all_sql_drops_all_operations_views() -> None:
    assert drop_all_sql() == [
        f"DROP VIEW IF EXISTS {OPS_SCHEMA}.v_quality_by_dataset",
        f"DROP VIEW IF EXISTS {OPS_SCHEMA}.v_drift_events",
        f"DROP VIEW IF EXISTS {OPS_SCHEMA}.v_cost_daily",
        f"DROP VIEW IF EXISTS {OPS_SCHEMA}.v_configurator_completion",
        f"DROP VIEW IF EXISTS {OPS_SCHEMA}.v_chat_turn_stats",
        f"DROP VIEW IF EXISTS {OPS_SCHEMA}.v_agent_cache_hit",
    ]


async def _install_views() -> None:
    async with metadata_session() as session:
        await session.execute(text(f"CREATE SCHEMA IF NOT EXISTS {OPS_SCHEMA}"))
        for statement in create_all_sql():
            await session.execute(text(statement))
        await session.commit()


async def _seed_workspace(
    workspace_id: uuid.UUID,
    *,
    name: str,
    slug: str,
    tagging: str,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO workspaces (id, name, slug, tagging)
                VALUES (:id, :name, :slug, :tagging)
                """
            ),
            {
                "id": workspace_id,
                "name": name,
                "slug": slug,
                "tagging": tagging,
            },
        )
        await session.commit()


async def _seed_user(
    user_id: uuid.UUID,
    *,
    email: str,
    display_name: str,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO users (id, email, display_name, hashed_password)
                VALUES (:id, :email, :display_name, 'x')
                """
            ),
            {
                "id": user_id,
                "email": email,
                "display_name": display_name,
            },
        )
        await session.commit()


async def _seed_connection(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    *,
    name: str,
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
                    :name,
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
                "name": name,
                "password_ciphertext": b"ciphertext",
                "password_nonce": b"nonce",
            },
        )
        await session.commit()


async def _seed_dataset(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    dataset_id: uuid.UUID,
    *,
    table_name: str,
    configurator_state: str,
    drift_detected_at: datetime | None,
    drift_summary: str | None,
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
                    kind,
                    configurator_state,
                    drift_detected_at,
                    drift_summary
                ) VALUES (
                    :id,
                    :workspace_id,
                    :connection_id,
                    'public',
                    :table_name,
                    'table',
                    :configurator_state,
                    :drift_detected_at,
                    CAST(:drift_summary AS jsonb)
                )
                """
            ),
            {
                "id": dataset_id,
                "workspace_id": workspace_id,
                "connection_id": connection_id,
                "table_name": table_name,
                "configurator_state": configurator_state,
                "drift_detected_at": drift_detected_at,
                "drift_summary": drift_summary,
            },
        )
        await session.commit()


async def _seed_conversation(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    conversation_id: uuid.UUID,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO conversations (id, workspace_id, dataset_id)
                VALUES (:id, :workspace_id, :dataset_id)
                """
            ),
            {
                "id": conversation_id,
                "workspace_id": workspace_id,
                "dataset_id": dataset_id,
            },
        )
        await session.commit()


async def _seed_turn(
    conversation_id: uuid.UUID,
    turn_id: uuid.UUID,
    *,
    sequence: int,
    role: str,
    created_at: datetime,
    state: str = "complete",
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO conversation_turns (
                    id,
                    conversation_id,
                    sequence,
                    role,
                    content,
                    state,
                    created_at
                ) VALUES (
                    :id,
                    :conversation_id,
                    :sequence,
                    :role,
                    :content,
                    :state,
                    :created_at
                )
                """
            ),
            {
                "id": turn_id,
                "conversation_id": conversation_id,
                "sequence": sequence,
                "role": role,
                "content": f"{role}-{sequence}",
                "state": state,
                "created_at": created_at,
            },
        )
        await session.commit()


async def _seed_feedback(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    turn_id: uuid.UUID,
    submitted_by: uuid.UUID,
    *,
    rating: int,
    submitted_at: datetime,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO feedback (
                    id,
                    workspace_id,
                    conversation_id,
                    turn_id,
                    rating,
                    submitted_by,
                    submitted_at
                ) VALUES (
                    :id,
                    :workspace_id,
                    :conversation_id,
                    :turn_id,
                    :rating,
                    :submitted_by,
                    :submitted_at
                )
                """
            ),
            {
                "id": uuid.uuid4(),
                "workspace_id": workspace_id,
                "conversation_id": conversation_id,
                "turn_id": turn_id,
                "rating": rating,
                "submitted_by": submitted_by,
                "submitted_at": submitted_at,
            },
        )
        await session.commit()


async def _seed_query_execution(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    conversation_id: uuid.UUID,
    *,
    started_at: datetime,
    completed_at: datetime,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO query_executions (
                    id,
                    workspace_id,
                    dataset_id,
                    conversation_id,
                    sql_text,
                    sql_purpose,
                    row_count,
                    duration_ms,
                    started_at,
                    completed_at
                ) VALUES (
                    :id,
                    :workspace_id,
                    :dataset_id,
                    :conversation_id,
                    'SELECT 1',
                    'answer_question',
                    1,
                    100,
                    :started_at,
                    :completed_at
                )
                """
            ),
            {
                "id": uuid.uuid4(),
                "workspace_id": workspace_id,
                "dataset_id": dataset_id,
                "conversation_id": conversation_id,
                "started_at": started_at,
                "completed_at": completed_at,
            },
        )
        await session.commit()


async def _seed_llm_call(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    *,
    skill_role: str | None,
    prompt_tokens: int,
    cache_read_tokens: int,
    started_at: datetime,
    completed_at: datetime,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO llm_calls (
                    id,
                    workspace_id,
                    conversation_id,
                    purpose,
                    model_id,
                    pricing_version,
                    system_prompt_hash,
                    prompt_token_count,
                    completion_token_count,
                    cache_read_token_count,
                    cache_write_token_count,
                    cost_usd_estimated,
                    cost_category,
                    tool_calls,
                    output,
                    started_at,
                    completed_at,
                    skill_role,
                    skill_version
                ) VALUES (
                    :id,
                    :workspace_id,
                    :conversation_id,
                    'answer_question',
                    'anthropic.claude-sonnet-4-6',
                    'test-pricing',
                    'prompt-hash',
                    :prompt_tokens,
                    20,
                    :cache_read_tokens,
                    0,
                    0.01,
                    'llm_inference',
                    '[]'::jsonb,
                    'done',
                    :started_at,
                    :completed_at,
                    :skill_role,
                    'v1'
                )
                """
            ),
            {
                "id": uuid.uuid4(),
                "workspace_id": workspace_id,
                "conversation_id": conversation_id,
                "prompt_tokens": prompt_tokens,
                "cache_read_tokens": cache_read_tokens,
                "started_at": started_at,
                "completed_at": completed_at,
                "skill_role": skill_role,
            },
        )
        await session.commit()


async def _cleanup_workspace(
    workspace_ids: list[uuid.UUID],
    user_ids: list[uuid.UUID],
) -> None:
    async with metadata_session() as session:
        for workspace_id in workspace_ids:
            await session.execute(
                text("DELETE FROM feedback WHERE workspace_id = :workspace_id"),
                {"workspace_id": workspace_id},
            )
            await session.execute(
                text("DELETE FROM llm_calls WHERE workspace_id = :workspace_id"),
                {"workspace_id": workspace_id},
            )
            await session.execute(
                text(
                    "DELETE FROM query_executions WHERE workspace_id = :workspace_id"
                ),
                {"workspace_id": workspace_id},
            )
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
        for user_id in user_ids:
            await session.execute(
                text("DELETE FROM users WHERE id = :user_id"),
                {"user_id": user_id},
            )
        await session.commit()


def test_operations_views_compute_metric_rollups_against_seeded_rows() -> None:
    async def scenario() -> None:
        workspace_a = uuid.uuid4()
        workspace_b = uuid.uuid4()
        user_a = uuid.uuid4()
        user_b = uuid.uuid4()
        connection_a = uuid.uuid4()
        connection_b = uuid.uuid4()
        dataset_sales = uuid.uuid4()
        dataset_marketing = uuid.uuid4()
        dataset_support = uuid.uuid4()
        conversation_1 = uuid.uuid4()
        conversation_2 = uuid.uuid4()
        conversation_3 = uuid.uuid4()
        conversation_4 = uuid.uuid4()
        conversation_5 = uuid.uuid4()

        turn_1_user = uuid.uuid4()
        turn_1_assistant = uuid.uuid4()
        turn_2_user = uuid.uuid4()
        turn_2_assistant = uuid.uuid4()
        turn_3_user = uuid.uuid4()
        turn_3_assistant = uuid.uuid4()
        turn_4_user = uuid.uuid4()
        turn_4_assistant = uuid.uuid4()
        turn_5_user = uuid.uuid4()
        turn_5_assistant = uuid.uuid4()

        await _install_views()
        await _seed_workspace(
            workspace_a,
            name="Internal Ops",
            slug="internal-ops",
            tagging="internal",
        )
        await _seed_workspace(
            workspace_b,
            name="Customer Workspace",
            slug="customer-workspace",
            tagging="external",
        )
        await _seed_user(
            user_a,
            email=f"{user_a}@example.com",
            display_name="Internal Analyst",
        )
        await _seed_user(
            user_b,
            email=f"{user_b}@example.com",
            display_name="Customer Analyst",
        )
        await _seed_connection(workspace_a, connection_a, name="Internal Warehouse")
        await _seed_connection(workspace_b, connection_b, name="Customer Warehouse")
        await _seed_dataset(
            workspace_a,
            connection_a,
            dataset_sales,
            table_name="sales_orders",
            configurator_state="ready",
            drift_detected_at=datetime(2026, 6, 1, 9, 0, tzinfo=UTC),
            drift_summary=(
                '{"additive":["region","channel"],"modifying":[],"destructive":'
                '["legacy_margin"]}'
            ),
        )
        await _seed_dataset(
            workspace_a,
            connection_a,
            dataset_marketing,
            table_name="marketing_spend",
            configurator_state="clarifying",
            drift_detected_at=None,
            drift_summary=None,
        )
        await _seed_dataset(
            workspace_b,
            connection_b,
            dataset_support,
            table_name="support_tickets",
            configurator_state="ready",
            drift_detected_at=datetime(2026, 6, 2, 9, 0, tzinfo=UTC),
            drift_summary='{"additive":[],"modifying":["priority"],"destructive":[]}',
        )

        await _seed_conversation(workspace_a, dataset_sales, conversation_1)
        await _seed_conversation(workspace_a, dataset_sales, conversation_2)
        await _seed_conversation(workspace_a, dataset_sales, conversation_3)
        await _seed_conversation(workspace_a, dataset_marketing, conversation_4)
        await _seed_conversation(workspace_b, dataset_support, conversation_5)

        await _seed_turn(
            conversation_1,
            turn_1_user,
            sequence=0,
            role="user",
            created_at=datetime(2026, 6, 1, 10, 0, 0, tzinfo=UTC),
        )
        await _seed_turn(
            conversation_1,
            turn_1_assistant,
            sequence=1,
            role="assistant",
            created_at=datetime(2026, 6, 1, 10, 0, 9, tzinfo=UTC),
        )
        await _seed_turn(
            conversation_2,
            turn_2_user,
            sequence=0,
            role="user",
            created_at=datetime(2026, 6, 1, 11, 0, 0, tzinfo=UTC),
        )
        await _seed_turn(
            conversation_2,
            turn_2_assistant,
            sequence=1,
            role="assistant",
            created_at=datetime(2026, 6, 1, 11, 0, 12, tzinfo=UTC),
        )
        await _seed_turn(
            conversation_3,
            turn_3_user,
            sequence=0,
            role="user",
            created_at=datetime(2026, 6, 1, 12, 0, 0, tzinfo=UTC),
        )
        await _seed_turn(
            conversation_3,
            turn_3_assistant,
            sequence=1,
            role="assistant",
            created_at=datetime(2026, 6, 1, 12, 0, 6, tzinfo=UTC),
        )
        await _seed_turn(
            conversation_4,
            turn_4_user,
            sequence=0,
            role="user",
            created_at=datetime(2026, 6, 1, 13, 0, 0, tzinfo=UTC),
        )
        await _seed_turn(
            conversation_4,
            turn_4_assistant,
            sequence=1,
            role="assistant",
            created_at=datetime(2026, 6, 1, 13, 0, 10, tzinfo=UTC),
        )
        await _seed_turn(
            conversation_5,
            turn_5_user,
            sequence=0,
            role="user",
            created_at=datetime(2026, 6, 1, 14, 0, 0, tzinfo=UTC),
        )
        await _seed_turn(
            conversation_5,
            turn_5_assistant,
            sequence=1,
            role="assistant",
            created_at=datetime(2026, 6, 1, 14, 0, 7, tzinfo=UTC),
        )

        await _seed_feedback(
            workspace_a,
            conversation_1,
            turn_1_assistant,
            user_a,
            rating=-1,
            submitted_at=datetime(2026, 6, 1, 10, 1, 0, tzinfo=UTC),
        )
        await _seed_feedback(
            workspace_a,
            conversation_2,
            turn_2_assistant,
            user_a,
            rating=1,
            submitted_at=datetime(2026, 6, 1, 11, 1, 0, tzinfo=UTC),
        )
        await _seed_feedback(
            workspace_a,
            conversation_3,
            turn_3_assistant,
            user_a,
            rating=-1,
            submitted_at=datetime(2026, 6, 1, 12, 1, 0, tzinfo=UTC),
        )
        await _seed_feedback(
            workspace_a,
            conversation_4,
            turn_4_assistant,
            user_a,
            rating=1,
            submitted_at=datetime(2026, 6, 1, 13, 1, 0, tzinfo=UTC),
        )

        await _seed_query_execution(
            workspace_a,
            dataset_sales,
            conversation_1,
            started_at=datetime(2026, 6, 1, 10, 0, 1, tzinfo=UTC),
            completed_at=datetime(2026, 6, 1, 10, 0, 2, tzinfo=UTC),
        )
        await _seed_query_execution(
            workspace_a,
            dataset_sales,
            conversation_1,
            started_at=datetime(2026, 6, 1, 10, 0, 5, tzinfo=UTC),
            completed_at=datetime(2026, 6, 1, 10, 0, 6, tzinfo=UTC),
        )
        await _seed_query_execution(
            workspace_a,
            dataset_sales,
            conversation_2,
            started_at=datetime(2026, 6, 1, 11, 0, 3, tzinfo=UTC),
            completed_at=datetime(2026, 6, 1, 11, 0, 4, tzinfo=UTC),
        )
        await _seed_query_execution(
            workspace_a,
            dataset_marketing,
            conversation_4,
            started_at=datetime(2026, 6, 1, 13, 0, 1, tzinfo=UTC),
            completed_at=datetime(2026, 6, 1, 13, 0, 2, tzinfo=UTC),
        )
        await _seed_query_execution(
            workspace_a,
            dataset_marketing,
            conversation_4,
            started_at=datetime(2026, 6, 1, 13, 0, 4, tzinfo=UTC),
            completed_at=datetime(2026, 6, 1, 13, 0, 5, tzinfo=UTC),
        )
        await _seed_query_execution(
            workspace_a,
            dataset_marketing,
            conversation_4,
            started_at=datetime(2026, 6, 1, 13, 0, 6, tzinfo=UTC),
            completed_at=datetime(2026, 6, 1, 13, 0, 7, tzinfo=UTC),
        )
        await _seed_query_execution(
            workspace_b,
            dataset_support,
            conversation_5,
            started_at=datetime(2026, 6, 1, 14, 0, 2, tzinfo=UTC),
            completed_at=datetime(2026, 6, 1, 14, 0, 3, tzinfo=UTC),
        )

        await _seed_llm_call(
            workspace_a,
            conversation_1,
            skill_role="analytics-viz",
            prompt_tokens=100,
            cache_read_tokens=50,
            started_at=datetime(2026, 6, 1, 10, 0, 1, tzinfo=UTC),
            completed_at=datetime(2026, 6, 1, 10, 0, 4, tzinfo=UTC),
        )
        await _seed_llm_call(
            workspace_a,
            conversation_1,
            skill_role="analytics-viz",
            prompt_tokens=100,
            cache_read_tokens=0,
            started_at=datetime(2026, 6, 1, 10, 0, 5, tzinfo=UTC),
            completed_at=datetime(2026, 6, 1, 10, 0, 8, tzinfo=UTC),
        )
        await _seed_llm_call(
            workspace_a,
            conversation_2,
            skill_role="dashboard-planner",
            prompt_tokens=60,
            cache_read_tokens=0,
            started_at=datetime(2026, 6, 1, 11, 0, 2, tzinfo=UTC),
            completed_at=datetime(2026, 6, 1, 11, 0, 5, tzinfo=UTC),
        )
        await _seed_llm_call(
            workspace_a,
            conversation_3,
            skill_role="analytics-viz",
            prompt_tokens=40,
            cache_read_tokens=10,
            started_at=datetime(2026, 6, 1, 12, 0, 1, tzinfo=UTC),
            completed_at=datetime(2026, 6, 1, 12, 0, 2, tzinfo=UTC),
        )
        await _seed_llm_call(
            workspace_a,
            conversation_4,
            skill_role="analytics-viz",
            prompt_tokens=80,
            cache_read_tokens=20,
            started_at=datetime(2026, 6, 1, 13, 0, 1, tzinfo=UTC),
            completed_at=datetime(2026, 6, 1, 13, 0, 3, tzinfo=UTC),
        )
        await _seed_llm_call(
            workspace_b,
            conversation_5,
            skill_role="analytics-viz",
            prompt_tokens=20,
            cache_read_tokens=80,
            started_at=datetime(2026, 6, 1, 14, 0, 1, tzinfo=UTC),
            completed_at=datetime(2026, 6, 1, 14, 0, 4, tzinfo=UTC),
        )

        try:
            async with metadata_session() as session:
                quality_rows = (
                    await session.execute(
                        text(
                            f"""
                            SELECT
                                table_name,
                                workspace_tagging,
                                total_feedback,
                                thumbs_down_count,
                                thumbs_down_rate,
                                drift_count,
                                configurator_state,
                                configurator_complete
                            FROM {OPS_SCHEMA}.v_quality_by_dataset
                            WHERE workspace_id = :workspace_id
                            ORDER BY table_name
                            """
                        ),
                        {"workspace_id": workspace_a},
                    )
                ).mappings().all()
                drift_rows = (
                    await session.execute(
                        text(
                            f"""
                            SELECT table_name, drift_count, workspace_tagging
                            FROM {OPS_SCHEMA}.v_drift_events
                            WHERE workspace_id IN (:workspace_a, :workspace_b)
                            ORDER BY table_name
                            """
                        ),
                        {
                            "workspace_a": workspace_a,
                            "workspace_b": workspace_b,
                        },
                    )
                ).mappings().all()
                cache_rows = (
                    await session.execute(
                        text(
                            f"""
                            SELECT
                                workspace_id,
                                workspace_tagging,
                                skill_role,
                                llm_call_count,
                                cache_hit_call_count,
                                cache_hit_ratio
                            FROM {OPS_SCHEMA}.v_agent_cache_hit
                            WHERE workspace_id IN (:workspace_a, :workspace_b)
                            ORDER BY workspace_tagging DESC, skill_role
                            """
                        ),
                        {
                            "workspace_a": workspace_a,
                            "workspace_b": workspace_b,
                        },
                    )
                ).mappings().all()
                turn_rows = (
                    await session.execute(
                        text(
                            f"""
                            SELECT
                                conversation_id,
                                query_count,
                                ttft_seconds,
                                ttfa_seconds
                            FROM {OPS_SCHEMA}.v_chat_turn_stats
                            WHERE workspace_id = :workspace_id
                            ORDER BY turn_created_at
                            """
                        ),
                        {"workspace_id": workspace_a},
                    )
                ).mappings().all()
                turn_averages = (
                    await session.execute(
                        text(
                            f"""
                            SELECT
                                AVG(query_count)::numeric(12, 6) AS avg_queries,
                                AVG(ttft_seconds)::numeric(12, 6) AS avg_ttft,
                                AVG(ttfa_seconds)::numeric(12, 6) AS avg_ttfa
                            FROM {OPS_SCHEMA}.v_chat_turn_stats
                            WHERE workspace_id = :workspace_id
                            """
                        ),
                        {"workspace_id": workspace_a},
                    )
                ).mappings().one()
                completion_rows = (
                    await session.execute(
                        text(
                            f"""
                            SELECT
                                workspace_id,
                                workspace_tagging,
                                configurator_state,
                                dataset_count,
                                ready_dataset_count,
                                total_dataset_count,
                                completion_rate
                            FROM {OPS_SCHEMA}.v_configurator_completion
                            WHERE workspace_id IN (:workspace_a, :workspace_b)
                            ORDER BY workspace_tagging DESC, configurator_state
                            """
                        ),
                        {
                            "workspace_a": workspace_a,
                            "workspace_b": workspace_b,
                        },
                    )
                ).mappings().all()

            assert quality_rows == [
                {
                    "table_name": "marketing_spend",
                    "workspace_tagging": "internal",
                    "total_feedback": 1,
                    "thumbs_down_count": 0,
                    "thumbs_down_rate": Decimal("0.000000"),
                    "drift_count": 0,
                    "configurator_state": "clarifying",
                    "configurator_complete": False,
                },
                {
                    "table_name": "sales_orders",
                    "workspace_tagging": "internal",
                    "total_feedback": 3,
                    "thumbs_down_count": 2,
                    "thumbs_down_rate": Decimal("0.666667"),
                    "drift_count": 3,
                    "configurator_state": "ready",
                    "configurator_complete": True,
                },
            ]
            assert drift_rows == [
                {
                    "table_name": "sales_orders",
                    "drift_count": 3,
                    "workspace_tagging": "internal",
                },
                {
                    "table_name": "support_tickets",
                    "drift_count": 1,
                    "workspace_tagging": "external",
                },
            ]
            assert cache_rows == [
                {
                    "workspace_id": workspace_a,
                    "workspace_tagging": "internal",
                    "skill_role": "analytics-viz",
                    "llm_call_count": 4,
                    "cache_hit_call_count": 3,
                    "cache_hit_ratio": Decimal("0.200000"),
                },
                {
                    "workspace_id": workspace_a,
                    "workspace_tagging": "internal",
                    "skill_role": "dashboard-planner",
                    "llm_call_count": 1,
                    "cache_hit_call_count": 0,
                    "cache_hit_ratio": Decimal("0.000000"),
                },
                {
                    "workspace_id": workspace_b,
                    "workspace_tagging": "external",
                    "skill_role": "analytics-viz",
                    "llm_call_count": 1,
                    "cache_hit_call_count": 1,
                    "cache_hit_ratio": Decimal("0.800000"),
                },
            ]
            assert turn_rows == [
                {
                    "conversation_id": conversation_1,
                    "query_count": 2,
                    "ttft_seconds": Decimal("4.000000"),
                    "ttfa_seconds": Decimal("9.000000"),
                },
                {
                    "conversation_id": conversation_2,
                    "query_count": 1,
                    "ttft_seconds": Decimal("5.000000"),
                    "ttfa_seconds": Decimal("12.000000"),
                },
                {
                    "conversation_id": conversation_3,
                    "query_count": 0,
                    "ttft_seconds": Decimal("2.000000"),
                    "ttfa_seconds": Decimal("6.000000"),
                },
                {
                    "conversation_id": conversation_4,
                    "query_count": 3,
                    "ttft_seconds": Decimal("3.000000"),
                    "ttfa_seconds": Decimal("10.000000"),
                },
            ]
            assert turn_averages == {
                "avg_queries": Decimal("1.500000"),
                "avg_ttft": Decimal("3.500000"),
                "avg_ttfa": Decimal("9.250000"),
            }
            assert completion_rows == [
                {
                    "workspace_id": workspace_a,
                    "workspace_tagging": "internal",
                    "configurator_state": "clarifying",
                    "dataset_count": 1,
                    "ready_dataset_count": 1,
                    "total_dataset_count": 2,
                    "completion_rate": Decimal("0.500000"),
                },
                {
                    "workspace_id": workspace_a,
                    "workspace_tagging": "internal",
                    "configurator_state": "ready",
                    "dataset_count": 1,
                    "ready_dataset_count": 1,
                    "total_dataset_count": 2,
                    "completion_rate": Decimal("0.500000"),
                },
                {
                    "workspace_id": workspace_b,
                    "workspace_tagging": "external",
                    "configurator_state": "ready",
                    "dataset_count": 1,
                    "ready_dataset_count": 1,
                    "total_dataset_count": 1,
                    "completion_rate": Decimal("1.000000"),
                },
            ]
        finally:
            await _cleanup_workspace(
                [workspace_a, workspace_b],
                [user_a, user_b],
            )

    run_ops_views_test(scenario())
