from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable
from typing import cast
from unittest.mock import AsyncMock, patch

from backend.kept_answers.keep import (
    UNTITLED_REPORT_TITLE,
    KeepRefused,
    dashboard_for_conversation,
    ensure_conversation_report,
    keep_turn,
)
from backend.shared.db import get_engine, metadata_session
from backend.storage.conversations import (
    AssistantTurnDraft,
    UserTurnDraft,
    append_assistant_turn,
    append_user_turn,
    create_conversation,
)
from backend.storage.dashboards import get_dashboard
from backend.storage.pins import get_pin
from sqlalchemy import text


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
    workspace_id: uuid.UUID, user_id: uuid.UUID, dataset_id: uuid.UUID
) -> None:
    connection_id = uuid.uuid4()
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Keep', 'keep', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Keep User', 'x')"
            ),
            {"id": user_id, "email": f"{user_id}@example.com"},
        )
        await session.execute(
            text(
                "INSERT INTO workspace_members (workspace_id, user_id, role)"
                " VALUES (:ws, :u, 'admin')"
            ),
            {"ws": workspace_id, "u": user_id},
        )
        await session.execute(
            text(
                "INSERT INTO connections "
                "(id, workspace_id, name, host, port, database_name, username,"
                " password_ciphertext, password_nonce, password_key_version)"
                " VALUES (:id, :ws, 'Warehouse', 'db', 5432, 'etchbi', 'reader',"
                " :ct, :nonce, 'v1')"
            ),
            {"id": connection_id, "ws": workspace_id, "ct": b"ct", "nonce": b"n"},
        )
        await session.execute(
            text(
                """
                INSERT INTO datasets (
                    id, workspace_id, connection_id,
                    schema_name, table_name, kind,
                    semantic_layer, profiling, starter_questions,
                    configurator_state
                ) VALUES (
                    :id, :ws, :conn,
                    'public', 'orders', 'table',
                    '{}'::jsonb, '{}'::jsonb, '[]'::jsonb,
                    'ready'
                )
                """
            ),
            {"id": dataset_id, "ws": workspace_id, "conn": connection_id},
        )
        await session.commit()


async def _cleanup(workspace_id: uuid.UUID, user_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM dashboard_operations WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM dashboards WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM pins WHERE workspace_id = :ws"),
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
            text("DELETE FROM workspaces WHERE id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM users WHERE id = :id"),
            {"id": user_id},
        )
        await session.commit()


_WIDGET: dict[str, object] = {
    "widget": "single_number",
    "version": 1,
    "eyebrow": "Metric",
    "label": "Orders",
    "value": "42",
    "value_key": "orders",
}


async def _assistant_turn(
    workspace_id: uuid.UUID, dataset_id: uuid.UUID, question: str
):
    conversation = await create_conversation(workspace_id, dataset_id)
    turn = await _append_answer(workspace_id, conversation.id, question)
    return conversation, turn


async def _append_answer(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    question: str,
    *,
    value: int = 42,
):
    await append_user_turn(
        workspace_id,
        conversation_id,
        UserTurnDraft(content=question),
    )
    rows = [{"orders": value}]
    turn = await append_assistant_turn(
        workspace_id,
        conversation_id,
        AssistantTurnDraft(
            content=f"There were {value} orders.",
            sql_runs=[
                {
                    "sql": "SELECT COUNT(*) AS orders FROM orders",
                    "designated": True,
                    "row_count": len(rows),
                    "result_sample": rows,
                }
            ],
            widget_spec={**_WIDGET, "value": str(value)},
            thinking_trace=[],
            state="complete",
            semantic_layer_version="semantic-v1",
            context_policy_version="quality-v1",
        ),
    )
    return turn


