from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Awaitable
from datetime import UTC, datetime

from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.api.app import create_app
from backend.shared.db import get_engine, metadata_session


def run_db[T](coro: Awaitable[T]) -> T:
    async def runner() -> T:
        get_engine.cache_clear()
        try:
            return await coro
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    return asyncio.run(runner())


async def _seed(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    connection_id: uuid.UUID,
    dataset_id: uuid.UUID,
    conversation_id: uuid.UUID,
    turn_id: uuid.UUID,
    *,
    role: str = "admin",
    dataset_grant: bool = True,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Trace API', 'trace-api', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Trace User', 'x')"
            ),
            {"id": user_id, "email": f"{user_id}@example.com"},
        )
        await session.execute(
            text(
                "INSERT INTO workspace_members (workspace_id, user_id, role)"
                " VALUES (:workspace_id, :user_id, :role)"
            ),
            {
                "workspace_id": workspace_id,
                "user_id": user_id,
                "role": role,
            },
        )
        await session.execute(
            text(
                "INSERT INTO connections "
                "(id, workspace_id, name, host, port, database_name, username,"
                " password_ciphertext, password_nonce, password_key_version)"
                " VALUES (:id, :workspace_id, 'Warehouse', 'db', 5432, 'analytics',"
                " 'readonly', :ciphertext, :nonce, 'v1')"
            ),
            {
                "id": connection_id,
                "workspace_id": workspace_id,
                "ciphertext": b"ct",
                "nonce": b"n",
            },
        )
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
                    semantic_layer,
                    profiling,
                    starter_questions,
                    configurator_state
                ) VALUES (
                    :id,
                    :workspace_id,
                    :connection_id,
                    'public',
                    'orders',
                    'table',
                    CAST(:semantic_layer AS jsonb),
                    CAST(:profiling AS jsonb),
                    CAST(:starter_questions AS jsonb),
                    'ready'
                )
                """
            ),
            {
                "id": dataset_id,
                "workspace_id": workspace_id,
                "connection_id": connection_id,
                "semantic_layer": '{"grain":"daily"}',
                "profiling": '{"row_count":31}',
                "starter_questions": '["What changed last month?"]',
            },
        )
        await session.execute(
            text(
                """
                INSERT INTO conversations (
                    id,
                    workspace_id,
                    dataset_id,
                    title
                ) VALUES (
                    :id,
                    :workspace_id,
                    :dataset_id,
                    'Revenue trace'
                )
                """
            ),
            {
                "id": conversation_id,
                "workspace_id": workspace_id,
                "dataset_id": dataset_id,
            },
        )
        await session.execute(
            text(
                """
                INSERT INTO conversation_turns (
                    id,
                    conversation_id,
                    sequence,
                    role,
                    content,
                    sql_runs,
                    widget_spec,
                    thinking_trace,
                    state
                ) VALUES (
                    :id,
                    :conversation_id,
                    1,
                    'assistant',
                    'Revenue climbed 12% week over week.',
                    CAST(:sql_runs AS jsonb),
                    CAST(:widget_spec AS jsonb),
                    CAST(:thinking_trace AS jsonb),
                    'complete'
                )
                """
            ),
            {
                "id": turn_id,
                "conversation_id": conversation_id,
                "sql_runs": (
                    '[{"sql":"SELECT week, revenue FROM weekly_revenue",'
                    '"purpose":"Inspect weekly revenue",'
                    '"duration_ms":142,'
                    '"row_count":2,'
                    '"result_sample":['
                    '{"week":"2026-04-20","revenue":1200},'
                    '{"week":"2026-04-27","revenue":1344}'
                    "]}]"
                ),
                "widget_spec": (
                    '{"widget":"time_trend","version":1,"title":"Revenue by week"}'
                ),
                "thinking_trace": (
                    '[{"text":"I’m checking the weekly revenue trend."}]'
                ),
            },
        )
        if dataset_grant:
            await session.execute(
                text(
                    """
                    INSERT INTO dataset_members (
                        dataset_id,
                        user_id,
                        workspace_id,
                        can_view,
                        can_chat
                    ) VALUES (
                        :dataset_id,
                        :user_id,
                        :workspace_id,
                        true,
                        true
                    )
                    """
                ),
                {
                    "dataset_id": dataset_id,
                    "user_id": user_id,
                    "workspace_id": workspace_id,
                },
            )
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
                    'bedrock-2026-01',
                    'abc123',
                    4523,
                    287,
                    4100,
                    0,
                    0.012300,
                    'inference',
                    '[]'::jsonb,
                    'Revenue climbed 12% week over week.',
                    :started_at,
                    :completed_at,
                    'analytics-viz',
                    '1'
                )
                """
            ),
            {
                "id": uuid.uuid4(),
                "workspace_id": workspace_id,
                "conversation_id": conversation_id,
                "started_at": datetime(2026, 5, 1, 12, 0, tzinfo=UTC),
                "completed_at": datetime(2026, 5, 1, 12, 0, 2, tzinfo=UTC),
            },
        )
        await session.commit()


