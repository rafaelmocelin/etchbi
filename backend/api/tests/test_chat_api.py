from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.api.app import create_app
from backend.api.routes.chat import derive_title
from backend.shared.config import get_settings
from backend.shared.db import get_engine, metadata_session


def _async(factory: Callable[..., Any]) -> Callable[..., Awaitable[Any]]:
    """The route awaits its builder; these doubles return their value directly."""

    async def build(*args: Any, **kwargs: Any) -> Any:
        return factory(*args, **kwargs)

    return build


def test_derive_title_preserves_acronyms_and_meaningful_punctuation() -> None:
    question = (
        "What was total revenue (CPA + RS + SLS + adjustments) for the last 30 days?"
    )

    assert derive_title(question) == question.rstrip("?")


def test_existing_canvas_offers_undo_and_shows_the_views() -> None:
    """With a report: memory + undo are offered here, edit_report by the loop; the
    structural tools are not; the Working surface lists the views."""
    from backend.agents.answer_loop import AnswerLoop
    from backend.api.routes.chat import MessageRequest, _canvas_tools_for_turn
    from backend.kept_answers.keep import ensure_conversation_report
    from backend.storage.conversations import create_conversation
    from backend.storage.datasets import get as get_dataset

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))
    try:
        conversation = run_db(create_conversation(workspace_id, dataset_id))
        dataset = run_db(get_dataset(workspace_id, dataset_id))
        assert dataset is not None
        payload = MessageRequest(content="Rename the report")

        specs, _handler, state = run_db(
            _canvas_tools_for_turn(
                workspace_id=workspace_id,
                conversation_id=conversation.id,
                user_id=user_id,
                payload=payload,
                dataset=dataset,
            )
        )
        names = [spec["toolSpec"]["name"] for spec in specs]
        assert names == ["record_memory", "forget_memory"]
        assert state == ""
        without_report = [
            tool["toolSpec"]["name"]
            for tool in AnswerLoop._tool_config(specs, editing=False)["tools"]
        ]
        assert without_report == [
            "record_memory",
            "forget_memory",
            "run_sql",
            "submit_answer",
            "submit_report",
        ]

        run_db(
            ensure_conversation_report(
                workspace_id,
                conversation_id=conversation.id,
                dataset_id=dataset_id,
                created_by=user_id,
            )
        )
        specs, _handler, state = run_db(
            _canvas_tools_for_turn(
                workspace_id=workspace_id,
                conversation_id=conversation.id,
                user_id=user_id,
                payload=payload,
                dataset=dataset,
            )
        )
        names = [spec["toolSpec"]["name"] for spec in specs]
        assert names == ["record_memory", "forget_memory", "undo_last_operation"]
        # The structural tools are the canvas's, and edit_report replaces the
        # rest; no per-view construction tools either.
        assert not {
            "retitle",
            "remove_tile",
            "swap_widget",
            "add_heading",
            "propose_report",
            "add_tile",
            "edit_tile",
        } & set(names)
        with_report = [
            tool["toolSpec"]["name"]
            for tool in AnswerLoop._tool_config(specs, editing=True)["tools"]
        ]
        assert with_report == [
            "record_memory",
            "forget_memory",
            "run_sql",
            "submit_answer",
            "submit_report",
            "edit_report",
            "undo_last_operation",
        ]
        assert state.startswith('Report "')
    finally:
        run_db(_cleanup(workspace_id, user_id))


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
    role: str = "member",
    dataset_grant: tuple[bool, bool] | None = (True, True),
    semantic_layer: str = '{"grain":"daily"}',
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Chat API', 'chat-api', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Chat User', 'x')"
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
                    :ws,
                    :conn,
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
                "ws": workspace_id,
                "conn": connection_id,
                "semantic_layer": semantic_layer,
                "profiling": '{"row_count":31}',
                "starter_questions": '["What changed last month?"]',
            },
        )
        if dataset_grant is not None:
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
                        :can_view,
                        :can_chat
                    )
                    """
                ),
                {
                    "dataset_id": dataset_id,
                    "user_id": user_id,
                    "workspace_id": workspace_id,
                    "can_view": dataset_grant[0],
                    "can_chat": dataset_grant[1],
                },
            )
        await session.commit()


async def _cleanup(workspace_id: uuid.UUID, user_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM dataset_members WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text(
                """
                DELETE FROM conversation_turns
                WHERE conversation_id IN (
                    SELECT id FROM conversations WHERE workspace_id = :ws
                )
                """
            ),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM conversations WHERE workspace_id = :ws"),
            {"ws": workspace_id},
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
            text("DELETE FROM workspace_members WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :ws"), {"ws": workspace_id}
        )
        await session.execute(text("DELETE FROM users WHERE id = :id"), {"id": user_id})
        await session.commit()


async def _read_turns(conversation_id: uuid.UUID) -> list[dict[str, Any]]:
    async with metadata_session() as session:
        rows = await session.execute(
            text(
                """
                SELECT
                    id,
                    sequence,
                    role,
                    content,
                    sql_runs,
                    widget_spec,
                    visuals,
                    operation_ids,
                    thinking_trace,
                    follow_ups,
                    state
                FROM conversation_turns
                WHERE conversation_id = :conversation_id
                ORDER BY sequence ASC
                """
            ),
            {"conversation_id": conversation_id},
        )
        return [dict(row) for row in rows.mappings()]


def _auth(user_id: uuid.UUID, workspace_id: uuid.UUID) -> dict[str, str]:
    return {"x-user-id": str(user_id), "x-workspace-id": str(workspace_id)}


def _sse_frames(body: str) -> list[tuple[str, dict[str, Any]]]:
    frames: list[tuple[str, dict[str, Any]]] = []
    for chunk in body.strip().split("\n\n"):
        lines = chunk.splitlines()
        frames.append((lines[0].removeprefix("event: "), json.loads(lines[1][6:])))
    return frames


def _assert_done_matches_keep(
    payload: dict[str, Any],
    *,
    workspace_id: uuid.UUID,
    turn_id: uuid.UUID,
    state: str,
) -> None:
    from backend.kept_answers.eligibility import evaluate_keep_eligibility
    from backend.kept_answers.visual_view import visual_keep_payload
    from backend.storage.conversations import get_turn

    resolved_id = turn_id if isinstance(turn_id, uuid.UUID) else uuid.UUID(str(turn_id))
    stored = run_db(get_turn(workspace_id, resolved_id))
    assert stored is not None
    decision = evaluate_keep_eligibility(stored)
    expected: dict[str, Any] = {
        "turn_id": str(resolved_id),
        "state": state,
        "keep_eligible": decision.eligible,
        "visual_keep": {
            visual_id: item.model_dump()
            for visual_id, item in visual_keep_payload(stored).items()
        },
    }
    if not decision.eligible:
        expected["keep_ineligible_reason"] = decision.reason
    assert payload == expected


def test_done_for_assistant_turn_matches_keep_eligibility() -> None:
    import dataclasses
    from datetime import UTC, datetime

    from backend.api.routes.chat import _done_for_assistant_turn
    from backend.kept_answers.eligibility import evaluate_keep_eligibility
    from backend.storage.conversations import StoredConversationTurn

    sql_run: dict[str, object] = {
        "sql": "SELECT 0.0036 AS rate, 0.0026 AS prior_rate",
        "designated": True,
        "result_sample": [{"rate": 0.0036, "prior_rate": 0.0026}],
    }
    turn = StoredConversationTurn(
        id=uuid.uuid4(),
        conversation_id=uuid.uuid4(),
        sequence=1,
        role="assistant",
        content="Conversion was 0.36%.",
        sql_runs=[sql_run],
        widget_spec={
            "widget": "single_number",
            "version": 1,
            "eyebrow": "Conversion",
            "label": "Click-to-FTD conversion rate",
            "value": "0.36%",
            "value_key": "rate",
            "format": "percent",
        },
        semantic_layer_version="semantic-v1",
        context_policy_version="quality-v1",
        seeded_from_pin_id=None,
        seeded_mode=None,
        thinking_trace=[],
        follow_ups=[],
        state="complete",
        origin=None,
        created_at=datetime.now(UTC),
    )
    decision = evaluate_keep_eligibility(turn)
    payload = _done_for_assistant_turn(turn)
    assert decision.eligible is True
    assert payload.keep_eligible is True
    assert payload.keep_ineligible_reason is None
    assert payload.turn_id == turn.id
    assert payload.state == "complete"
    operation_id = uuid.uuid4()
    receipted_payload = _done_for_assistant_turn(
        dataclasses.replace(turn, operation_ids=[operation_id])
    )
    assert receipted_payload.operation_ids == [operation_id]

    # A supporting visual has its own decision, apart from the answer's.
    with_visuals = dataclasses.replace(
        turn,
        content="[[visual:answer]]\n\nBy week.\n\n[[visual:weekly]]",
        sql_runs=[
            {**sql_run, "query_id": "q-answer"},
            {
                "query_id": "q-weekly",
                "sql": "SELECT 0 AS rate WHERE false",
                "designated": True,
                "row_count": 0,
                "result_sample": [],
            },
        ],
        visuals=[
            {
                "id": "answer",
                "title": "Rate",
                "sql": "SELECT 1",
                "chart": {},
                "query_id": "q-answer",
                "widget_spec": turn.widget_spec,
            },
            {
                "id": "weekly",
                "title": "Weekly rate",
                "sql": "SELECT 0 AS rate WHERE false",
                "chart": {},
                "query_id": "q-weekly",
                "widget_spec": turn.widget_spec,
            },
        ],
    )
    visual_payload = _done_for_assistant_turn(with_visuals)
    assert visual_payload.keep_eligible is True
    assert visual_payload.visual_keep is not None
    assert visual_payload.visual_keep["answer"] == {"eligible": True, "reason": None}
    assert visual_payload.visual_keep["weekly"]["eligible"] is False
    assert visual_payload.visual_keep["weekly"]["reason"]

    unfinished = dataclasses.replace(turn, state="incomplete")
    unfinished_payload = _done_for_assistant_turn(unfinished)
    assert unfinished_payload.keep_eligible is False
    assert unfinished_payload.keep_ineligible_reason
    assert unfinished_payload.state == "incomplete"


def _post_message(
    client: TestClient,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    dataset_id: uuid.UUID,
    content: str,
    conversation_id: uuid.UUID | None = None,
    request_id: uuid.UUID | None = None,
) -> tuple[uuid.UUID, list[tuple[str, dict[str, Any]]]]:
    """Post one message (creating the conversation first) and read its frames."""
    if conversation_id is None:
        create_response = client.post(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/conversations",
            headers=_auth(user_id, workspace_id),
        )
        assert create_response.status_code == 201
        conversation_id = uuid.UUID(create_response.json()["id"])
    with client.stream(
        "POST",
        f"/api/workspaces/{workspace_id}/conversations/{conversation_id}/messages",
        headers=_auth(user_id, workspace_id),
        json={
            "content": content,
            **({"request_id": str(request_id)} if request_id is not None else {}),
        },
    ) as response:
        body = "".join(response.iter_text())
    assert response.status_code == 200
    return conversation_id, _sse_frames(body)


def _submit_turn(**fields: Any) -> Any:
    """A `submit_answer` turn. `sql` (with optional `chart` and `title`) is the
    answer visual, placed after the text; pass `visuals=` for the full contract."""
    from backend.agents.model_client import ToolCall, TurnResponse

    sql = fields.pop("sql", None)
    if sql is not None:
        visual: dict[str, Any] = {"id": "answer", "sql": sql}
        for key in ("chart", "title"):
            if key in fields:
                visual[key] = fields.pop(key)
        fields["visuals"] = [visual]
        fields["markdown"] = f"{fields['markdown']}\n\n[[visual:answer]]"

    return TurnResponse(
        text="",
        tool_calls=[
            ToolCall(tool_use_id="submit-1", name="submit_answer", input=fields)
        ],
        stop_reason="tool_use",
    )


def _sql_turn(sql: str, purpose: str = "Explore") -> Any:
    from backend.agents.model_client import ToolCall, TurnResponse

    return TurnResponse(
        text="",
        tool_calls=[
            ToolCall(
                tool_use_id="sql-1",
                name="run_sql",
                input={"sql": sql, "purpose": purpose},
            )
        ],
        stop_reason="tool_use",
    )


async def _read_answer_columns(turn_id: uuid.UUID) -> dict[str, Any]:
    async with metadata_session() as session:
        row = await session.execute(
            text(
                "SELECT semantic_layer_version,"
                " context_policy_version FROM conversation_turns WHERE id = :id"
            ),
            {"id": turn_id},
        )
        return dict(row.mappings().one())


@pytest.mark.parametrize("controller_exception", [False, True])
def test_stream_message_persists_an_incomplete_answer_on_failure(
    monkeypatch: pytest.MonkeyPatch,
    controller_exception: bool,
) -> None:
    from backend.agents.answer_loop import FAILED_TURN_MESSAGE
    from backend.agents.tests.doubles import StubPool

    class RaisingInsightClient:
        async def invoke_turn(
            self,
            *,
            system: list[dict[str, Any]],
            messages: list[dict[str, Any]],
            purpose: str,
            conversation_id: str | None = None,
        ) -> Any:
            del system, messages, purpose, conversation_id
            raise RuntimeError("model interrupted")

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        import backend.api.routes.chat as chat_route

        monkeypatch.setattr(
            chat_route,
            "build_insight_client",
            _async(lambda ws: RaisingInsightClient()),
        )
        monkeypatch.setattr(chat_route, "build_customer_pool", lambda: StubPool())
        if controller_exception:

            async def fail_controller(self: Any, question: str, *, purpose: str) -> Any:
                del self, question, purpose
                raise RuntimeError("controller interrupted")

            monkeypatch.setattr(
                cast(Any, chat_route).AnswerLoop, "run", fail_controller
            )

        conversation_id, frames = _post_message(
            TestClient(create_app()),
            workspace_id,
            user_id,
            dataset_id,
            "What changed?",
        )

        if controller_exception:
            assert [name for name, _payload in frames] == ["error"]
        else:
            assert [name for name, _payload in frames] == ["prose_chunk", "done"]
        turns: list[dict[str, Any]] = run_db(_read_turns(conversation_id))
        assert len(turns) == 2
        assert turns[1]["role"] == "assistant"
        assert turns[1]["content"] == FAILED_TURN_MESSAGE
        assert turns[1]["state"] == "incomplete"
        if not controller_exception:
            _assert_done_matches_keep(
                frames[-1][1],
                workspace_id=workspace_id,
                turn_id=turns[1]["id"],
                state="incomplete",
            )
    finally:
        run_db(_cleanup(workspace_id, user_id))


@pytest.mark.parametrize("asgi_spec_version", ["2.3", "2.4", "2.3-no-first-frame"])
def test_sse_disconnect_chat_controller_lifecycle(
    monkeypatch: pytest.MonkeyPatch,
    asgi_spec_version: str,
) -> None:
    """Compare provider cancellation across Starlette's two ASGI branches.

    This drives the ASGI app directly so both receive- and send-side disconnects
    are deterministic. The model pauses after starting its second call; the
    test releases it only after proving the accepted placeholder survives.
    """
    from backend.agents.model_client import ToolCall, TurnResponse
    from backend.agents.tests.doubles import StubPool

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    async def exercise_disconnect() -> tuple[uuid.UUID, bool, int, bool, int, int, str]:
        import backend.api.routes.chat as chat_route

        model_step = TurnResponse(
            text="I am checking the result.",
            tool_calls=[
                ToolCall(
                    tool_use_id="sql-1",
                    name="run_sql",
                    input={
                        "sql": "SELECT SUM(revenue) AS total FROM public.orders",
                        "purpose": "Check",
                    },
                )
            ],
            stop_reason="tool_use",
        )
        model_answer = _submit_turn(
            markdown="The total is one.",
            sql="SELECT SUM(revenue) AS total FROM public.orders",
        )
        second_call_started = asyncio.Event()
        first_call_started = asyncio.Event()
        release_first_call = asyncio.Event()
        release_second_call = asyncio.Event()
        provider_call_cancelled = asyncio.Event()
        disconnect_send_failed = asyncio.Event()

        class PausingInsightClient:
            calls = 0
            cancelled = False

            async def invoke_turn(
                self,
                *,
                system: list[dict[str, Any]],
                messages: list[dict[str, Any]],
                purpose: str,
                conversation_id: str | None = None,
            ) -> Any:
                del system, messages, purpose, conversation_id
                self.calls += 1
                if self.calls == 1:
                    first_call_started.set()
                    if asgi_spec_version == "2.3-no-first-frame":
                        await release_first_call.wait()
                    return model_step
                second_call_started.set()
                try:
                    await release_second_call.wait()
                except asyncio.CancelledError:
                    self.cancelled = True
                    provider_call_cancelled.set()
                    raise
                return model_answer

        client = PausingInsightClient()
        monkeypatch.setattr(
            chat_route, "build_insight_client", _async(lambda _ws: client)
        )
        monkeypatch.setattr(
            chat_route,
            "build_customer_pool",
            lambda: StubPool([{"total": 1}]),
        )

        conversation = await chat_route.create_dataset_conversation(
            workspace_id,
            dataset_id,
            cast(Any, _FakeRequest(user_id)),
        )
        app = create_app()
        body = json.dumps({"content": "What is one?"}).encode()
        request_sent = False
        body_chunks = 0

        async def receive() -> dict[str, Any]:
            nonlocal request_sent
            if not request_sent:
                request_sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            if asgi_spec_version == "2.3-no-first-frame":
                disconnect_send_failed.set()
                return {"type": "http.disconnect"}
            if asgi_spec_version == "2.3":
                await disconnect_send_failed.wait()
                return {"type": "http.disconnect"}
            await asyncio.Future()
            raise AssertionError("unreachable")

        async def send(message: dict[str, Any]) -> None:
            nonlocal body_chunks
            if message["type"] == "http.response.body" and message.get("body"):
                body_chunks += 1
                disconnect_send_failed.set()
                if asgi_spec_version == "2.4":
                    raise OSError("simulated client disconnect")

        request_path = (
            f"/api/workspaces/{workspace_id}/conversations/{conversation.id}/messages"
        )
        scope = {
            "type": "http",
            "asgi": {
                "version": "3.0",
                "spec_version": asgi_spec_version.removesuffix("-no-first-frame"),
            },
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": request_path,
            "raw_path": request_path.encode(),
            "query_string": b"",
            "root_path": "",
            "headers": [
                (b"x-user-id", str(user_id).encode()),
                (b"x-workspace-id", str(workspace_id).encode()),
                (b"content-type", b"application/json"),
            ],
            "client": ("127.0.0.1", 12345),
            "server": ("test", 80),
            "state": {},
            "extensions": {},
        }
        request_task = asyncio.create_task(cast(Any, app)(scope, receive, send))
        if asgi_spec_version == "2.3-no-first-frame":
            await asyncio.wait_for(first_call_started.wait(), timeout=5)
        else:
            await asyncio.wait_for(second_call_started.wait(), timeout=5)
        await asyncio.wait_for(disconnect_send_failed.wait(), timeout=5)
        accepted_turns = await _read_turns(conversation.id)
        assert len(accepted_turns) == 2
        assert accepted_turns[1]["role"] == "assistant"
        assert accepted_turns[1]["state"] == "streaming"
        assistant_turn_id = str(accepted_turns[1]["id"])
        # Let response-generator teardown propagate, if it does, before
        # checking the provider task. The gate keeps completion deterministic.
        try:
            await asyncio.wait_for(provider_call_cancelled.wait(), timeout=0.1)
        except TimeoutError:
            pass
        was_cancelled_at_disconnect = client.cancelled
        if asgi_spec_version == "2.3-no-first-frame":
            release_first_call.set()
            await asyncio.wait_for(second_call_started.wait(), timeout=5)
            release_second_call.set()
        else:
            release_second_call.set()
        try:
            await request_task
        except BaseException as exc:
            # Starlette surfaces an ASGI send OSError as ClientDisconnect.
            assert exc.__class__.__name__ in {
                "ClientDisconnect",
                "OSError",
                "ExceptionGroup",
            }
        # Give a detached controller a bounded chance to complete its second
        # model step and persist. This is condition-based; it is not a timing
        # assumption about model latency.
        final_turn_count = 0
        final_state = ""
        for _ in range(50):
            final_turns = await _read_turns(conversation.id)
            final_turn_count = len(final_turns)
            final_state = str(final_turns[-1]["state"]) if final_turns else ""
            if (
                final_turn_count == 2
                and str(final_turns[-1]["id"]) == assistant_turn_id
                and final_state == "complete"
            ):
                break
            await asyncio.sleep(0.01)
        return (
            conversation.id,
            was_cancelled_at_disconnect,
            body_chunks,
            client.cancelled,
            client.calls,
            final_turn_count,
            assistant_turn_id,
        )

    try:

        class _FakeRequest:
            def __init__(self, actor_id: uuid.UUID) -> None:
                self.state = type("State", (), {"user_id": actor_id})()

        (
            conversation_id,
            was_cancelled,
            body_chunks,
            cancelled_after_teardown,
            model_calls,
            final_turn_count,
            assistant_turn_id,
        ) = asyncio.run(exercise_disconnect())
        turns = run_db(_read_turns(conversation_id))
        if asgi_spec_version == "2.3-no-first-frame":
            assert body_chunks == 0
        else:
            assert body_chunks >= 1
        assert was_cancelled is False
        assert final_turn_count == 2 and len(turns) == 2, (
            f"turns={len(turns)}, cancelled_after_teardown={cancelled_after_teardown}, "
            f"model_calls={model_calls}, final_turn_count={final_turn_count}"
        )
        assert [turn["role"] for turn in turns] == ["user", "assistant"]
        assert str(turns[-1]["id"]) == assistant_turn_id
        assert turns[-1]["content"] == "The total is one.\n\n[[visual:answer]]"
        assert turns[-1]["state"] == "complete"
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_create_conversation_and_stream_one_answer_end_to_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.agents.tests.doubles import FakeInsightClient, StubPool

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))
    sql = "SELECT day, revenue FROM orders"

    try:
        import backend.api.routes.chat as chat_route

        monkeypatch.setattr(
            chat_route,
            "build_insight_client",
            _async(
                lambda ws: FakeInsightClient(
                    [
                        _sql_turn(sql, "Inspect daily revenue trend"),
                        _submit_turn(
                            markdown="Revenue accelerated in the final week.",
                            sql=sql,
                            title="Revenue by day",
                            chart={"type": "line", "x": "day", "y": ["revenue"]},
                        ),
                    ]
                )
            ),
        )
        monkeypatch.setattr(
            chat_route,
            "build_customer_pool",
            lambda: StubPool(
                rows=[
                    {"day": "2026-04-01", "revenue": 123},
                    {"day": "2026-04-02", "revenue": 156},
                ]
            ),
        )

        conversation_id, frames = _post_message(
            TestClient(create_app()),
            workspace_id,
            user_id,
            dataset_id,
            "How did revenue trend last month?",
        )

        assert [name for name, _payload in frames] == [
            "query_started",
            "query_completed",
            "prose_chunk",
            "widget",
            "done",
        ]
        turns: list[dict[str, Any]] = run_db(_read_turns(conversation_id))
        assert len(turns) == 2
        assert turns[0]["sequence"] == 0
        assert turns[0]["role"] == "user"
        assert turns[0]["content"] == "How did revenue trend last month?"
        assistant = turns[1]
        assert assistant["sequence"] == 1
        assert assistant["role"] == "assistant"
        assert assistant["content"] == (
            "Revenue accelerated in the final week.\n\n[[visual:answer]]"
        )
        assert assistant["state"] == "complete"
        assert assistant["widget_spec"]["widget"] == "time_trend"
        assert assistant["widget_spec"]["title"] == "Revenue by day"
        # The turn keeps the answer visual's spec, and the visuals in order.
        [visual] = assistant["visuals"]
        assert visual["id"] == "answer"
        assert visual["sql"] == sql
        assert visual["widget_spec"] == assistant["widget_spec"]
        assert visual["query_id"] == assistant["sql_runs"][0]["query_id"]
        [widget] = [payload for name, payload in frames if name == "widget"]
        assert widget["visual_id"] == "answer"
        assert widget["spec"] == assistant["widget_spec"]
        assert assistant["thinking_trace"] == []
        assert assistant["sql_runs"][0]["row_count"] == 2
        assert assistant["sql_runs"][0]["designated"] is True
        columns = run_db(_read_answer_columns(assistant["id"]))
        assert columns["semantic_layer_version"]
        assert columns["context_policy_version"] == "answer-v1"
        assert frames[-1][1]["keep_eligible"] is True
        _assert_done_matches_keep(
            frames[-1][1],
            workspace_id=workspace_id,
            turn_id=assistant["id"],
            state="complete",
        )
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_authenticated_submission_replay_returns_durable_answer_without_duplicate_turns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.agents.tests.doubles import FakeInsightClient, StubPool

    workspace_id, user_id, connection_id, dataset_id = (
        uuid.uuid4(),
        uuid.uuid4(),
        uuid.uuid4(),
        uuid.uuid4(),
    )
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))
    sql = "SELECT day, revenue FROM orders"
    try:
        import backend.api.routes.chat as chat_route

        model = FakeInsightClient(
            [
                _sql_turn(sql),
                _submit_turn(
                    markdown="Revenue rose through the month.",
                    sql=sql,
                    title="Revenue by day",
                    chart={"type": "line", "x": "day", "y": ["revenue"]},
                ),
            ]
        )
        monkeypatch.setattr(
            chat_route, "build_insight_client", _async(lambda ws: model)
        )
        monkeypatch.setattr(
            chat_route,
            "build_customer_pool",
            lambda: StubPool(rows=[{"day": "2026-04-01", "revenue": 123}]),
        )
        client = TestClient(create_app())
        create_response = client.post(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/conversations",
            headers=_auth(user_id, workspace_id),
        )
        assert create_response.status_code == 201
        conversation_id = create_response.json()["id"]
        request_id = str(uuid.uuid4())
        request_body = {"content": "How did revenue trend?", "request_id": request_id}
        path = (
            f"/api/workspaces/{workspace_id}/conversations/{conversation_id}/messages"
        )

        def post() -> list[tuple[str, dict[str, Any]]]:
            with client.stream(
                "POST", path, headers=_auth(user_id, workspace_id), json=request_body
            ) as response:
                assert response.status_code == 200
                body = "".join(response.iter_text())
            return _sse_frames(body)

        original_frames = post()
        replay_frames = post()
        assert [name for name, _payload in replay_frames] == ["done"]
        assert "keep_eligible" not in replay_frames[0][1]

        turns = run_db(_read_turns(uuid.UUID(conversation_id)))
        assert len(turns) == 2
        answer = turns[1]
        assert answer["content"] == (
            "Revenue rose through the month.\n\n[[visual:answer]]"
        )
        assert answer["sql_runs"][0]["sql"] == sql
        assert answer["widget_spec"]["title"] == "Revenue by day"
        assert answer["visuals"][0]["widget_spec"] == answer["widget_spec"]
        assert original_frames[-1][0] == "done"
        assert len(model.calls) == 2
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_setup_failure_after_reservation_persists_terminal_answer_for_replay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_id, user_id, connection_id, dataset_id = (
        uuid.uuid4(),
        uuid.uuid4(),
        uuid.uuid4(),
        uuid.uuid4(),
    )
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))
    try:
        import backend.api.routes.chat as chat_route
        from backend.storage.conversations import create_conversation

        conversation = run_db(create_conversation(workspace_id, dataset_id))

        async def fail_setup(**kwargs: Any) -> Any:
            raise RuntimeError("injected setup failure")

        monkeypatch.setattr(chat_route, "_canvas_tools_for_turn", fail_setup)
        client = TestClient(create_app(), raise_server_exceptions=False)
        request_id = str(uuid.uuid4())
        request_body = {"content": "Show revenue", "request_id": request_id}
        path = (
            f"/api/workspaces/{workspace_id}/conversations/{conversation.id}/messages"
        )
        failed = client.post(
            path, headers=_auth(user_id, workspace_id), json=request_body
        )
        assert failed.status_code == 500
        replay = client.post(
            path, headers=_auth(user_id, workspace_id), json=request_body
        )
        assert replay.status_code == 200
        frames = _sse_frames(replay.text)
        assert [name for name, _payload in frames] == ["done"]
        assert frames[0][1]["state"] == "incomplete"

        turns = run_db(_read_turns(conversation.id))
        assert len(turns) == 2
        assert turns[1]["state"] == "incomplete"
        assert turns[1]["content"]
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_stale_streaming_submission_replay_returns_recoverable_terminal_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_id, user_id, connection_id, dataset_id = (
        uuid.uuid4(),
        uuid.uuid4(),
        uuid.uuid4(),
        uuid.uuid4(),
    )
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))
    try:
        import backend.api.routes.chat as chat_route
        from backend.api.routes.chat import MessageRequest
        from backend.storage.conversations import (
            AssistantTurnDraft,
            UserTurnDraft,
            create_conversation,
        )
        from backend.storage.message_submissions import (
            message_body_hash,
            reserve_message_submission,
        )

        conversation = run_db(create_conversation(workspace_id, dataset_id))
        request_id = uuid.uuid4()
        content = "Show revenue"
        body = MessageRequest(content=content, request_id=request_id).model_dump(
            mode="json", exclude={"request_id"}
        )

        async def reserve_stale_turn() -> uuid.UUID:
            reserved = await reserve_message_submission(
                workspace_id,
                conversation.id,
                request_id,
                message_body_hash(body),
                UserTurnDraft(content=content),
                AssistantTurnDraft(
                    content=None,
                    sql_runs=[],
                    widget_spec=None,
                    thinking_trace=[],
                    state="streaming",
                ),
            )
            assert reserved is not None
            async with metadata_session() as session:
                await session.execute(
                    text(
                        "UPDATE conversation_turns SET created_at = "
                        "now() - interval '1 day' "
                        "WHERE id = :turn_id"
                    ),
                    {"turn_id": reserved.assistant_turn.id},
                )
                await session.commit()
            return reserved.assistant_turn.id

        assistant_turn_id = run_db(reserve_stale_turn())
        monkeypatch.setattr(chat_route, "_STALE_CHAT_REPLAY_AFTER_SECONDS", 0)
        monkeypatch.setattr(
            chat_route,
            "_canvas_tools_for_turn",
            lambda **kwargs: pytest.fail("replay must not initialize a controller"),
        )
        client = TestClient(create_app())
        response = client.post(
            f"/api/workspaces/{workspace_id}/conversations/{conversation.id}/messages",
            headers=_auth(user_id, workspace_id),
            json={"content": content, "request_id": str(request_id)},
        )
        assert response.status_code == 200
        frames = _sse_frames(response.text)
        assert [name for name, _payload in frames] == ["done"]
        assert frames[0][1]["state"] == "incomplete"
        turns = run_db(_read_turns(conversation.id))
        assistant = next(turn for turn in turns if turn["id"] == assistant_turn_id)
        assert assistant["state"] == "incomplete"
        assert assistant["content"]
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_a_report_is_built_in_the_chat_turn_and_viewed_for_other_periods(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.agents.model_client import ToolCall, TurnResponse
    from backend.agents.tests.doubles import FakeInsightClient, StubPool

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id, role="admin"))
    slot_sql = (
        "SELECT SUM(revenue) FILTER (WHERE day >= {{period_start}} "
        "AND day < {{period_end}}) AS cur, "
        "SUM(revenue) FILTER (WHERE day >= {{previous_start}} "
        "AND day < {{previous_end}}) AS prev FROM orders"
    )
    report_call = TurnResponse(
        text="",
        tool_calls=[
            ToolCall(
                tool_use_id="report-1",
                name="submit_report",
                input={
                    "markdown": "Revenue rose 10% in August.",
                    "period": {
                        "kind": "fixed",
                        "start": "2026-08-01",
                        "end": "2026-09-01",
                    },
                    "views": [
                        {
                            "title": "Revenue, August vs July",
                            "sql": slot_sql,
                            "reading": "Revenue rose 10% from July.",
                            "chart": {
                                "type": "number",
                                "y": ["cur"],
                                "compare": "prev",
                            },
                        }
                    ],
                },
            )
        ],
        stop_reason="tool_use",
    )
    pool = StubPool(rows=[{"cur": 110, "prev": 100}])
    try:
        import backend.api.routes.chat as chat_route
        import backend.api.routes.dashboards as dashboards_route

        monkeypatch.setattr(
            chat_route,
            "build_insight_client",
            _async(lambda ws: FakeInsightClient([report_call])),
        )
        monkeypatch.setattr(chat_route, "build_customer_pool", lambda: pool)
        monkeypatch.setattr(dashboards_route, "build_customer_pool", lambda: pool)

        client = TestClient(create_app())
        request_id = uuid.uuid4()
        conversation_id, frames = _post_message(
            client,
            workspace_id,
            user_id,
            dataset_id,
            "Build an August report",
            request_id=request_id,
        )
        replay_conversation, replay_frames = _post_message(
            client,
            workspace_id,
            user_id,
            dataset_id,
            "Build an August report",
            conversation_id=conversation_id,
            request_id=request_id,
        )
        assert replay_conversation == conversation_id
        assert [name for name, _payload in replay_frames] == ["done"]
        assert replay_frames[0][1]["operation_ids"] == [frames[2][1]["operation_id"]]

        names = [name for name, _payload in frames]
        assert names == [
            "query_started",
            "query_completed",
            "dashboard_op_applied",
            "prose_chunk",
            "done",
        ]
        assert frames[2][1]["op"] == "report_built"
        assert frames[2][1]["undoable"] is True
        assert "DATE '2026-08-01'" in pool.calls[0][0]
        turns: list[dict[str, Any]] = run_db(_read_turns(conversation_id))
        assistant = turns[-1]
        assert assistant["content"] == "Revenue rose 10% in August."
        assert assistant["operation_ids"] == [uuid.UUID(frames[2][1]["operation_id"])]
        assert assistant["widget_spec"] is None
        assert assistant["sql_runs"][0]["designated"] is True
        assert assistant["sql_runs"][0]["view_index"] == 0

        # The report is on the conversation, with the view's slot SQL saved.
        report = run_db(_read_report(workspace_id, conversation_id))
        assert report["controls"]["period"]["start"] == "2026-08-01"
        tile_id = report["layout"][0]["i"]
        headers = _auth(user_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}/dashboards/{report['id']}"

        hydrated = client.get(base, headers=headers).json()
        tile = hydrated["layout"][0]
        assert tile["period_applies"] is True
        assert tile["period_compares"] is True
        assert tile["reading_label"]["period_start"] == "2026-08-01"
        assert tile["reading"]
        assert hydrated["controls"]["period"]["end"] == "2026-09-01"

        default = client.get(f"{base}/tiles/{tile_id}/data", headers=headers).json()
        assert default["period_applies"] is True
        assert default["reading_matches"] is True
        assert default["window"]["previous_start"] == "2026-07-01"
        assert "DATE '2026-08-01'" in default["executed_sql"]

        calls_before = len(pool.calls)
        march = client.get(
            f"{base}/tiles/{tile_id}/data",
            params={"date_range": "2026-03-01:2026-03-31"},
            headers=headers,
        ).json()
        assert len(pool.calls) == calls_before + 1
        assert march["window"] == {
            "period_start": "2026-03-01",
            "period_end": "2026-04-01",
            "previous_start": "2026-02-01",
            "previous_end": "2026-03-01",
        }
        assert march["reading_matches"] is False
        assert "DATE '2026-03-01'" in march["executed_sql"]
        assert "DATE '2026-02-01'" in march["executed_sql"]
    finally:
        run_db(_cleanup(workspace_id, user_id))


async def _read_report(
    workspace_id: uuid.UUID, conversation_id: uuid.UUID
) -> dict[str, Any]:
    async with metadata_session() as session:
        row = await session.execute(
            text(
                "SELECT id, layout, controls FROM dashboards"
                " WHERE workspace_id = :ws AND authoring_conversation_id = :c"
            ),
            {"ws": workspace_id, "c": conversation_id},
        )
        return dict(row.mappings().one())


def test_create_conversation_and_stream_decimal_aggregate_answer_end_to_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.agents.tests.doubles import FakeInsightClient, StubPool

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))
    sql = "SELECT SUM(total_usd) AS total_revenue FROM orders"

    try:
        import backend.api.routes.chat as chat_route

        monkeypatch.setattr(
            chat_route,
            "build_insight_client",
            _async(
                lambda ws: FakeInsightClient(
                    [
                        _sql_turn(sql, "Calculate total revenue across all orders"),
                        _submit_turn(
                            markdown="Total revenue across all orders is $551.50.",
                            sql=sql,
                        ),
                    ]
                )
            ),
        )
        monkeypatch.setattr(
            chat_route,
            "build_customer_pool",
            lambda: StubPool(rows=[{"total_revenue": Decimal("551.50")}]),
        )

        conversation_id, frames = _post_message(
            TestClient(create_app()),
            workspace_id,
            user_id,
            dataset_id,
            "What is the total revenue across all orders?",
        )

        assert [name for name, _payload in frames] == [
            "query_started",
            "query_completed",
            "prose_chunk",
            "widget",
            "done",
        ]
        turns: list[dict[str, Any]] = run_db(_read_turns(conversation_id))
        assert turns[1]["content"] == (
            "Total revenue across all orders is $551.50.\n\n[[visual:answer]]"
        )
        assert turns[1]["state"] == "complete"
        # No chart suggestion: EtchBI draws a single number from the one-row result.
        assert turns[1]["widget_spec"]["widget"] == "single_number"
        assert turns[1]["sql_runs"][0]["result_sample"] == [{"total_revenue": "551.50"}]
        _assert_done_matches_keep(
            frames[-1][1],
            workspace_id=workspace_id,
            turn_id=turns[1]["id"],
            state="complete",
        )
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_a_markdown_table_answer_ships_exactly_as_the_model_wrote_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.agents.tests.doubles import FakeInsightClient, StubPool

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))
    markdown = (
        "**Europe** led March revenue.\n\n"
        "| Region | Revenue |\n| --- | ---: |\n| Europe | $120 |\n| Asia | $80 |"
    )
    sql = "SELECT region, revenue FROM orders"

    try:
        import backend.api.routes.chat as chat_route

        monkeypatch.setattr(
            chat_route,
            "build_insight_client",
            _async(
                lambda ws: FakeInsightClient([_submit_turn(markdown=markdown, sql=sql)])
            ),
        )
        monkeypatch.setattr(
            chat_route,
            "build_customer_pool",
            lambda: StubPool(
                rows=[
                    {"region": "Europe", "revenue": 120},
                    {"region": "Asia", "revenue": 80},
                ]
            ),
        )

        conversation_id, frames = _post_message(
            TestClient(create_app()),
            workspace_id,
            user_id,
            dataset_id,
            "Revenue by region?",
        )

        placed = f"{markdown}\n\n[[visual:answer]]"
        prose = [payload for name, payload in frames if name == "prose_chunk"]
        assert prose == [{"markdown": placed}]
        turns: list[dict[str, Any]] = run_db(_read_turns(conversation_id))
        assert turns[1]["content"] == placed
        assert turns[1]["widget_spec"]["widget"] == "ranked_breakdown"
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_stream_message_emits_follow_ups_before_done(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.agents.tests.doubles import FakeInsightClient, StubPool

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        import backend.api.routes.chat as chat_route

        monkeypatch.setattr(
            chat_route,
            "build_insight_client",
            _async(
                lambda ws: FakeInsightClient(
                    [
                        _submit_turn(
                            markdown="Revenue increased 12%.",
                            follow_ups=["Break revenue growth down by region."],
                        )
                    ]
                )
            ),
        )
        monkeypatch.setattr(chat_route, "build_customer_pool", lambda: StubPool())

        conversation_id, frames = _post_message(
            TestClient(create_app()),
            workspace_id,
            user_id,
            dataset_id,
            "How did revenue change?",
        )

        assert [name for name, _payload in frames] == [
            "prose_chunk",
            "follow_ups",
            "done",
        ]
        expected = [
            {
                "label": "Break revenue growth down by region.",
                "prefill": "Break revenue growth down by region.",
            }
        ]
        assert frames[1][1] == {"items": expected}
        turns: list[dict[str, Any]] = run_db(_read_turns(conversation_id))
        assert turns[1]["content"] == "Revenue increased 12%."
        assert turns[1]["follow_ups"] == expected
        assert turns[1]["state"] == "complete"
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_a_follow_up_sees_the_earlier_answer_with_its_sql_and_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.agents.tests.doubles import FakeInsightClient, StubPool

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))
    sql = "SELECT region, revenue FROM orders"
    clients: list[FakeInsightClient] = []

    def build(_workspace_id: uuid.UUID) -> FakeInsightClient:
        client = FakeInsightClient(
            [_submit_turn(markdown=f"Answer {len(clients) + 1}.", sql=sql)]
        )
        clients.append(client)
        return client

    try:
        import backend.api.routes.chat as chat_route

        monkeypatch.setattr(chat_route, "build_insight_client", _async(build))
        monkeypatch.setattr(
            chat_route,
            "build_customer_pool",
            lambda: StubPool(rows=[{"region": "Europe", "revenue": 120}]),
        )
        api = TestClient(create_app())
        conversation_id, _frames = _post_message(
            api, workspace_id, user_id, dataset_id, "Revenue by region?"
        )
        _post_message(
            api,
            workspace_id,
            user_id,
            dataset_id,
            "And the same for last month?",
            conversation_id,
        )

        _system, recorded, _purpose = clients[1].calls[0]
        # The fake records the live list, which the loop extends after the call.
        messages = recorded[:3]
        assert [message["role"] for message in messages] == [
            "user",
            "assistant",
            "user",
        ]
        assert messages[0]["content"] == [{"text": "Revenue by region?"}]
        earlier = messages[1]["content"][0]["text"]
        assert "Answer 1." in earlier
        assert sql in earlier
        assert '"region": "Europe"' in earlier
        assert messages[2]["content"] == [{"text": "And the same for last month?"}]
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_stream_message_persists_decimal_sql_results_on_an_incomplete_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.agents.answer_loop import FAILED_TURN_MESSAGE
    from backend.agents.tests.doubles import StubPool

    class RaisingAfterSqlClient:
        def __init__(self) -> None:
            self._turn = 0

        async def invoke_turn(
            self,
            *,
            system: list[dict[str, Any]],
            messages: list[dict[str, Any]],
            purpose: str,
            conversation_id: str | None = None,
        ) -> Any:
            del system, messages, purpose, conversation_id
            self._turn += 1
            if self._turn == 1:
                return _sql_turn(
                    "SELECT SUM(total_usd) AS total_revenue FROM orders",
                    "Calculate total revenue across all orders",
                )
            raise RuntimeError("model interrupted")

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        import backend.api.routes.chat as chat_route

        monkeypatch.setattr(
            chat_route,
            "build_insight_client",
            _async(lambda ws: RaisingAfterSqlClient()),
        )
        monkeypatch.setattr(
            chat_route,
            "build_customer_pool",
            lambda: StubPool(rows=[{"total_revenue": Decimal("551.50")}]),
        )

        conversation_id, frames = _post_message(
            TestClient(create_app()),
            workspace_id,
            user_id,
            dataset_id,
            "What is the total revenue across all orders?",
        )

        assert [name for name, _payload in frames] == [
            "query_started",
            "query_completed",
            "prose_chunk",
            "done",
        ]
        turns: list[dict[str, Any]] = run_db(_read_turns(conversation_id))
        assert turns[1]["state"] == "incomplete"
        assert turns[1]["content"] == FAILED_TURN_MESSAGE
        assert turns[1]["sql_runs"][0]["result_sample"] == [{"total_revenue": "551.50"}]
        _assert_done_matches_keep(
            frames[-1][1],
            workspace_id=workspace_id,
            turn_id=turns[1]["id"],
            state="incomplete",
        )
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_chat_api_uses_fake_model_to_persist_traceable_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from contextlib import asynccontextmanager

    from backend.agents.tests.doubles import StubPool

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id, role="admin"))

    monkeypatch.setenv("ETCHBI_MODEL_FAKE", "1")
    get_settings.cache_clear()

    try:
        import backend.api.routes.chat as chat_route

        monkeypatch.setattr(
            chat_route,
            "build_customer_pool",
            lambda: StubPool(rows=[{"order_count": 3}]),
        )

        released = []
        original_guard = chat_route.message_execution_guard

        @asynccontextmanager
        async def observed_guard(turn_id, *, wait=True):
            async with original_guard(turn_id, wait=wait) as acquired:
                yield acquired
            released.append(turn_id)

        monkeypatch.setattr(chat_route, "message_execution_guard", observed_guard)
        client = TestClient(create_app())
        conversation_id, frames = _post_message(
            client,
            workspace_id,
            user_id,
            dataset_id,
            "Give me a quick smoke-test.",
            request_id=uuid.uuid4(),
        )
        assert len(released) == 1

        assert [name for name, _payload in frames] == [
            "thinking_trace_entry",
            "query_started",
            "query_completed",
            "prose_chunk",
            "widget",
            "done",
        ]
        turns: list[dict[str, Any]] = run_db(_read_turns(conversation_id))
        assert len(turns) == 2
        assistant_turn = turns[1]
        assert assistant_turn["role"] == "assistant"
        assert assistant_turn["state"] == "complete"
        assert assistant_turn["content"].startswith(
            "Sample smoke answer: the dataset is reachable and returned rows."
        )
        assert "| Check | Result |" in assistant_turn["content"]
        assert assistant_turn["widget_spec"]["widget"] == "tabular"
        assert assistant_turn["sql_runs"][0]["purpose"] == "Smoke-test the dataset"
        assert assistant_turn["sql_runs"][0]["designated"] is True
        assert assistant_turn["thinking_trace"] == [
            {"text": "Running smoke-test query against the dataset.", "timeline_seq": 0}
        ]
        assert frames[-1][1]["keep_eligible"] is True
        _assert_done_matches_keep(
            frames[-1][1],
            workspace_id=workspace_id,
            turn_id=assistant_turn["id"],
            state="complete",
        )

        trace_response = client.get(
            f"/api/conversations/{conversation_id}/turns/{assistant_turn['id']}/trace",
            headers=_auth(user_id, workspace_id),
        )

        assert trace_response.status_code == 200
        assert trace_response.json()["turn_id"] == str(assistant_turn["id"])
        assert trace_response.json()["sql_runs"][0]["purpose"] == (
            "Smoke-test the dataset"
        )
        assert trace_response.json()["llm_calls"] != []
    finally:
        get_settings.cache_clear()
        run_db(_cleanup(workspace_id, user_id))


_BLOCKED_LAYER = json.dumps(
    {
        "table": {"grain": "one row per day"},
        "semantic_validation": {
            "status": "blocked",
            "findings": [{"next_action": "Confirm timezone."}],
        },
    }
)


def test_create_conversation_blocks_member_on_failed_readiness() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(
        _seed(
            workspace_id,
            user_id,
            connection_id,
            dataset_id,
            semantic_layer=_BLOCKED_LAYER,
        )
    )
    try:
        client = TestClient(create_app())
        response = client.post(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/conversations",
            headers=_auth(user_id, workspace_id),
        )
        assert response.status_code == 409
        assert "not ready for analysis" in response.json()["detail"]
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_create_conversation_allows_admin_test_on_failed_readiness() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(
        _seed(
            workspace_id,
            user_id,
            connection_id,
            dataset_id,
            role="admin",
            semantic_layer=_BLOCKED_LAYER,
        )
    )
    try:
        client = TestClient(create_app())
        response = client.post(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/conversations",
            headers=_auth(user_id, workspace_id),
        )
        assert response.status_code == 201
        assert response.json()["id"]
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_stream_message_blocks_member_on_failed_readiness() -> None:
    from backend.storage.conversations import create_conversation

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(
        _seed(
            workspace_id,
            user_id,
            connection_id,
            dataset_id,
            semantic_layer=_BLOCKED_LAYER,
        )
    )
    conversation = run_db(create_conversation(workspace_id, dataset_id))
    try:
        client = TestClient(create_app())
        response = client.post(
            f"/api/workspaces/{workspace_id}/conversations/{conversation.id}/messages",
            headers=_auth(user_id, workspace_id),
            json={"content": "What is revenue?"},
        )
        assert response.status_code == 409
        assert "not ready for analysis" in response.json()["detail"]
        turns = run_db(_read_turns(conversation.id))
        assert turns == []
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_create_conversation_blocks_member_on_empty_layer() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(
        _seed(
            workspace_id,
            user_id,
            connection_id,
            dataset_id,
            semantic_layer="{}",
        )
    )
    try:
        client = TestClient(create_app())
        response = client.post(
            f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/conversations",
            headers=_auth(user_id, workspace_id),
        )
        assert response.status_code == 409
        assert "no semantic layer" in response.json()["detail"].lower()
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_stale_replay_does_not_terminalize_an_owned_execution(monkeypatch):
    import httpx

    import backend.api.routes.chat as chat_route
    from backend.api.routes.chat import MessageRequest
    from backend.storage.conversations import (
        AssistantTurnDraft,
        UserTurnDraft,
        create_conversation,
        get_turn,
        update_streaming_assistant_turn,
    )
    from backend.storage.message_submissions import (
        message_body_hash,
        message_execution_guard,
        reserve_message_submission,
    )

    workspace_id, user_id, connection_id, dataset_id = (uuid.uuid4() for _ in range(4))
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))
    monkeypatch.setattr(chat_route, "_STALE_CHAT_REPLAY_AFTER_SECONDS", 0)

    async def scenario():
        conversation = await create_conversation(workspace_id, dataset_id)
        request_id = uuid.uuid4()
        payload = MessageRequest(content="Show revenue", request_id=request_id)
        reserved = await reserve_message_submission(
            workspace_id,
            conversation.id,
            request_id,
            message_body_hash(payload.model_dump(mode="json", exclude={"request_id"})),
            UserTurnDraft(content=payload.content),
            AssistantTurnDraft(
                content=None,
                sql_runs=[],
                widget_spec=None,
                thinking_trace=[],
                state="streaming",
            ),
        )
        assert reserved is not None
        async with message_execution_guard(reserved.assistant_turn.id):

            async def finish_owned_work():
                await asyncio.sleep(0.1)
                await update_streaming_assistant_turn(
                    workspace_id,
                    conversation.id,
                    reserved.assistant_turn.id,
                    AssistantTurnDraft(
                        content="The owned execution completed.",
                        sql_runs=[],
                        widget_spec=None,
                        thinking_trace=[],
                        state="complete",
                    ),
                )

            completion = asyncio.create_task(finish_owned_work())
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=create_app()), base_url="http://test"
            ) as client:
                response = await client.post(
                    f"/api/workspaces/{workspace_id}/conversations/{conversation.id}/messages",
                    headers=_auth(user_id, workspace_id),
                    json=payload.model_dump(mode="json"),
                )
            await completion
            assert response.status_code == 200
            assert _sse_frames(response.text)[0][1]["state"] == "complete"
            stored = await get_turn(workspace_id, reserved.assistant_turn.id)
            assert (
                stored is not None
                and stored.content == "The owned execution completed."
            )

    try:
        run_db(scenario())
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_fake_answer_releases_its_execution_guard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A finished fake-mode answer releases its turn's execution lock."""
    import httpx

    import backend.api.routes.chat as chat_route
    from backend.agents.tests.doubles import StubPool
    from backend.storage.conversations import create_conversation
    from backend.storage.message_submissions import message_execution_guard

    workspace_id, user_id, connection_id, dataset_id = (uuid.uuid4() for _ in range(4))
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id, role="admin"))
    monkeypatch.setenv("ETCHBI_MODEL_FAKE", "1")
    get_settings.cache_clear()
    monkeypatch.setattr(
        chat_route,
        "build_customer_pool",
        lambda: StubPool(rows=[{"order_count": 3}]),
    )
    # Keep a strong reference to every guard the route opens. Otherwise garbage
    # collection could finalize the generator and release the lock, so a missing
    # `aclose` would go unnoticed. Only the route's own exit may release it.
    held_guards = []
    original_guard = chat_route.message_execution_guard

    def retained_guard(turn_id, *, wait=True):
        guard = original_guard(turn_id, wait=wait)
        held_guards.append(guard)
        return guard

    monkeypatch.setattr(chat_route, "message_execution_guard", retained_guard)

    async def scenario():
        conversation = await create_conversation(workspace_id, dataset_id)
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=create_app()), base_url="http://test"
            ) as client:
                response = await client.post(
                    f"/api/workspaces/{workspace_id}/conversations/{conversation.id}/messages",
                    headers=_auth(user_id, workspace_id),
                    json={
                        "content": "Give me a quick smoke-test.",
                        "request_id": str(uuid.uuid4()),
                    },
                )
            assert response.status_code == 200
            frames = _sse_frames(response.text)
            assert frames[-1][0] == "done"
            assert frames[-1][1]["state"] == "complete"

            turns = await _read_turns(conversation.id)
            assert turns[1]["role"] == "assistant"
            async with message_execution_guard(turns[1]["id"], wait=False) as acquired:
                assert acquired is True
        finally:
            for guard in held_guards:
                await guard.__aexit__(None, None, None)

    try:
        run_db(scenario())
    finally:
        get_settings.cache_clear()
        run_db(_cleanup(workspace_id, user_id))
