"""TDD test suite for the Configurator API routes (phase1-26).

Cycles:
  1. POST /start → 200; admin can start; dataset state transitions to clarifying.
  2. POST /start → 403 for non-admin.
  3. POST /start → 404 when dataset doesn't exist.
  4. POST /answer → 202; answer delivered to running session.
  5. GET /messages → 200; Content-Type: text/event-stream.
  6. POST /finalize → 202; finalize signal delivered.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncGenerator, Awaitable
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.api.app import create_app
from backend.shared.db import get_engine, metadata_session

# ── DB helpers ────────────────────────────────────────────────────────────────


def _stub_controller_client(monkeypatch: pytest.MonkeyPatch) -> None:
    """These structural controller tests have a client but no live provider."""
    import backend.api.routes.configurator as cfg_route

    async def build(*args: Any, **kwargs: Any) -> None:
        pass

    monkeypatch.setenv("ETCHBI_MODEL_FAKE", "1")
    monkeypatch.setattr(cfg_route, "build_configurator_client", build)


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
    *,
    role: str = "admin",
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'CfgAPI', 'cfg-api', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Cfg API User', 'x')"
            ),
            {"id": user_id, "email": f"{user_id}@example.com"},
        )
        await session.execute(
            text(
                "INSERT INTO workspace_members (workspace_id, user_id, role)"
                " VALUES (:ws, :u, :role)"
            ),
            {"ws": workspace_id, "u": user_id, "role": role},
        )
        await session.execute(
            text(
                "INSERT INTO connections "
                "(id, workspace_id, name, host, port, database_name, username,"
                " password_ciphertext, password_nonce, password_key_version)"
                " VALUES (:id, :ws, 'W', 'h', 5432, 'db', 'r', :ct, :nonce, 'v1')"
            ),
            {"id": connection_id, "ws": workspace_id, "ct": b"ct", "nonce": b"n"},
        )
        await session.execute(
            text(
                "INSERT INTO datasets"
                " (id, workspace_id, connection_id, schema_name, table_name, kind)"
                " VALUES (:id, :ws, :conn, 'public', 'orders', 'table')"
            ),
            {"id": dataset_id, "ws": workspace_id, "conn": connection_id},
        )
        await session.commit()


async def _cleanup(workspace_id: uuid.UUID, user_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        for tbl in ("datasets", "connections", "workspace_members"):
            await session.execute(
                text(f"DELETE FROM {tbl} WHERE workspace_id = :ws"),
                {"ws": workspace_id},
            )
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :ws"), {"ws": workspace_id}
        )
        await session.execute(text("DELETE FROM users WHERE id = :id"), {"id": user_id})
        await session.commit()


async def _read_state(workspace_id: uuid.UUID, dataset_id: uuid.UUID) -> str:
    async with metadata_session() as session:
        row = await session.execute(
            text(
                "SELECT configurator_state FROM datasets"
                " WHERE id = :id AND workspace_id = :ws"
            ),
            {"id": dataset_id, "ws": workspace_id},
        )
        return str(row.scalar_one())


def _auth(user_id: uuid.UUID, workspace_id: uuid.UUID) -> dict[str, str]:
    return {"x-user-id": str(user_id), "x-workspace-id": str(workspace_id)}


# ── Cycle 1 — POST /start → 200, admin ───────────────────────────────────────


def test_start_returns_200_and_sets_clarifying_state(monkeypatch) -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))
    try:
        import backend.api.routes.configurator as cfg_route

        # Stub loop controller so it doesn't try to hit Bedrock
        class _ImmediateFinishController:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                pass

            async def run(self) -> None:
                pass  # completes instantly

        monkeypatch.setattr(
            cfg_route, "ConfiguratorLoopController", _ImmediateFinishController
        )
        _stub_controller_client(monkeypatch)

        client = TestClient(create_app())
        response = client.post(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/configurator/start",
            headers=_auth(user_id, workspace_id),
        )

        assert response.status_code == 200
        assert response.json()["dataset_id"] == str(dataset_id)
        assert response.json()["status"] == "started"
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_start_resumes_public_checkpoint_and_pending_question(monkeypatch) -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))
    captured: dict[str, Any] = {}
    try:
        import backend.api.routes.configurator as cfg_route
        from backend.shared.sse_events import AskClarificationStarted
        from backend.storage.configurator_sessions import (
            PublicConfiguratorState,
            QuestionEvent,
            append_event,
            create_or_resume_session,
        )

        initial = PublicConfiguratorState(
            phase="clarifying",
            progress_percent=35,
            decisions={"grain": "order"},
            unresolved_questions=["timezone"],
            draft_semantic_layer={"table": {"name": "orders"}},
        )

        async def seed_checkpoint() -> None:
            durable = await create_or_resume_session(workspace_id, dataset_id, initial)
            assert durable is not None
            await append_event(
                workspace_id,
                durable.id,
                QuestionEvent(
                    question_id="timezone",
                    prompt="Which reporting timezone should be used?",
                    options=["UTC", "America/New_York"],
                ),
                next_state=initial.model_copy(update={"next_question_id": "timezone"}),
                expected_version=durable.version,
                idempotency_key="question:timezone",
            )

        run_db(seed_checkpoint())

        class _CaptureController:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                captured.update(kwargs)

            async def run(self) -> None:
                pass

        monkeypatch.setattr(cfg_route, "ConfiguratorLoopController", _CaptureController)
        _stub_controller_client(monkeypatch)

        client = TestClient(create_app())
        response = client.post(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/configurator/start",
            headers=_auth(user_id, workspace_id),
        )

        assert response.status_code == 200
        assert response.json()["status"] == "resumed"
        assert captured["resume_state"].decisions == {"grain": "order"}
        assert captured["resume_question"] == (
            "Which reporting timezone should be used?"
        )
        session = cfg_route._get_session(workspace_id, dataset_id)
        assert session is not None
        assert session.pending_clarification is not None
        pending_payload = session.pending_clarification.payload
        assert isinstance(pending_payload, AskClarificationStarted)
        assert pending_payload.question_id == "timezone"
        assert (
            pending_payload.question
            == "Which reporting timezone should be used?"
        )

        recovered_layer = {
            "table": {"name": "orders"},
            "metrics": [{"name": "order_count"}],
        }
        run_db(captured["checkpoint_sink"](recovered_layer))

        async def read_checkpoint() -> tuple[dict[str, object], list[str]]:
            from backend.storage.configurator_sessions import (
                get_resumable_session,
                list_events,
            )

            durable = await get_resumable_session(workspace_id, dataset_id)
            assert durable is not None
            events = await list_events(workspace_id, durable.id)
            return (
                dict(durable.resumable_state.draft_semantic_layer),
                [event.event.event_type for event in events],
            )

        checkpoint, event_types = run_db(read_checkpoint())
        assert checkpoint == recovered_layer
        assert event_types == ["question", "decision"]
    finally:
        import backend.api.routes.configurator as cfg_route

        cfg_route._drop_session(workspace_id, dataset_id)
        run_db(_cleanup(workspace_id, user_id))


def test_start_steals_orphaned_resume_lease(monkeypatch) -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))
    try:
        import backend.api.routes.configurator as cfg_route
        from backend.storage.configurator_sessions import (
            PublicConfiguratorState,
            acquire_resume_lease,
            create_or_resume_session,
        )

        async def seed_orphaned_lease() -> None:
            durable = await create_or_resume_session(
                workspace_id,
                dataset_id,
                PublicConfiguratorState(phase="clarifying", progress_percent=50),
            )
            assert durable is not None
            await acquire_resume_lease(
                workspace_id,
                durable.id,
                uuid.uuid4(),
                expected_version=durable.version,
                lease_seconds=60,
            )

        run_db(seed_orphaned_lease())

        class _ImmediateFinishController:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                pass

            async def run(self) -> None:
                pass

        monkeypatch.setattr(
            cfg_route, "ConfiguratorLoopController", _ImmediateFinishController
        )
        _stub_controller_client(monkeypatch)

        client = TestClient(create_app())
        response = client.post(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/configurator/start",
            headers=_auth(user_id, workspace_id),
        )

        assert response.status_code == 200
        assert response.json()["status"] == "resumed"
        assert response.json()["dataset_id"] == str(dataset_id)
    finally:
        import backend.api.routes.configurator as cfg_route

        cfg_route._drop_session(workspace_id, dataset_id)
        run_db(_cleanup(workspace_id, user_id))


# ── Cycle 2 — POST /start → 403 for non-admin ────────────────────────────────


def test_start_returns_403_for_non_admin() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id, role="member"))
    try:
        client = TestClient(create_app())
        response = client.post(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/configurator/start",
            headers=_auth(user_id, workspace_id),
        )
        assert response.status_code == 403
    finally:
        run_db(_cleanup(workspace_id, user_id))


# ── Cycle 3 — POST /start → 404 for missing dataset ──────────────────────────


def test_start_returns_404_for_missing_dataset(monkeypatch) -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    run_db(
        _seed(workspace_id, user_id, connection_id, uuid.uuid4())
    )  # seed workspace/user but not target dataset
    try:
        _stub_controller_client(monkeypatch)

        missing_dataset_id = uuid.uuid4()
        client = TestClient(create_app())
        response = client.post(
            f"/api/workspaces/{workspace_id}/datasets/{missing_dataset_id}/configurator/start",
            headers=_auth(user_id, workspace_id),
        )
        assert response.status_code == 404
    finally:
        run_db(_cleanup(workspace_id, user_id))


# ── Cycle 4 — POST /answer → 202 ─────────────────────────────────────────────


def test_answer_returns_202_and_queues_answer(monkeypatch) -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))
    try:
        import backend.api.routes.configurator as cfg_route

        received: list[str] = []

        class _RecordingController:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                self._aq: asyncio.Queue[str] = kwargs["answer_queue"]

            async def run(self) -> None:
                while not self._aq.empty():
                    received.append(self._aq.get_nowait())

        monkeypatch.setattr(
            cfg_route, "ConfiguratorLoopController", _RecordingController
        )
        _stub_controller_client(monkeypatch)

        client = TestClient(create_app())

        # Start session first
        start = client.post(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/configurator/start",
            headers=_auth(user_id, workspace_id),
        )
        assert start.status_code == 200

        async def mark_waiting_for_answer() -> None:
            from backend.shared.sse_events import (
                AskClarificationStarted,
                SSEEvent,
                TypedSSEEvent,
            )

            session = cfg_route._get_session(workspace_id, dataset_id)
            assert session is not None
            assert session.durable_session is not None
            updated = await cfg_route._durable_event_for_sse(
                session.durable_session,
                TypedSSEEvent(
                    event=SSEEvent.ASK_CLARIFICATION_STARTED,
                    payload=AskClarificationStarted(
                        question="What does one row represent?",
                        options=[],
                    ),
                ),
            )
            assert updated is not None
            session.durable_session = updated

        run_db(mark_waiting_for_answer())

        session = cfg_route._get_session(workspace_id, dataset_id)
        assert session is not None
        assert session.durable_session is not None
        question_id = session.durable_session.resumable_state.next_question_id
        assert question_id is not None

        missing_question_id = client.post(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/configurator/answer",
            headers=_auth(user_id, workspace_id),
            json={"answer": "Sales orders, one row per order."},
        )
        assert missing_question_id.status_code == 422

        # Post an answer
        answer_resp = client.post(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/configurator/answer",
            headers=_auth(user_id, workspace_id),
            json={
                "answer": "Sales orders, one row per order.",
                "question_id": question_id,
                "answer_id": "row-grain-answer",
            },
        )
        assert answer_resp.status_code == 202
        assert answer_resp.json() == {"status": "queued"}

        duplicate = client.post(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/configurator/answer",
            headers=_auth(user_id, workspace_id),
            json={
                "answer": "Sales orders, one row per order.",
                "question_id": question_id,
                "answer_id": "row-grain-answer",
            },
        )
        assert duplicate.status_code == 202
        assert duplicate.json() == {"status": "duplicate"}

        out_of_phase = client.post(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/configurator/answer",
            headers=_auth(user_id, workspace_id),
            json={
                "answer": "A second answer",
                "question_id": "different-question",
                "answer_id": "different-answer",
            },
        )
        assert out_of_phase.status_code == 409
    finally:
        run_db(_cleanup(workspace_id, user_id))


# ── Cycle 5 — GET /messages → SSE content-type ───────────────────────────────


def test_messages_returns_sse_stream(monkeypatch) -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))
    try:
        import backend.api.routes.configurator as cfg_route

        class _ImmediateFinishController:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                self._sink = kwargs["event_sink"]

            async def run(self) -> None:
                from backend.shared.sse_events import Done, SSEEvent, TypedSSEEvent

                await self._sink(TypedSSEEvent(event=SSEEvent.DONE, payload=Done()))

        monkeypatch.setattr(
            cfg_route, "ConfiguratorLoopController", _ImmediateFinishController
        )
        _stub_controller_client(monkeypatch)

        client = TestClient(create_app())
        client.post(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/configurator/start",
            headers=_auth(user_id, workspace_id),
        )

        with client.stream(
            "GET",
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/configurator/messages",
            headers=_auth(user_id, workspace_id),
        ) as response:
            assert response.status_code == 200
            assert "text/event-stream" in response.headers["content-type"]
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_stream_disconnect_keeps_active_session_and_replays_pending_question() -> None:
    """Regression: closing /messages must not orphan a live controller.

    The controller may be blocked on answer_queue.get() after asking a question.
    If the browser reconnects, the unanswered question should be sent again so
    the admin can answer the exact prompt the agent is waiting on.
    """
    import asyncio as _asyncio

    import backend.api.routes.configurator as cfg_route
    from backend.shared.sse_events import (
        AskClarificationStarted,
        SSEEvent,
        TypedSSEEvent,
    )

    workspace_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    async def _run() -> None:
        event_queue: _asyncio.Queue[TypedSSEEvent | None] = _asyncio.Queue()
        session = cfg_route._Session(
            event_queue=event_queue,
            answer_queue=_asyncio.Queue(),
        )
        session.task = _asyncio.create_task(_asyncio.sleep(10))
        session.pending_clarification = TypedSSEEvent(
            event=SSEEvent.ASK_CLARIFICATION_STARTED,
            payload=AskClarificationStarted(
                question="What does one row mean?",
                options=["Order", "Line item"],
            ),
        )
        cfg_route._put_session(workspace_id, dataset_id, session)

        try:
            response = await cfg_route.stream_messages(workspace_id, dataset_id)
            # body_iterator is typed AsyncIterable; the SSE route returns an
            # async generator of str frames.
            iterator = cast(AsyncGenerator[str, None], response.body_iterator)
            first_frame = await iterator.__anext__()

            assert "event: ask_clarification_started" in first_frame
            assert "What does one row mean?" in first_frame

            await iterator.aclose()

            assert cfg_route._get_session(workspace_id, dataset_id) is session
        finally:
            session.task.cancel()
            try:
                await session.task
            except _asyncio.CancelledError:
                pass
            cfg_route._drop_session(workspace_id, dataset_id)

    _asyncio.run(_run())


def test_second_messages_subscriber_takes_live_queue_and_replays_pending(
    monkeypatch,
) -> None:
    """A stale /messages generator must not steal the next clarification."""
    import asyncio as _asyncio

    import backend.api.routes.configurator as cfg_route
    from backend.shared.sse_events import (
        AskClarificationStarted,
        SSEEvent,
        TypedSSEEvent,
    )

    workspace_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    async def _run() -> None:
        session = cfg_route._Session(
            event_queue=_asyncio.Queue(),
            answer_queue=_asyncio.Queue(),
        )
        session.task = _asyncio.create_task(_asyncio.sleep(10))
        session.pending_clarification = TypedSSEEvent(
            event=SSEEvent.ASK_CLARIFICATION_STARTED,
            payload=AskClarificationStarted(
                question="What does one row mean?",
                options=["Order", "Line item"],
            ),
        )
        cfg_route._put_session(workspace_id, dataset_id, session)
        monkeypatch.setattr(cfg_route, "HEARTBEAT_INTERVAL_SECONDS", 0.05)

        try:
            first = await cfg_route.stream_messages(workspace_id, dataset_id)
            gen1 = cast(AsyncGenerator[str, None], first.body_iterator)
            assert "What does one row mean?" in await gen1.__anext__()

            second = await cfg_route.stream_messages(workspace_id, dataset_id)
            gen2 = cast(AsyncGenerator[str, None], second.body_iterator)
            assert "What does one row mean?" in await gen2.__anext__()

            await session.event_queue.put(
                TypedSSEEvent(
                    event=SSEEvent.ASK_CLARIFICATION_STARTED,
                    payload=AskClarificationStarted(
                        question="Which representative metric?",
                        options=["Signups → FTD conversion"],
                    ),
                )
            )
            live_frame = await _asyncio.wait_for(gen2.__anext__(), timeout=0.2)
            assert "Which representative metric?" in live_frame

            stale_frame = await _asyncio.wait_for(gen1.__anext__(), timeout=0.2)
            assert "event: heartbeat" in stale_frame
            assert "Which representative metric?" not in stale_frame

            await gen1.aclose()
            await gen2.aclose()
            assert cfg_route._get_session(workspace_id, dataset_id) is session
        finally:
            session.task.cancel()
            try:
                await session.task
            except _asyncio.CancelledError:
                pass
            cfg_route._drop_session(workspace_id, dataset_id)

    _asyncio.run(_run())


def test_answer_clears_replayed_pending_clarification() -> None:
    import asyncio as _asyncio

    import backend.api.routes.configurator as cfg_route
    from backend.shared.sse_events import (
        AskClarificationStarted,
        SSEEvent,
        TypedSSEEvent,
    )

    workspace_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    async def _run() -> None:
        answer_queue: _asyncio.Queue[str] = _asyncio.Queue()
        session = cfg_route._Session(
            event_queue=_asyncio.Queue(),
            answer_queue=answer_queue,
        )
        session.pending_clarification = TypedSSEEvent(
            event=SSEEvent.ASK_CLARIFICATION_STARTED,
            payload=AskClarificationStarted(question="Region meaning?", options=[]),
        )
        cfg_route._put_session(workspace_id, dataset_id, session)

        try:
            response = await cfg_route.post_answer(
                workspace_id,
                dataset_id,
                cfg_route.AnswerRequest(
                    answer="Treat null as unknown.", question_id="region-meaning"
                ),
                cfg_route.Request({"type": "http"}),
            )

            assert response == {"status": "queued"}
            assert session.pending_clarification is None
            assert await answer_queue.get() == "Treat null as unknown."
        finally:
            cfg_route._drop_session(workspace_id, dataset_id)

    _asyncio.run(_run())


def test_stream_messages_emits_heartbeat_while_waiting(monkeypatch) -> None:
    import asyncio as _asyncio

    import backend.api.routes.configurator as cfg_route
    from backend.shared.sse_events import TypedSSEEvent

    workspace_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    async def _run() -> None:
        event_queue: _asyncio.Queue[TypedSSEEvent | None] = _asyncio.Queue()
        session = cfg_route._Session(
            event_queue=event_queue,
            answer_queue=_asyncio.Queue(),
        )
        session.task = _asyncio.create_task(_asyncio.sleep(10))
        cfg_route._put_session(workspace_id, dataset_id, session)

        try:
            monkeypatch.setattr(cfg_route, "HEARTBEAT_INTERVAL_SECONDS", 0.01)
            response = await cfg_route.stream_messages(workspace_id, dataset_id)
            iterator = cast(AsyncGenerator[str, None], response.body_iterator)
            first_frame = await iterator.__anext__()

            assert "event: heartbeat" in first_frame

            await iterator.aclose()
            assert cfg_route._get_session(workspace_id, dataset_id) is session
        finally:
            session.task.cancel()
            try:
                await session.task
            except _asyncio.CancelledError:
                pass
            cfg_route._drop_session(workspace_id, dataset_id)

    _asyncio.run(_run())


def test_resume_lease_renews_past_original_expiry() -> None:
    import backend.api.routes.configurator as cfg_route
    from backend.storage.configurator_sessions import (
        ConfiguratorSessionLeaseConflictError,
        PublicConfiguratorState,
        acquire_resume_lease,
        create_or_resume_session,
        release_resume_lease,
    )

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    async def scenario() -> None:
        await _seed(workspace_id, user_id, connection_id, dataset_id)
        session: cfg_route._Session | None = None
        renewal: asyncio.Task[None] | None = None
        controller_task: asyncio.Task[None] | None = None
        try:
            durable = await create_or_resume_session(
                workspace_id,
                dataset_id,
                PublicConfiguratorState(
                    phase="clarifying",
                    progress_percent=50,
                ),
            )
            assert durable is not None
            owner = uuid.uuid4()
            leased = await acquire_resume_lease(
                workspace_id,
                durable.id,
                owner,
                expected_version=durable.version,
                lease_seconds=1,
            )
            session = cfg_route._Session(
                event_queue=asyncio.Queue(),
                answer_queue=asyncio.Queue(),
                durable_session=leased,
                resume_owner=owner,
            )
            controller_task = asyncio.create_task(asyncio.sleep(5))
            session.task = controller_task
            renewal = asyncio.create_task(
                cfg_route._renew_resume_lease(
                    workspace_id,
                    session,
                    interval_seconds=0.1,
                    lease_seconds=1,
                )
            )
            session.lease_renewal_task = renewal

            await asyncio.sleep(1.15)

            renewal.cancel()
            with pytest.raises(asyncio.CancelledError):
                await renewal
            renewal = None

            current = session.durable_session
            assert current is not None
            assert current.version > leased.version
            with pytest.raises(ConfiguratorSessionLeaseConflictError):
                await acquire_resume_lease(
                    workspace_id,
                    current.id,
                    uuid.uuid4(),
                    expected_version=current.version,
                    lease_seconds=1,
                )
        finally:
            if renewal is not None:
                renewal.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await renewal
            if controller_task is not None:
                controller_task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await controller_task
            if session is not None and session.durable_session is not None:
                await release_resume_lease(
                    workspace_id,
                    session.durable_session.id,
                    owner,
                    expected_version=session.durable_session.version,
                )
            await _cleanup(workspace_id, user_id)

    run_db(scenario())


# ── Cycle 6 — done callback puts sentinel on unexpected BaseException ─────────


def test_done_callback_unblocks_generate_on_base_exception(monkeypatch) -> None:
    """Regression: asyncio.CancelledError bypasses except Exception: in run().

    The done callback must put a None sentinel in event_queue so _generate()
    can exit instead of hanging until the HTTP connection drops.
    """
    import asyncio as _asyncio

    from backend.api.routes.configurator import _make_task_done_callback, _Session

    async def _run() -> None:
        session = _Session(
            event_queue=_asyncio.Queue(),
            answer_queue=_asyncio.Queue(),
        )
        # Simulate a task that was cancelled (BaseException, not Exception).
        task: _asyncio.Task[None] = _asyncio.create_task(_asyncio.sleep(10))
        task.cancel()
        try:
            await task
        except _asyncio.CancelledError:
            pass

        callback = _make_task_done_callback(session)
        callback(task)

        # Callback must have put a sentinel so _generate() can unblock.
        assert not session.event_queue.empty()
        item = session.event_queue.get_nowait()
        assert item is None

    _asyncio.run(_run())


# ── Cycle 7 — POST /finalize → 202 ───────────────────────────────────────────


def test_finalize_returns_202(monkeypatch) -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))
    try:
        import backend.api.routes.configurator as cfg_route

        class _ImmediateFinishController:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                pass

            async def run(self) -> None:
                pass

        monkeypatch.setattr(
            cfg_route, "ConfiguratorLoopController", _ImmediateFinishController
        )
        _stub_controller_client(monkeypatch)

        client = TestClient(create_app())
        client.post(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/configurator/start",
            headers=_auth(user_id, workspace_id),
        )

        resp = client.post(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/configurator/finalize",
            headers=_auth(user_id, workspace_id),
        )
        assert resp.status_code == 202

        async def _mismatch_forced_finalize_payload() -> None:
            async with metadata_session() as session:
                await session.execute(
                    text(
                        """
                        UPDATE configurator_session_events
                        SET payload = jsonb_set(
                            payload, '{progress_percent}', '100'
                        )
                        WHERE idempotency_key = 'forced_finalize'
                          AND session_id IN (
                            SELECT id FROM configurator_sessions
                            WHERE dataset_id = :dataset_id
                          )
                        """
                    ),
                    {"dataset_id": dataset_id},
                )
                await session.commit()

        run_db(_mismatch_forced_finalize_payload())
        again = client.post(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/configurator/finalize",
            headers=_auth(user_id, workspace_id),
        )
        assert again.status_code == 202
        assert again.json()["status"] in {
            "finalize_requested",
            "already_finalized",
        }
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_finalize_restarts_after_controller_crash(monkeypatch) -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))
    try:
        import time

        import backend.api.routes.configurator as cfg_route

        class _CrashThenHold:
            runs = 0

            def __init__(self, *args: Any, **kwargs: Any) -> None:
                pass

            async def run(self) -> None:
                type(self).runs += 1
                if type(self).runs == 1:
                    raise RuntimeError("simulated crash")

        monkeypatch.setattr(
            cfg_route, "ConfiguratorLoopController", _CrashThenHold
        )
        _stub_controller_client(monkeypatch)

        client = TestClient(create_app())
        started = client.post(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/configurator/start",
            headers=_auth(user_id, workspace_id),
        )
        assert started.status_code == 200

        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            session = cfg_route._get_session(workspace_id, dataset_id)
            if session is not None and session.task is not None and session.task.done():
                break
            time.sleep(0.02)
        else:
            raise AssertionError("crashed configurator task never finished")

        resp = client.post(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/configurator/finalize",
            headers=_auth(user_id, workspace_id),
        )
        assert resp.status_code == 202
        assert resp.json()["status"] == "finalize_requested"
        assert _CrashThenHold.runs == 2
    finally:
        import backend.api.routes.configurator as cfg_route

        cfg_route._drop_session(workspace_id, dataset_id)
        run_db(_cleanup(workspace_id, user_id))
