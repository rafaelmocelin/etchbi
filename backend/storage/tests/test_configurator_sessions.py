from __future__ import annotations

import asyncio
import uuid
from datetime import datetime

import pytest
from pydantic import ValidationError
from sqlalchemy import text

from backend.observability.cost_tracker import (
    CURRENT_BEDROCK_PRICING_VERSION,
    record_llm_call,
)
from backend.shared.db import get_engine, metadata_session
from backend.storage.configurator_sessions import (
    AnswerEvent,
    ConfiguratorSessionFinalizedError,
    ConfiguratorSessionIdempotencyConflictError,
    ConfiguratorSessionLeaseConflictError,
    ConfiguratorSessionVersionConflictError,
    ErrorEvent,
    FinalizedEvent,
    ProgressEvent,
    PublicConfiguratorState,
    QuestionEvent,
    acquire_resume_lease,
    append_answer,
    append_event,
    attribute_model_call,
    create_or_resume_session,
    get_resumable_session,
    get_session,
    list_events,
    release_resume_lease,
)


def _run(awaitable) -> None:
    async def runner() -> None:
        get_engine.cache_clear()
        try:
            await awaitable()
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    asyncio.run(runner())


async def _seed() -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    workspace_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    async with metadata_session() as db:
        await db.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging) "
                "VALUES (:id, 'Configurator', :slug, 'internal')"
            ),
            {"id": workspace_id, "slug": f"configurator-{workspace_id.hex}"},
        )
        await db.execute(
            text(
                """
                INSERT INTO connections (
                    id, workspace_id, name, host, port, database_name, username,
                    password_ciphertext, password_nonce, password_key_version
                ) VALUES (
                    :id, :workspace_id, 'Warehouse', 'localhost', 5432,
                    'analytics', 'readonly', :ciphertext, :nonce, 'v1'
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
        await db.execute(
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
        await db.commit()
    return workspace_id, connection_id, dataset_id


async def _cleanup(workspace_id: uuid.UUID) -> None:
    async with metadata_session() as db:
        await db.execute(
            text("DELETE FROM llm_calls WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await db.execute(
            text(
                "DELETE FROM configurator_sessions "
                "WHERE workspace_id = :workspace_id"
            ),
            {"workspace_id": workspace_id},
        )
        await db.execute(
            text("DELETE FROM datasets WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await db.execute(
            text("DELETE FROM connections WHERE workspace_id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await db.execute(
            text("DELETE FROM workspaces WHERE id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await db.commit()


def _state(
    *,
    phase: str = "clarifying",
    progress: int = 25,
    next_question_id: str | None = "grain",
    decisions: dict[str, object] | None = None,
) -> PublicConfiguratorState:
    return PublicConfiguratorState.model_validate(
        {
            "phase": phase,
            "progress_percent": progress,
            "next_question_id": next_question_id,
            "decisions": decisions or {},
            "unresolved_questions": (
                [next_question_id] if next_question_id is not None else []
            ),
            "draft_semantic_layer": {"table": {"name": "orders"}},
        }
    )


def test_public_checkpoint_and_events_reject_private_reasoning() -> None:
    with pytest.raises(ValidationError, match="Private model field"):
        PublicConfiguratorState.model_validate(
            {
                "phase": "clarifying",
                "progress_percent": 10,
                "decisions": {"metric": {"chain_of_thought": "hidden"}},
            }
        )

    with pytest.raises(ValidationError, match="Private model field"):
        AnswerEvent(
            question_id="grain",
            answer_id="answer-1",
            value={"reasoning": "hidden"},
        )

    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        ProgressEvent.model_validate(
            {
                "step": "profile",
                "progress_percent": 10,
                "label": "Profiling",
                "thinking": "hidden",
            }
        )


def test_session_resumes_idempotently_and_serializes_concurrent_workers() -> None:
    async def scenario() -> None:
        workspace_id, _, dataset_id = await _seed()
        other_workspace = uuid.uuid4()
        try:
            started = await create_or_resume_session(
                workspace_id, dataset_id, _state()
            )
            assert started is not None
            assert started.version == 0
            assert started.status == "active"

            same = await create_or_resume_session(
                workspace_id, dataset_id, _state(progress=99)
            )
            assert same is not None
            assert same.id == started.id
            assert same.resumable_state.progress_percent == 25
            assert await get_session(other_workspace, started.id) is None

            question = await append_event(
                workspace_id,
                started.id,
                QuestionEvent(
                    question_id="grain",
                    prompt="What does one row represent?",
                    options=["order", "line item"],
                ),
                next_state=_state(),
                expected_version=0,
            )
            assert question.session.status == "waiting"
            assert question.session.version == 1

            answered_state = _state(
                progress=50,
                next_question_id=None,
                decisions={"grain": "order"},
            )
            answer_event = AnswerEvent(
                question_id="grain",
                answer_id="answer-1",
                value="order",
            )
            answer = await append_answer(
                workspace_id,
                started.id,
                answer_event,
                next_state=answered_state,
                expected_version=1,
                created_by=None,
            )
            assert answer.session.status == "active"
            assert answer.session.version == 2

            duplicate = await append_answer(
                workspace_id,
                started.id,
                answer_event,
                next_state=answered_state,
                expected_version=1,
                created_by=None,
            )
            assert duplicate.duplicate
            assert duplicate.event.id == answer.event.id
            assert duplicate.session.version == 2

            with pytest.raises(ConfiguratorSessionIdempotencyConflictError):
                await append_answer(
                    workspace_id,
                    started.id,
                    AnswerEvent(
                        question_id="grain",
                        answer_id="answer-1",
                        value="line item",
                    ),
                    next_state=answered_state,
                    expected_version=2,
                    created_by=None,
                )
            with pytest.raises(ConfiguratorSessionVersionConflictError):
                await append_event(
                    workspace_id,
                    started.id,
                    ProgressEvent(
                        step="clarify",
                        progress_percent=60,
                        label="Clarifying",
                    ),
                    next_state=answered_state,
                    expected_version=1,
                )

            owner = uuid.uuid4()
            leased = await acquire_resume_lease(
                workspace_id,
                started.id,
                owner,
                expected_version=2,
            )
            assert leased.resume_owner == owner
            assert leased.version == 3
            with pytest.raises(ConfiguratorSessionLeaseConflictError):
                await acquire_resume_lease(
                    workspace_id,
                    started.id,
                    uuid.uuid4(),
                    expected_version=3,
                )
            released = await release_resume_lease(
                workspace_id,
                started.id,
                owner,
                expected_version=3,
            )
            assert released.resume_owner is None
            assert released.version == 4

            resumed = await get_resumable_session(workspace_id, dataset_id)
            assert resumed is not None
            assert resumed.id == started.id
            assert resumed.resumable_state.decisions == {"grain": "order"}
            assert [item.event.event_type for item in await list_events(
                workspace_id, started.id
            )] == ["question", "answer"]
        finally:
            await _cleanup(workspace_id)

    _run(scenario)


def test_partial_progress_error_forced_finalize_and_model_call_attribution() -> None:
    async def scenario() -> None:
        workspace_id, _, dataset_id = await _seed()
        try:
            started = await create_or_resume_session(
                workspace_id, dataset_id, _state()
            )
            assert started is not None
            partial = _state(
                progress=70,
                decisions={"grain": "order", "timezone": "UTC"},
            )
            errored = await append_event(
                workspace_id,
                started.id,
                ErrorEvent(
                    code="provider_timeout",
                    message="The model provider timed out.",
                ),
                next_state=partial,
                expected_version=0,
                idempotency_key="error:provider-timeout:1",
            )
            assert errored.session.status == "error"
            assert errored.session.last_error == "The model provider timed out."

            # A fresh storage read represents a new API process resuming the state.
            restarted = await get_resumable_session(workspace_id, dataset_id)
            assert restarted is not None
            assert restarted.resumable_state.progress_percent == 70
            assert restarted.resumable_state.decisions["timezone"] == "UTC"

            recorded_call = await record_llm_call(
                workspace_id=workspace_id,
                conversation_id=None,
                purpose="clarification_turn",
                model_id="us.anthropic.claude-sonnet-4-6",
                pricing_version=CURRENT_BEDROCK_PRICING_VERSION,
                tokens={
                    "input": 0,
                    "output": 0,
                    "cache_read": 0,
                    "cache_write": 0,
                },
                system_prompt_hash="configurator-system",
                tool_calls=[],
                output=None,
                started_at=datetime.now().astimezone(),
                completed_at=datetime.now().astimezone(),
                skill_role="configurator",
                configurator_session_id=started.id,
            )
            assert recorded_call.configurator_session_id == started.id

            llm_call_id = uuid.uuid4()
            async with metadata_session() as db:
                await db.execute(
                    text(
                        """
                        INSERT INTO llm_calls (
                            id, workspace_id, purpose, model_id, pricing_version,
                            system_prompt_hash, cost_category, started_at
                        ) VALUES (
                            :id, :workspace_id, 'configurator', 'fake', 'test',
                            'hash', 'configuration', :started_at
                        )
                        """
                    ),
                    {
                        "id": llm_call_id,
                        "workspace_id": workspace_id,
                        "started_at": datetime.now().astimezone(),
                    },
                )
                await db.commit()
            assert await attribute_model_call(
                workspace_id, started.id, llm_call_id
            )
            async with metadata_session() as db:
                attributed_session = await db.scalar(
                    text(
                        "SELECT configurator_session_id FROM llm_calls WHERE id = :id"
                    ),
                    {"id": llm_call_id},
                )
            assert attributed_session == started.id

            final_state = _state(
                phase="complete",
                progress=100,
                next_question_id=None,
                decisions={"grain": "order", "timezone": "UTC"},
            )
            finalized = await append_event(
                workspace_id,
                started.id,
                FinalizedEvent(forced=True, semantic_layer_version="v2"),
                next_state=final_state,
                expected_version=1,
                idempotency_key="finalized:v2",
            )
            assert finalized.session.status == "finalized"
            assert finalized.session.finalized_at is not None
            assert await get_resumable_session(workspace_id, dataset_id) is None
            with pytest.raises(ConfiguratorSessionFinalizedError):
                await append_event(
                    workspace_id,
                    started.id,
                    ProgressEvent(
                        step="done", progress_percent=100, label="Complete"
                    ),
                    next_state=final_state,
                    expected_version=2,
                )

            replacement = await create_or_resume_session(
                workspace_id, dataset_id, _state()
            )
            assert replacement is not None
            assert replacement.id != started.id
        finally:
            await _cleanup(workspace_id)

    _run(scenario)


def test_acquire_resume_lease_steal_takes_a_live_lease() -> None:
    async def scenario() -> None:
        workspace_id, _, dataset_id = await _seed()
        try:
            started = await create_or_resume_session(
                workspace_id, dataset_id, _state()
            )
            assert started is not None
            owner = uuid.uuid4()
            leased = await acquire_resume_lease(
                workspace_id,
                started.id,
                owner,
                expected_version=started.version,
            )
            with pytest.raises(ConfiguratorSessionLeaseConflictError):
                await acquire_resume_lease(
                    workspace_id,
                    started.id,
                    uuid.uuid4(),
                    expected_version=leased.version,
                )
            thief = uuid.uuid4()
            stolen = await acquire_resume_lease(
                workspace_id,
                started.id,
                thief,
                expected_version=leased.version,
                steal=True,
            )
            assert stolen.resume_owner == thief
            assert stolen.version == leased.version + 1
        finally:
            await _cleanup(workspace_id)

    _run(scenario)
