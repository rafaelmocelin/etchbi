"""Add to report: a chat message carrying a reference to an Answer (RB-5)."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import text

from backend.agents.model_client import ToolCall, TurnResponse
from backend.agents.tests.doubles import FakeInsightClient, StubPool
from backend.api.app import create_app
from backend.api.routes.chat import AddToReportRef, MessageRequest
from backend.api.tests.test_chat_api import (
    _auth,
    _cleanup,
    _read_turns,
    _seed,
    _sse_frames,
    run_db,
)
from backend.kept_answers.keep import ensure_conversation_report
from backend.reports.add_to_report import (
    add_to_report_request,
    designated_sql,
    kept_answer_source,
)
from backend.shared.db import metadata_session
from backend.storage.conversations import (
    AssistantTurnDraft,
    UserTurnDraft,
    append_assistant_turn,
    append_user_turn,
    create_conversation,
)
from backend.storage.pins import PinDraft, create_pin

ANSWER_SQL = "SELECT SUM(revenue) AS revenue FROM orders WHERE day >= '2026-08-01'"


def _async(factory: Callable[..., Any]) -> Callable[..., Awaitable[Any]]:
    """The route awaits its builder; these doubles return their value directly."""

    async def build(*args: Any, **kwargs: Any) -> Any:
        return factory(*args, **kwargs)

    return build
def _submit_answer_turn() -> TurnResponse:
    return TurnResponse(
        text="",
        tool_calls=[ToolCall("s1", "submit_answer", {"markdown": "Added."})],
        stop_reason="tool_use",
    )


def test_the_request_block_carries_the_question_and_sql_but_not_the_answer_text() -> (
    None
):
    request = add_to_report_request(
        "Add this answer to the report",
        source="from this conversation",
        question="  What was revenue in August? ",
        sql=f"  {ANSWER_SQL} ",
    )

    assert request == (
        "Add this answer to the report\n\n"
        "The answer to add (from this conversation):\n"
        "Question: What was revenue in August?\n"
        f"SQL: {ANSWER_SQL}"
    )
    assert "Answer:" not in request


def test_a_kept_answer_is_named() -> None:
    request = add_to_report_request(
        "Add “Revenue” to the report",
        source=kept_answer_source(" Revenue "),
        question="q",
        sql="SELECT 1",
    )

    assert 'The answer to add (the Kept Answer "Revenue"):' in request


def test_designated_sql_is_the_latest_designated_run() -> None:
    runs: list[dict[str, object]] = [
        {"sql": "SELECT 1", "designated": True},
        {"sql": "SELECT 2"},
        {"sql": " SELECT 3 ", "designated": True},
    ]
    assert designated_sql(runs) == "SELECT 3"
    assert designated_sql([{"sql": "SELECT 1"}]) is None
    assert designated_sql([]) is None


def test_exactly_one_of_turn_or_pin_is_required() -> None:
    assert AddToReportRef(turn_id=uuid.uuid4()).pin_id is None
    assert AddToReportRef(pin_id=uuid.uuid4()).turn_id is None
    with pytest.raises(ValidationError):
        AddToReportRef()
    with pytest.raises(ValidationError):
        AddToReportRef(turn_id=uuid.uuid4(), pin_id=uuid.uuid4())


def test_a_visual_id_goes_with_a_turn_not_a_pin() -> None:
    assert AddToReportRef(turn_id=uuid.uuid4(), visual_id="north").visual_id == "north"
    with pytest.raises(ValidationError):
        AddToReportRef(pin_id=uuid.uuid4(), visual_id="north")


def test_explicit_visual_scope_requires_a_visual_id() -> None:
    with pytest.raises(ValidationError):
        AddToReportRef(turn_id=uuid.uuid4(), scope="visual")
    with pytest.raises(ValidationError):
        AddToReportRef(turn_id=uuid.uuid4(), scope="answer", visual_id="north")
    with pytest.raises(ValidationError):
        AddToReportRef.model_validate(
            {"turn_id": str(uuid.uuid4()), "scope": "all"}
        )


def test_message_request_id_is_optional_for_existing_clients() -> None:
    assert MessageRequest(content="hello").request_id is None
    request_id = uuid.uuid4()
    assert (
        MessageRequest(content="hello", request_id=request_id).request_id == request_id
    )


async def _answered_conversation(
    workspace_id: uuid.UUID, dataset_id: uuid.UUID, *, designate: bool = True
):
    conversation = await create_conversation(workspace_id, dataset_id)
    await append_user_turn(
        workspace_id,
        conversation.id,
        UserTurnDraft(content="What was revenue in August?"),
    )
    run: dict[str, object] = {
        "query_id": str(uuid.uuid4()),
        "sql": ANSWER_SQL,
        "purpose": "answer",
        "row_count": 1,
        "result_sample": [{"revenue": 200}],
        "result_rows": [{"revenue": 200}],
    }
    if designate:
        run["designated"] = True
    turn = await append_assistant_turn(
        workspace_id,
        conversation.id,
        AssistantTurnDraft(
            content="Revenue was 200 in August.",
            sql_runs=[run],
            widget_spec=None,
            thinking_trace=[],
            state="complete",
            semantic_layer_version="semantic-v1",
            context_policy_version="answer-v1",
        ),
    )
    return conversation, turn


def _post(
    client: TestClient,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    body: dict[str, Any],
):
    with client.stream(
        "POST",
        f"/api/workspaces/{workspace_id}/conversations/{conversation_id}/messages",
        headers=_auth(user_id, workspace_id),
        json=body,
    ) as response:
        text_body = "".join(response.iter_text())
    return response, text_body


def _current_request(messages: list[dict[str, Any]]) -> str:
    """The user message the model was asked (the loop appends its own after it)."""
    user_texts = [
        block["text"]
        for message in messages
        if message["role"] == "user"
        for block in message["content"]
        if "text" in block
    ]
    return user_texts[-1]


def _patch_model(monkeypatch: pytest.MonkeyPatch, model: FakeInsightClient) -> None:
    import backend.api.routes.chat as chat_route

    monkeypatch.setattr(chat_route, "build_insight_client", _async(lambda ws: model))
    monkeypatch.setattr(chat_route, "build_customer_pool", lambda: StubPool())


def test_add_to_report_with_a_turn_puts_the_answer_and_its_sql_in_the_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_id, user_id = uuid.uuid4(), uuid.uuid4()
    connection_id, dataset_id = uuid.uuid4(), uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id, role="admin"))
    try:
        conversation, turn = run_db(_answered_conversation(workspace_id, dataset_id))
        model = FakeInsightClient([_submit_answer_turn()])
        _patch_model(monkeypatch, model)

        response, body = _post(
            TestClient(create_app()),
            workspace_id,
            user_id,
            conversation.id,
            {
                "content": "Add this answer to the report",
                "add_to_report": {"turn_id": str(turn.id)},
            },
        )

        assert response.status_code == 200, body
        assert _sse_frames(body)[-1][0] == "done"
        # The model's current request is the message plus the block.
        _system, messages, _purpose = model.calls[0]
        request = _current_request(messages)
        assert request.startswith("Add this answer to the report\n\n")
        assert "The answer to add (from this conversation):" in request
        assert "Question: What was revenue in August?" in request
        assert "Revenue was 200" not in request
        assert f"SQL: {ANSWER_SQL}" in request
        # The stored user turn is the message as sent.
        stored = run_db(_read_turns(conversation.id))
        assert stored[-2]["role"] == "user"
        assert stored[-2]["content"] == "Add this answer to the report"
    finally:
        run_db(_cleanup(workspace_id, user_id))


NORTH_SQL = "SELECT SUM(revenue) AS north FROM orders WHERE region = 'north'"


async def _answered_conversation_with_visuals(
    workspace_id: uuid.UUID, dataset_id: uuid.UUID, *, missing_north_query: bool = False
):
    conversation = await create_conversation(workspace_id, dataset_id)
    await append_user_turn(
        workspace_id,
        conversation.id,
        UserTurnDraft(content="What was revenue in August?"),
    )
    runs: list[dict[str, object]] = [
        {
            "query_id": "q-answer",
            "sql": ANSWER_SQL,
            "row_count": 1,
            "result_sample": [{"revenue": 200}],
            "designated": True,
        },
        {
            "query_id": "q-north",
            "sql": NORTH_SQL,
            "row_count": 1,
            "result_sample": [{"north": 90}],
            "designated": True,
        },
    ]
    if missing_north_query:
        runs = [run for run in runs if run["query_id"] != "q-north"]
    visuals: list[dict[str, object]] = [
        {
            "id": "answer",
            "title": "Revenue",
            "sql": ANSWER_SQL,
            "chart": {},
            "query_id": "q-answer",
            "widget_spec": None,
        },
        {
            "id": "north",
            "title": "North revenue",
            "sql": NORTH_SQL,
            "chart": {},
            "query_id": "q-north",
            "widget_spec": None,
        },
    ]
    turn = await append_assistant_turn(
        workspace_id,
        conversation.id,
        AssistantTurnDraft(
            content="North led.\n\n[[visual:north]]\n\nRevenue was 200.\n\n"
            "[[visual:answer]]",
            sql_runs=runs,
            widget_spec=None,
            visuals=visuals,
            thinking_trace=[],
            state="complete",
            semantic_layer_version="semantic-v1",
            context_policy_version="answer-v1",
        ),
    )
    return conversation, turn


def test_add_to_report_answer_scope_serializes_all_placed_visuals_in_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_id, user_id = uuid.uuid4(), uuid.uuid4()
    connection_id, dataset_id = uuid.uuid4(), uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id, role="admin"))
    try:
        conversation, turn = run_db(
            _answered_conversation_with_visuals(workspace_id, dataset_id)
        )
        model = FakeInsightClient([_submit_answer_turn()])
        _patch_model(monkeypatch, model)
        response, body = _post(
            TestClient(create_app()),
            workspace_id,
            user_id,
            conversation.id,
            {
                "content": "Add both to the report",
                "add_to_report": {"turn_id": str(turn.id), "scope": "answer"},
            },
        )

        assert response.status_code == 200, body
        request = _current_request(model.calls[0][1])
        north = request.index("1. Source id: north")
        answer = request.index("2. Source id: answer")
        assert north < answer
        assert "Title: North revenue" in request
        assert "Title: Revenue" in request
        assert "Question: What was revenue in August?" in request
        assert f"SQL: {NORTH_SQL}" in request
        assert f"SQL: {ANSWER_SQL}" in request
        assert "Add one Report view for each source" in request
        assert "one edit or build" in request
        assert "Report Period" in request and "own rows" in request
        assert "North led." not in request
        assert "Revenue was 200." not in request
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_add_to_report_answer_scope_fails_if_any_placed_visual_lacks_a_query(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_id, user_id = uuid.uuid4(), uuid.uuid4()
    connection_id, dataset_id = uuid.uuid4(), uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id, role="admin"))
    try:
        conversation, turn = run_db(
            _answered_conversation_with_visuals(
                workspace_id, dataset_id, missing_north_query=True
            )
        )
        model = FakeInsightClient([_submit_answer_turn()])
        _patch_model(monkeypatch, model)
        client = TestClient(create_app())
        turns_before = len(run_db(_read_turns(conversation.id)))
        response = client.post(
            f"/api/workspaces/{workspace_id}/conversations/{conversation.id}/messages",
            headers=_auth(user_id, workspace_id),
            json={
                "content": "Add both to the report",
                "add_to_report": {"turn_id": str(turn.id), "scope": "answer"},
            },
        )

        assert response.status_code == 400, response.text
        assert response.json()["detail"] == "This answer has no query to add."
        assert model.calls == []
        assert len(run_db(_read_turns(conversation.id))) == turns_before
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_add_to_report_with_a_visual_carries_that_visuals_sql_and_title(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_id, user_id = uuid.uuid4(), uuid.uuid4()
    connection_id, dataset_id = uuid.uuid4(), uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id, role="admin"))
    try:
        conversation, turn = run_db(
            _answered_conversation_with_visuals(workspace_id, dataset_id)
        )
        client = TestClient(create_app())
        requests: dict[str, str] = {}
        for visual_id in ("north", "answer", None):
            model = FakeInsightClient([_submit_answer_turn()])
            _patch_model(monkeypatch, model)
            ref: dict[str, Any] = {"turn_id": str(turn.id)}
            if visual_id is not None:
                ref["visual_id"] = visual_id
            response, body = _post(
                client,
                workspace_id,
                user_id,
                conversation.id,
                {"content": "Add this to the report", "add_to_report": ref},
            )
            assert response.status_code == 200, body
            _system, messages, _purpose = model.calls[0]
            requests[str(visual_id)] = _current_request(messages)

        assert "Question: North revenue" in requests["north"]
        assert f"SQL: {NORTH_SQL}" in requests["north"]
        assert ANSWER_SQL not in requests["north"]
        # The answer visual, named or not, is the answer's own request.
        for key in ("answer", "None"):
            assert "Question: What was revenue in August?" in requests[key]
            assert f"SQL: {ANSWER_SQL}" in requests[key]
            assert NORTH_SQL not in requests[key]

        gone = client.post(
            f"/api/workspaces/{workspace_id}/conversations/{conversation.id}/messages",
            headers=_auth(user_id, workspace_id),
            json={
                "content": "Add this to the report",
                "add_to_report": {"turn_id": str(turn.id), "visual_id": "gone"},
            },
        )
        assert gone.status_code == 400
        assert gone.json()["detail"] == "That chart is no longer in this answer."
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_a_turn_without_a_query_is_a_400_and_stores_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_id, user_id = uuid.uuid4(), uuid.uuid4()
    connection_id, dataset_id = uuid.uuid4(), uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id, role="admin"))
    try:
        conversation, turn = run_db(
            _answered_conversation(workspace_id, dataset_id, designate=False)
        )
        model = FakeInsightClient([_submit_answer_turn()])
        _patch_model(monkeypatch, model)
        client = TestClient(create_app())
        turns_before = len(run_db(_read_turns(conversation.id)))

        for ref in (
            {"turn_id": str(turn.id)},
            {"turn_id": str(uuid.uuid4())},
        ):
            response = client.post(
                f"/api/workspaces/{workspace_id}/conversations/{conversation.id}"
                "/messages",
                headers=_auth(user_id, workspace_id),
                json={"content": "Add this answer to the report", "add_to_report": ref},
            )
            assert response.status_code == 400, response.text
            assert response.json()["detail"] == "This answer has no query to add."

        assert model.calls == []
        assert len(run_db(_read_turns(conversation.id))) == turns_before
    finally:
        run_db(_cleanup(workspace_id, user_id))


async def _second_dataset(
    workspace_id: uuid.UUID, connection_id: uuid.UUID
) -> uuid.UUID:
    other = uuid.uuid4()
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO datasets (
                    id, workspace_id, connection_id, schema_name, table_name, kind,
                    semantic_layer, profiling, starter_questions, configurator_state
                ) VALUES (
                    :id, :ws, :conn, 'public', 'refunds', 'table',
                    '{}'::jsonb, '{}'::jsonb, '[]'::jsonb, 'ready'
                )
                """
            ),
            {"id": other, "ws": workspace_id, "conn": connection_id},
        )
        await session.commit()
    return other