async def _cleanup(workspace_id: uuid.UUID, user_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM llm_calls WHERE workspace_id = :workspace_id"),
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
            text("DELETE FROM workspace_members WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM users WHERE id = :user_id"),
            {"user_id": user_id},
        )
        await session.commit()


def _auth(user_id: uuid.UUID, workspace_id: uuid.UUID) -> dict[str, str]:
    return {"x-user-id": str(user_id), "x-workspace-id": str(workspace_id)}


def test_get_trace_returns_trace_payload_for_admin() -> None:
    from backend.storage.feedback import FeedbackDraft, submit_feedback

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    conversation_id = uuid.uuid4()
    turn_id = uuid.uuid4()
    run_db(
        _seed(
            workspace_id,
            user_id,
            connection_id,
            dataset_id,
            conversation_id,
            turn_id,
            role="admin",
        )
    )

    try:
        run_db(
            submit_feedback(
                workspace_id,
                turn_id,
                FeedbackDraft(
                    submitted_by=user_id,
                    rating=-1,
                    reason_code="wrong_number",
                    comment="This does not match the dashboard.",
                ),
            )
        )

        client = TestClient(create_app())
        response = client.get(
            f"/api/conversations/{conversation_id}/turns/{turn_id}/trace",
            headers=_auth(user_id, workspace_id),
        )

        assert response.status_code == 200
        assert response.json() == {
            "turn_id": str(turn_id),
            "state": "complete",
            "thinking_trace": [{"text": "I’m checking the weekly revenue trend."}],
            "sql_runs": [
                {
                    "sql": "SELECT week, revenue FROM weekly_revenue",
                    "purpose": "Inspect weekly revenue",
                    "duration_ms": 142,
                    "row_count": 2,
                    "result_sample": [
                        {"week": "2026-04-20", "revenue": 1200},
                        {"week": "2026-04-27", "revenue": 1344},
                    ],
                }
            ],
            "llm_calls": [
                {
                    "turn_id": None,
                    "purpose": "answer_question",
                    "model_id": "anthropic.claude-sonnet-4-6",
                    "skill_role": "analytics-viz",
                    "skill_version": "1",
                    "tokens": {
                        "input": 4523,
                        "output": 287,
                        "cache_read": 4100,
                        "cache_write": 0,
                    },
                    "cost_usd_estimated": "0.012300",
                    "usage_unknown": False,
                    "started_at": "2026-05-01T12:00:00Z",
                    "completed_at": "2026-05-01T12:00:02Z",
                    "context_manifest": {},
                    "context_policy_version": None,
                    "reasoning_effort": None,
                    "first_byte_ms": None,
                    "first_reasoning_ms": None,
                    "first_content_ms": None,
                    "stream_end_ms": None,
                    "reasoning_tokens": None,
                    "transport_attempts": None,
                    "tool_metadata": [],
                }
            ],
            "widget_spec": {
                "widget": "time_trend",
                "version": 1,
                "title": "Revenue by week",
            },
            "semantic_layer_version": None,
            "context_policy_version": None,
            "feedback": {
                "aggregate": {
                    "positive": 0,
                    "negative": 1,
                },
                "entries": [
                    {
                        "submitted_by": str(user_id),
                        "rating": -1,
                        "reason_code": "wrong_number",
                        "comment": "This does not match the dashboard.",
                        "submitted_at": response.json()["feedback"]["entries"][0][
                            "submitted_at"
                        ],
                    }
                ],
            },
            "time_accounting": {
                "span_ms": 2000,
                "model_ms": 2000,
                "sql_ms": 142,
                "unexplained_ms": 0,
                "calls_recorded": 1,
                "calls_missing_timing": 0,
            },
        }
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_get_trace_hides_turn_from_users_without_trace_capability() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    conversation_id = uuid.uuid4()
    turn_id = uuid.uuid4()
    run_db(
        _seed(
            workspace_id,
            user_id,
            connection_id,
            dataset_id,
            conversation_id,
            turn_id,
            role="member",
        )
    )

    try:
        client = TestClient(create_app())
        response = client.get(
            f"/api/conversations/{conversation_id}/turns/{turn_id}/trace",
            headers=_auth(user_id, workspace_id),
        )

        assert response.status_code == 404
        assert response.json() == {"detail": "Assistant turn not found for workspace"}
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_get_trace_requires_dataset_view_access(monkeypatch) -> None:
    import backend.api.routes.trace as trace_route

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    conversation_id = uuid.uuid4()
    turn_id = uuid.uuid4()
    run_db(
        _seed(
            workspace_id,
            user_id,
            connection_id,
            dataset_id,
            conversation_id,
            turn_id,
            role="member",
            dataset_grant=False,
        )
    )

    async def allow_trace(*_args: object, **_kwargs: object) -> bool:
        return True

    monkeypatch.setattr(trace_route, "resolve", allow_trace)
    try:
        response = TestClient(create_app()).get(
            f"/api/conversations/{conversation_id}/turns/{turn_id}/trace",
            headers=_auth(user_id, workspace_id),
        )
        assert response.status_code == 404
        assert response.json() == {"detail": "Assistant turn not found for workspace"}
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_get_trace_hides_feedback_entries_without_manage_workspace(
    monkeypatch,
) -> None:
    import backend.api.routes.trace as trace_route
    from backend.permissions.resolver import Capability
    from backend.storage.feedback import FeedbackDraft, submit_feedback

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    conversation_id = uuid.uuid4()
    turn_id = uuid.uuid4()
    run_db(
        _seed(
            workspace_id,
            user_id,
            connection_id,
            dataset_id,
            conversation_id,
            turn_id,
            role="admin",
        )
    )

    try:
        run_db(
            submit_feedback(
                workspace_id,
                turn_id,
                FeedbackDraft(
                    submitted_by=user_id,
                    rating=1,
                    reason_code=None,
                    comment="Looks right now.",
                ),
            )
        )

        async def fake_resolve(
            workspace_id_arg: uuid.UUID,
            user_id_arg: uuid.UUID,
            capability: Capability,
        ) -> bool:
            del workspace_id_arg, user_id_arg
            if capability == Capability.MANAGE_WORKSPACE:
                return False
            raise AssertionError(f"Unexpected capability lookup: {capability}")

        monkeypatch.setattr(trace_route, "resolve", fake_resolve)

        client = TestClient(create_app())
        response = client.get(
            f"/api/conversations/{conversation_id}/turns/{turn_id}/trace",
            headers=_auth(user_id, workspace_id),
        )

        assert response.status_code == 200
        assert response.json()["feedback"] == {
            "aggregate": {
                "positive": 1,
                "negative": 0,
            },
            "entries": None,
        }
        assert "Looks right now." not in response.text
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_get_trace_returns_timing_and_tool_metadata() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    conversation_id = uuid.uuid4()
    turn_id = uuid.uuid4()
    run_db(
        _seed(
            workspace_id,
            user_id,
            connection_id,
            dataset_id,
            conversation_id,
            turn_id,
            role="admin",
        )
    )

    async def update_timing() -> None:
        async with metadata_session() as session:
            await session.execute(
                text(
                    "UPDATE llm_calls SET "
                    "reasoning_effort = 'high', "
                    "first_byte_ms = 120, "
                    "first_reasoning_ms = 150, "
                    "first_content_ms = 300, "
                    "stream_end_ms = 850, "
                    "reasoning_token_count = 32, "
                    "transport_attempts = 2, "
                    "tool_metadata = :meta "
                    "WHERE conversation_id = :conv_id"
                ),
                {
                    "conv_id": conversation_id,
                    "meta": json.dumps(
                        [
                            {
                                "tool_use_id": "t1",
                                "name": "propose_report",
                                "outcome": {"status": "repair_required"},
                            }
                        ]
                    ),
                },
            )
            await session.commit()

    run_db(update_timing())

    try:
        client = TestClient(create_app())
        response = client.get(
            f"/api/conversations/{conversation_id}/turns/{turn_id}/trace",
            headers=_auth(user_id, workspace_id),
        )

        assert response.status_code == 200
        call = response.json()["llm_calls"][0]
        assert call["reasoning_effort"] == "high"
        assert call["first_byte_ms"] == 120
        assert call["first_reasoning_ms"] == 150
        assert call["first_content_ms"] == 300
        assert call["stream_end_ms"] == 850
        assert call["reasoning_tokens"] == 32
        assert call["transport_attempts"] == 2
        assert call["tool_metadata"] == [
            {
                "tool_use_id": "t1",
                "name": "propose_report",
                "outcome": {"status": "repair_required"},
            }
        ]
        accounting = response.json()["time_accounting"]
        assert accounting["calls_recorded"] == 1
        assert accounting["calls_missing_timing"] == 0
        assert accounting["model_ms"] == 2000
    finally:
        run_db(_cleanup(workspace_id, user_id))