@patch(
    "backend.api.routes.dashboards._record_tile_added_operation",
    new_callable=AsyncMock,
    return_value=None,
)
def test_ensure_conversation_report_creates_untitled_private_draft(_mock_op) -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        conversation = run_db(create_conversation(workspace_id, dataset_id))
        dashboard, created = run_db(
            ensure_conversation_report(
                workspace_id,
                conversation_id=conversation.id,
                dataset_id=dataset_id,
                created_by=user_id,
            )
        )
        assert created is True
        assert dashboard.title == UNTITLED_REPORT_TITLE
        assert dashboard.visibility.value == "private"
        assert dashboard.authoring_conversation_id == conversation.id
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_keep_turn_is_idempotent() -> None:
    """Keep saves the Answer on its own: no report, no layout, and a second Keep
    returns the same Pin."""
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        conversation, turn = run_db(
            _assistant_turn(workspace_id, dataset_id, "How many orders?")
        )
        first = run_db(
            keep_turn(
                workspace_id,
                user_id=user_id,
                conversation_id=conversation.id,
                turn_id=turn.id,
            )
        )
        second = run_db(
            keep_turn(
                workspace_id,
                user_id=user_id,
                conversation_id=conversation.id,
                turn_id=turn.id,
            )
        )
        assert first.pin_id == second.pin_id
        assert first.report_id is None and first.tile_id is None
        assert first.operation_id is None
        assert first.created_report is False
        assert first.run_continuation is False
        assert run_db(dashboard_for_conversation(workspace_id, conversation.id)) is None
        pin = run_db(get_pin(workspace_id, first.pin_id))
        assert pin is not None
        assert pin.turn_id == turn.id
        assert pin.origin == "manual"
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_two_concurrent_keep_clicks_create_one_pin() -> None:
    """Two fast clicks on Keep make one Pin."""
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:

        async def scenario():
            conversation, turn = await _assistant_turn(
                workspace_id, dataset_id, "How many orders?"
            )
            first, second = await asyncio.gather(
                *(
                    keep_turn(
                        workspace_id,
                        user_id=user_id,
                        conversation_id=conversation.id,
                        turn_id=turn.id,
                    )
                    for _ in range(2)
                )
            )
            return conversation.id, turn.id, first, second

        conversation_id, turn_id, first, second = run_db(scenario())
        assert first.pin_id == second.pin_id
        assert _pin_count_for_turn(workspace_id, turn_id) == 1
        assert run_db(dashboard_for_conversation(workspace_id, conversation_id)) is None
    finally:
        run_db(_cleanup(workspace_id, user_id))


async def _count_pins_for_turn(workspace_id: uuid.UUID, turn_id: uuid.UUID) -> int:
    async with metadata_session() as session:
        result = await session.execute(
            text("SELECT count(*) FROM pins WHERE workspace_id = :ws AND turn_id = :t"),
            {"ws": workspace_id, "t": turn_id},
        )
        return int(result.scalar_one())


def _pin_count_for_turn(workspace_id: uuid.UUID, turn_id: uuid.UUID) -> int:
    return run_db(_count_pins_for_turn(workspace_id, turn_id))


_REGIONS: list[tuple[str, int]] = [
    ("Nordics", 3312),
    ("DACH", 2200),
    ("LATAM", 1489),
    ("UKI", 1007),
    ("Iberia", 398),
    ("Benelux", 382),
]


def _region_widget() -> dict[str, object]:
    return {
        "widget": "ranked_breakdown",
        "version": 1,
        "eyebrow": "Region",
        "title": "FTDs by region",
        "x_label": "FTDs",
        "label_key": "region",
        "value_key": "ftds",
        "items": [{"label": name, "value": value} for name, value in _REGIONS],
    }