def _pin(dataset_id: uuid.UUID, user_id: uuid.UUID, title: str) -> PinDraft:
    return PinDraft(
        dataset_id=dataset_id,
        conversation_id=None,
        turn_id=None,
        title=title,
        original_question="What was revenue?",
        sql=ANSWER_SQL,
        widget_spec={
            "widget": "single_number",
            "version": 1,
            "eyebrow": "Metric",
            "label": title,
            "value": "200",
            "value_key": "revenue",
        },
        prose="Revenue was 200.",
        widget_catalog_version="v1",
        skill_version="analytics-viz/v3",
        created_by=user_id,
    )


def test_add_to_report_with_a_kept_answer_and_a_pin_of_another_dataset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_id, user_id = uuid.uuid4(), uuid.uuid4()
    connection_id, dataset_id = uuid.uuid4(), uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id, role="admin"))
    try:
        other_dataset = run_db(_second_dataset(workspace_id, connection_id))
        mine = run_db(create_pin(workspace_id, _pin(dataset_id, user_id, "Revenue")))
        foreign = run_db(
            create_pin(workspace_id, _pin(other_dataset, user_id, "Refunds"))
        )
        conversation = run_db(create_conversation(workspace_id, dataset_id))
        model = FakeInsightClient([_submit_answer_turn()])
        _patch_model(monkeypatch, model)
        client = TestClient(create_app())

        missing = client.post(
            f"/api/workspaces/{workspace_id}/conversations/{conversation.id}/messages",
            headers=_auth(user_id, workspace_id),
            json={
                "content": "Add “Refunds” to the report",
                "add_to_report": {"pin_id": str(foreign.id)},
            },
        )
        assert missing.status_code == 404, missing.text
        assert model.calls == []

        response, body = _post(
            client,
            workspace_id,
            user_id,
            conversation.id,
            {
                "content": "Add “Revenue” to the report",
                "add_to_report": {"pin_id": str(mine.id)},
            },
        )
        assert response.status_code == 200, body
        request = _current_request(model.calls[0][1])
        assert 'The answer to add (the Kept Answer "Revenue"):' in request
        assert "Question: What was revenue?" in request
        assert "Revenue was 200" not in request
        assert f"SQL: {ANSWER_SQL}" in request
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_kept_answer_group_uses_its_saved_recipe_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_id, user_id = uuid.uuid4(), uuid.uuid4()
    connection_id, dataset_id = uuid.uuid4(), uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id, role="admin"))
    try:
        pin = run_db(create_pin(workspace_id, _pin(dataset_id, user_id, "Revenue")))
        assert pin.current_version_id is not None
        group_id = uuid.uuid4()
        group = SimpleNamespace(
            id=group_id,
            dataset_id=dataset_id,
            archived_at=None,
            title="Complete revenue answer",
            original_question="What was revenue?",
            items=(
                SimpleNamespace(
                    visual_id="revenue-chart",
                    pin_id=pin.id,
                    saved_pin_version_id=pin.current_version_id,
                ),
            ),
        )

        async def get_group(_workspace_id: uuid.UUID, _group_id: uuid.UUID):
            return group if _group_id == group_id else None

        async def get_saved_version(
            _workspace_id: uuid.UUID, version_id: uuid.UUID
        ):
            if version_id != pin.current_version_id:
                return None
            return SimpleNamespace(pin_id=pin.id, sql=ANSWER_SQL)

        async def mutate_current_recipe() -> None:
            async with metadata_session() as session:
                await session.execute(
                    text("UPDATE pins SET sql = :sql WHERE id = :pin_id"),
                    {"sql": "SELECT 999 AS revenue FROM orders", "pin_id": pin.id},
                )
                await session.commit()

        import backend.storage.kept_answer_groups as groups_storage
        import backend.storage.kept_answer_versions as versions_storage

        monkeypatch.setattr(groups_storage, "get_kept_answer_group", get_group)
        monkeypatch.setattr(versions_storage, "get_version", get_saved_version)
        run_db(mutate_current_recipe())

        async def mutate_current_recipe() -> None:
            async with metadata_session() as session:
                await session.execute(
                    text("UPDATE pins SET sql = :sql WHERE id = :pin_id"),
                    {"sql": "SELECT 999 AS revenue FROM orders", "pin_id": pin.id},
                )
                await session.commit()

        run_db(mutate_current_recipe())
        conversation = run_db(create_conversation(workspace_id, dataset_id))
        model = FakeInsightClient([_submit_answer_turn()])
        _patch_model(monkeypatch, model)

        response, body = _post(
            TestClient(create_app()),
            workspace_id,
            user_id,
            conversation.id,
            {
                "content": "Add the saved answer",
                "add_to_report": {"kept_answer_id": str(group_id)},
            },
        )

        assert response.status_code == 200, body
        request = _current_request(model.calls[0][1])
        assert "Source id: revenue-chart" in request
        assert f"SQL: {ANSWER_SQL}" in request
        assert "SELECT 999" not in request
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_a_message_naming_both_or_neither_reference_is_rejected() -> None:
    workspace_id, user_id = uuid.uuid4(), uuid.uuid4()
    connection_id, dataset_id = uuid.uuid4(), uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id, role="admin"))
    try:
        conversation = run_db(create_conversation(workspace_id, dataset_id))
        client = TestClient(create_app())
        for ref in ({}, {"turn_id": str(uuid.uuid4()), "pin_id": str(uuid.uuid4())}):
            response = client.post(
                f"/api/workspaces/{workspace_id}/conversations/{conversation.id}"
                "/messages",
                headers=_auth(user_id, workspace_id),
                json={"content": "Add it", "add_to_report": ref},
            )
            assert response.status_code == 422, response.text
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_edit_report_is_offered_with_a_report_and_not_without(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Over a real turn: memory + answer tools (+ edit_report and undo) by report."""
    workspace_id, user_id = uuid.uuid4(), uuid.uuid4()
    connection_id, dataset_id = uuid.uuid4(), uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id, role="admin"))
    try:
        client = TestClient(create_app())
        plain = run_db(create_conversation(workspace_id, dataset_id))
        model = FakeInsightClient([_submit_answer_turn()])
        _patch_model(monkeypatch, model)
        _post(client, workspace_id, user_id, plain.id, {"content": "Hello"})
        assert [t["toolSpec"]["name"] for t in model.tool_config["tools"]] == [  # type: ignore[index]
            "record_memory",
            "forget_memory",
            "run_sql",
            "submit_answer",
            "submit_report",
        ]

        with_report = run_db(create_conversation(workspace_id, dataset_id))
        run_db(
            ensure_conversation_report(
                workspace_id,
                conversation_id=with_report.id,
                dataset_id=dataset_id,
                created_by=user_id,
            )
        )
        model = FakeInsightClient([_submit_answer_turn()])
        _patch_model(monkeypatch, model)
        _post(client, workspace_id, user_id, with_report.id, {"content": "Hello"})
        assert [t["toolSpec"]["name"] for t in model.tool_config["tools"]] == [  # type: ignore[index]
            "record_memory",
            "forget_memory",
            "run_sql",
            "submit_answer",
            "submit_report",
            "edit_report",
            "undo_last_operation",
        ]
        system_text = " ".join(
            block.get("text", "")
            for block in model.calls[0][0]
            if isinstance(block, dict)
        )
        assert "A report is open beside this conversation" in system_text
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_edit_report_over_chat_changes_only_what_it_names_and_is_undoable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The model's `edit_report` adds a view at the end and leaves the others (and
    their Pins) alone; one operation is recorded and undo puts the report back."""
    from backend.api.tests.test_update_reading_api import SLOT_SQL, _report
    from backend.storage.dashboard_operations import undo_operation
    from backend.storage.dashboards import get_dashboard

    workspace_id, user_id = uuid.uuid4(), uuid.uuid4()
    connection_id, dataset_id = uuid.uuid4(), uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id, role="admin"))
    try:
        built = run_db(_report(workspace_id, user_id, dataset_id))
        conversation_id = built.dashboard.authoring_conversation_id
        assert conversation_id is not None
        before = run_db(get_dashboard(workspace_id, built.dashboard.id))
        assert before is not None
        edit = TurnResponse(
            text="",
            tool_calls=[
                ToolCall(
                    "e1",
                    "edit_report",
                    {
                        "markdown": "Added refunds at the end.",
                        "changes": [
                            {
                                "action": "add",
                                "title": "Refunds, August vs July",
                                "sql": SLOT_SQL,
                                "reading": "Refunds fell.",
                                "chart": {"type": "number", "y": ["cur"]},
                            }
                        ],
                    },
                )
            ],
            stop_reason="tool_use",
        )
        model = FakeInsightClient([edit])
        pool = StubPool(rows=[{"cur": 5, "prev": 9}])
        import backend.api.routes.chat as chat_route

        monkeypatch.setattr(
            chat_route, "build_insight_client", _async(lambda ws: model)
        )
        monkeypatch.setattr(chat_route, "build_customer_pool", lambda: pool)

        response, body = _post(
            TestClient(create_app()),
            workspace_id,
            user_id,
            conversation_id,
            {"content": "Add a refunds view"},
        )

        assert response.status_code == 200, body
        frames = _sse_frames(body)
        applied = next(
            payload for name, payload in frames if name == "dashboard_op_applied"
        )
        assert applied["op"] == "report_edited" and applied["undoable"] is True
        assert "Edited the report: added 1 view" in applied["summary"]
        after = run_db(get_dashboard(workspace_id, built.dashboard.id))
        assert after is not None
        assert after.layout[:1] == before.layout
        assert len(after.layout) == 2
        # Only the new view ran: the existing one was not re-run.
        assert len(pool.calls) == 1 and "DATE '2026-08-01'" in pool.calls[0][0]

        async def undo() -> None:
            async with metadata_session() as session:
                await undo_operation(
                    session,
                    uuid.UUID(applied["operation_id"]),
                    workspace_id=workspace_id,
                )

        run_db(undo())
        restored = run_db(get_dashboard(workspace_id, built.dashboard.id))
        assert restored is not None and restored.layout == before.layout
    finally:
        run_db(_cleanup(workspace_id, user_id))