def test_keep_stores_the_published_six_region_spec() -> None:
    """Authored 6 bars + a 5-row sample must freeze all 6, including Benelux.

    Persist extends result_sample from result_rows. The pin stores the
    published spec, not a remap over the truncated preview.
    """
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        conversation = run_db(create_conversation(workspace_id, dataset_id))
        run_db(
            append_user_turn(
                workspace_id,
                conversation.id,
                UserTurnDraft(
                    content="Break down FTDs by region for the most recent month."
                ),
            )
        )
        full_rows = [{"region": name, "ftds": value} for name, value in _REGIONS]
        widget = _region_widget()
        turn = run_db(
            append_assistant_turn(
                workspace_id,
                conversation.id,
                AssistantTurnDraft(
                    content="FTDs by region for August.",
                    sql_runs=[
                        {
                            "sql": (
                                "SELECT region, SUM(ftd) AS ftds FROM t "
                                "GROUP BY 1 ORDER BY 2 DESC"
                            ),
                            "designated": True,
                            "row_count": len(full_rows),
                            "result_sample": full_rows[:5],
                            "result_rows": full_rows,
                        }
                    ],
                    widget_spec=widget,
                    thinking_trace=[],
                    state="complete",
                    semantic_layer_version="semantic-v1",
                    context_policy_version="quality-v1",
                ),
            )
        )
        assert turn.sql_runs[0]["result_sample"] == full_rows
        result = run_db(
            keep_turn(
                workspace_id,
                user_id=user_id,
                conversation_id=conversation.id,
                turn_id=turn.id,
            )
        )
        pin = run_db(get_pin(workspace_id, result.pin_id))
        assert pin is not None
        assert pin.widget_spec["items"] == widget["items"]
        items = cast(list[dict[str, object]], pin.widget_spec["items"])
        assert items[-1] == {"label": "Benelux", "value": 382}
        assert pin.last_result_rows == full_rows
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_keeping_answers_leaves_an_existing_report_untouched() -> None:
    """Keep never places a Pin: an open report keeps its layout and version, and
    keeping two different answers makes two Pins."""
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:

        async def scenario():
            conversation, first_turn = await _assistant_turn(
                workspace_id, dataset_id, "How many orders?"
            )
            second_turn = await _append_answer(
                workspace_id, conversation.id, "How many refunds?", value=7
            )
            dashboard, _created = await ensure_conversation_report(
                workspace_id,
                conversation_id=conversation.id,
                dataset_id=dataset_id,
                created_by=user_id,
            )
            first, second = await asyncio.gather(
                keep_turn(
                    workspace_id,
                    user_id=user_id,
                    conversation_id=conversation.id,
                    turn_id=first_turn.id,
                ),
                keep_turn(
                    workspace_id,
                    user_id=user_id,
                    conversation_id=conversation.id,
                    turn_id=second_turn.id,
                ),
            )
            return dashboard, first, second

        dashboard, first, second = run_db(scenario())
        assert first.pin_id != second.pin_id
        after = run_db(get_dashboard(workspace_id, dashboard.id))
        assert after is not None
        assert after.layout == dashboard.layout == []
        assert after.version == dashboard.version
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_concurrent_first_report_creation_converges_on_one_dashboard() -> None:
    workspace_id, user_id, dataset_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        async def scenario():
            conversation, _turn = await _assistant_turn(
                workspace_id, dataset_id, "How many orders?"
            )
            first, second = await asyncio.gather(
                ensure_conversation_report(
                    workspace_id,
                    conversation_id=conversation.id,
                    dataset_id=dataset_id,
                    created_by=user_id,
                ),
                ensure_conversation_report(
                    workspace_id,
                    conversation_id=conversation.id,
                    dataset_id=dataset_id,
                    created_by=user_id,
                ),
            )
            async with metadata_session() as session:
                count = await session.scalar(
                    text(
                        "SELECT count(*) FROM dashboards WHERE workspace_id = :ws "
                        "AND authoring_conversation_id = :conversation "
                        "AND soft_deleted_at IS NULL AND archived_at IS NULL"
                    ),
                    {"ws": workspace_id, "conversation": conversation.id},
                )
            return first, second, count

        (first, _), (second, _), count = run_db(scenario())
        assert first.id == second.id
        assert count == 1
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_the_apply_route_is_gone() -> None:
    """ "Use in report" went with Add to report: the route no longer exists."""
    from backend.api.app import create_app
    from fastapi.testclient import TestClient

    response = TestClient(create_app()).post(
        f"/api/workspaces/{uuid.uuid4()}/pins/{uuid.uuid4()}/use",
        json={},
        headers={"x-user-id": str(uuid.uuid4()), "x-workspace-id": str(uuid.uuid4())},
    )
    assert response.status_code in {404, 405}


@patch(
    "backend.api.routes.dashboards._record_tile_added_operation",
    new_callable=AsyncMock,
    return_value=None,
)
def test_keep_refuses_an_incomplete_turn(_mock_op) -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        conversation = run_db(create_conversation(workspace_id, dataset_id))
        turn = run_db(
            append_assistant_turn(
                workspace_id,
                conversation.id,
                AssistantTurnDraft(
                    content="Still working",
                    sql_runs=[],
                    widget_spec=None,
                    thinking_trace=[],
                    state="streaming",
                ),
            )
        )
        try:
            run_db(
                keep_turn(
                    workspace_id,
                    user_id=user_id,
                    conversation_id=conversation.id,
                    turn_id=turn.id,
                )
            )
        except KeepRefused as exc:
            assert "finish" in exc.message.lower() or "finished" in exc.message.lower()
        else:
            raise AssertionError("expected KeepRefused")
    finally:
        run_db(_cleanup(workspace_id, user_id))


async def _append_chat_answer(
    workspace_id: uuid.UUID, conversation_id: uuid.UUID, *, designate: bool = True
):
    """An Answer as the chat answer loop stores it: no contract, no envelope."""
    from backend.widgets.from_result import widget_from_result

    sql = "SELECT region, revenue FROM sales"
    rows: list[dict[str, object]] = [
        {"region": "Europe", "revenue": 120},
        {"region": "Asia", "revenue": 80},
    ]
    await append_user_turn(
        workspace_id, conversation_id, UserTurnDraft(content="Revenue by region?")
    )
    run: dict[str, object] = {
        "query_id": str(uuid.uuid4()),
        "sql": sql,
        "purpose": "answer",
        "row_count": len(rows),
        "result_sample": rows,
        "result_rows": rows,
    }
    if designate:
        run["designated"] = True
    return await append_assistant_turn(
        workspace_id,
        conversation_id,
        AssistantTurnDraft(
            content="Europe led.",
            sql_runs=[run],
            widget_spec=widget_from_result(
                rows, {"type": "bar", "x": "region", "y": ["revenue"]}, "Revenue"
            ),
            thinking_trace=[],
            state="complete",
            semantic_layer_version="semantic-v1",
            context_policy_version="answer-v1",
        ),
    )


@patch(
    "backend.api.routes.dashboards._record_tile_added_operation",
    new_callable=AsyncMock,
    return_value=None,
)
def test_a_chat_answer_is_kept_and_refreshes_from_its_bindings_with_no_model_call(
    _mock_op,
) -> None:
    from backend.pin_refresh.engine import refresh_pin
    from backend.query.pool import QueryResult

    class RefreshPool:
        def __init__(self) -> None:
            self.sql: list[str] = []

        async def execute(self, *_args: object, **kwargs: object) -> QueryResult:
            self.sql.append(str(_args[2]))
            return QueryResult(
                rows=[
                    {"region": "Europe", "revenue": 300},
                    {"region": "Asia", "revenue": 1},
                ]
            )

    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:

        async def scenario():
            conversation = await create_conversation(workspace_id, dataset_id)
            turn = await _append_chat_answer(workspace_id, conversation.id)
            kept = await keep_turn(
                workspace_id,
                user_id=user_id,
                conversation_id=conversation.id,
                turn_id=turn.id,
            )
            pool = RefreshPool()
            refreshed = await refresh_pin(workspace_id, kept.pin_id, pool=pool)
            return kept, refreshed, pool

        kept, refreshed, pool = run_db(scenario())

        assert refreshed.status == "refreshed"
        assert pool.sql == ["SELECT region, revenue FROM sales"]
        pin = run_db(get_pin(workspace_id, kept.pin_id))
        assert pin is not None
        assert pin.sql == "SELECT region, revenue FROM sales"
        items = cast(list[dict[str, object]], pin.widget_spec["items"])
        assert [item["value"] for item in items] == [300, 1]
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_a_chat_answer_without_a_designated_run_is_refused() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:

        async def scenario():
            conversation = await create_conversation(workspace_id, dataset_id)
            turn = await _append_chat_answer(
                workspace_id, conversation.id, designate=False
            )
            await keep_turn(
                workspace_id,
                user_id=user_id,
                conversation_id=conversation.id,
                turn_id=turn.id,
            )

        try:
            run_db(scenario())
        except KeepRefused:
            pass
        else:
            raise AssertionError("expected KeepRefused")
    finally:
        run_db(_cleanup(workspace_id, user_id))


def _kpi(label: str, key: str, value: int) -> dict[str, object]:
    return {
        "widget": "single_number",
        "version": 1,
        "eyebrow": "Metric",
        "label": label,
        "value": str(value),
        "value_key": key,
    }


def _run(query_id: str, sql: str, rows: list[dict[str, object]]) -> dict[str, object]:
    return {
        "query_id": query_id,
        "sql": sql,
        "designated": True,
        "row_count": len(rows),
        "result_sample": rows,
    }


async def _visuals_turn(workspace_id: uuid.UUID, dataset_id: uuid.UUID):
    """An answer with the answer visual, a supporting visual and an empty one."""
    conversation = await create_conversation(workspace_id, dataset_id)
    await append_user_turn(
        workspace_id, conversation.id, UserTurnDraft(content="How are orders doing?")
    )
    visuals: list[dict[str, object]] = [
        {
            "id": "answer",
            "title": "Orders",
            "sql": "SELECT 42 AS orders",
            "chart": {},
            "query_id": "q-answer",
            "widget_spec": _kpi("Orders", "orders", 42),
        },
        {
            "id": "north",
            "title": "North orders",
            "sql": "SELECT 7 AS north",
            "chart": {},
            "query_id": "q-north",
            "widget_spec": _kpi("North orders", "north", 7),
        },
        {
            "id": "returns",
            "title": "Returns",
            "sql": "SELECT 0 AS returns WHERE false",
            "chart": {},
            "query_id": "q-returns",
            "widget_spec": _kpi("Returns", "returns", 0),
        },
    ]
    turn = await append_assistant_turn(
        workspace_id,
        conversation.id,
        AssistantTurnDraft(
            content=(
                "There were 42 orders.\n\n[[visual:answer]]\n\n"
                "Seven of them came from the north.\n\n[[visual:north]]\n\n"
                "Returns stayed flat.\n\n[[visual:returns]]"
            ),
            sql_runs=[
                _run("q-answer", "SELECT 42 AS orders", [{"orders": 42}]),
                _run("q-north", "SELECT 7 AS north", [{"north": 7}]),
                _run("q-returns", "SELECT 0 AS returns WHERE false", []),
            ],
            widget_spec=_kpi("Orders", "orders", 42),
            visuals=visuals,
            thinking_trace=[],
            state="complete",
            semantic_layer_version="semantic-v1",
            context_policy_version="quality-v1",
        ),
    )
    return conversation, turn


def test_keep_a_supporting_visual_makes_its_own_pin_and_is_idempotent() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        conversation, turn = run_db(_visuals_turn(workspace_id, dataset_id))

        def keep(visual_id: str | None):
            return run_db(
                keep_turn(
                    workspace_id,
                    user_id=user_id,
                    conversation_id=conversation.id,
                    turn_id=turn.id,
                    visual_id=visual_id,
                )
            )

        north = keep("north")
        assert keep("north").pin_id == north.pin_id
        pin = run_db(get_pin(workspace_id, north.pin_id))
        assert pin is not None
        assert pin.visual_id == "north"
        assert pin.sql == "SELECT 7 AS north"
        assert pin.widget_spec["value_key"] == "north"
        assert pin.title == "North orders"
        assert pin.prose == "Seven of them came from the north."
        assert pin.original_question == "How are orders doing?"

        # The answer visual is its own Pin, whole text, no markers.
        answer = keep(None)
        assert answer.pin_id != north.pin_id
        assert keep("answer").pin_id == answer.pin_id
        answer_pin = run_db(get_pin(workspace_id, answer.pin_id))
        assert answer_pin is not None
        assert answer_pin.visual_id == "answer"
        assert answer_pin.sql == "SELECT 42 AS orders"
        assert "[[visual:" not in (answer_pin.prose or "")
        assert "Returns stayed flat." in (answer_pin.prose or "")
        assert _pin_count_for_turn(workspace_id, turn.id) == 2
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_a_pin_without_a_visual_id_counts_as_the_answer_visual() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        conversation, turn = run_db(_visuals_turn(workspace_id, dataset_id))
        first = run_db(
            keep_turn(
                workspace_id,
                user_id=user_id,
                conversation_id=conversation.id,
                turn_id=turn.id,
            )
        )

        async def blank_visual_id() -> None:
            async with metadata_session() as session:
                await session.execute(
                    text("UPDATE pins SET visual_id = NULL WHERE id = :id"),
                    {"id": first.pin_id},
                )
                await session.commit()

        run_db(blank_visual_id())
        again = run_db(
            keep_turn(
                workspace_id,
                user_id=user_id,
                conversation_id=conversation.id,
                turn_id=turn.id,
                visual_id="answer",
            )
        )
        assert again.pin_id == first.pin_id
        assert _pin_count_for_turn(workspace_id, turn.id) == 1
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_keep_refuses_an_empty_visual_and_an_unknown_one() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    try:
        conversation, turn = run_db(_visuals_turn(workspace_id, dataset_id))
        for visual_id, message in (
            ("returns", "no rows"),
            ("gone", "no longer in this answer"),
        ):
            try:
                run_db(
                    keep_turn(
                        workspace_id,
                        user_id=user_id,
                        conversation_id=conversation.id,
                        turn_id=turn.id,
                        visual_id=visual_id,
                    )
                )
            except KeepRefused as exc:
                assert message in exc.message
            else:
                raise AssertionError(f"{visual_id} should be refused")
        assert _pin_count_for_turn(workspace_id, turn.id) == 0
    finally:
        run_db(_cleanup(workspace_id, user_id))
