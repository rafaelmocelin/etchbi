"""Update reading: POST .../tiles/{tile_id}/reading rewrites a view's Reading and
label for a selection with one model call, keeps its title, and is undoable
(RB-5, RB-8)."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.agents.model_client import ToolCall, TurnResponse
from backend.agents.tests.doubles import FakeInsightClient, StubPool
from backend.api.app import create_app
from backend.api.tests.test_chat_api import _auth, _cleanup, _seed, run_db
from backend.query.period_slots import FixedPeriod, PeriodWindow
from backend.reports.build import ViewToPublish, build_report
from backend.shared.db import metadata_session
from backend.shared.errors import CustomerDBQueryError
from backend.storage.conversations import create_conversation
from backend.storage.dashboard_operations import (
    RetitleTileOp,
    get_operation,
    record_operation,
    undo_operation,
)
from backend.storage.pins import get_pin

SLOT_SQL = (
    "SELECT SUM(revenue) FILTER (WHERE day >= {{period_start}} "
    "AND day < {{period_end}}) AS cur, "
    "SUM(revenue) FILTER (WHERE day >= {{previous_start}} "
    "AND day < {{previous_end}}) AS prev FROM orders"
)
AUGUST = FixedPeriod(start=date(2026, 8, 1), end=date(2026, 9, 1))
AUGUST_WINDOW = PeriodWindow(
    date(2026, 8, 1), date(2026, 9, 1), date(2026, 7, 1), date(2026, 8, 1)
)
JULY_RANGE = {"date_range": "2026-07-01:2026-07-31"}


def _async(factory: Callable[..., Any]) -> Callable[..., Awaitable[Any]]:
    """The route awaits its builder; these doubles return their value directly."""

    async def build(*args: Any, **kwargs: Any) -> Any:
        return factory(*args, **kwargs)

    return build


def _reading_turn(reading: str = "Revenue fell 5% from June.") -> TurnResponse:
    return TurnResponse(
        text="",
        tool_calls=[ToolCall("r1", "submit_reading", {"reading": reading})],
        stop_reason="tool_use",
    )


class FailingPool:
    async def execute(self, *args: Any, **kwargs: Any) -> Any:
        raise CustomerDBQueryError("boom")


async def _report(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    dataset_id: uuid.UUID,
):
    conversation = await create_conversation(workspace_id, dataset_id)
    return await build_report(
        workspace_id,
        user_id=user_id,
        conversation_id=conversation.id,
        dataset_id=dataset_id,
        question="August report",
        period=AUGUST,
        window=AUGUST_WINDOW,
        views=[
            ViewToPublish(
                title="Revenue, August vs July",
                sql=SLOT_SQL,
                reading="Revenue rose 10% from July.",
                chart={"type": "number", "y": ["cur"], "compare": "prev"},
                rows=[{"cur": 110, "prev": 100}],
            )
        ],
    )


def _setup(monkeypatch: pytest.MonkeyPatch, *, pool: Any, client: Any):
    import backend.api.routes.dashboards as dashboards_route

    monkeypatch.setattr(dashboards_route, "build_customer_pool", lambda: pool)
    monkeypatch.setattr(
        dashboards_route, "build_insight_client", _async(lambda ws: client)
    )


def _url(workspace_id: uuid.UUID, dashboard_id: uuid.UUID, tile_id: Any) -> str:
    return (
        f"/api/workspaces/{workspace_id}/dashboards/{dashboard_id}"
        f"/tiles/{tile_id}/reading"
    )


def test_update_reading_rewrites_reading_and_label_and_keeps_the_title(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_id, user_id = uuid.uuid4(), uuid.uuid4()
    connection_id, dataset_id = uuid.uuid4(), uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id, role="admin"))
    try:
        built = run_db(_report(workspace_id, user_id, dataset_id))
        tile_id = built.pins[0].id
        model = FakeInsightClient([_reading_turn()])
        pool = StubPool(rows=[{"cur": 95, "prev": 100}])
        _setup(monkeypatch, pool=pool, client=model)

        response = TestClient(create_app()).post(
            _url(workspace_id, built.dashboard.id, tile_id),
            headers=_auth(user_id, workspace_id),
            json={**JULY_RANGE, "filters": []},
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["title"] == "Revenue, August vs July"
        assert body["reading"] == "Revenue fell 5% from June."
        assert body["reading_label"]["period_start"] == "2026-07-01"
        assert body["reading_label"]["previous_start"] == "2026-06-01"
        assert body["reading_label"]["filters"] == []
        pin = run_db(get_pin(workspace_id, tile_id))
        assert pin is not None
        assert pin.prose == "Revenue fell 5% from June."
        assert pin.title == "Revenue, August vs July"
        assert pin.reading_label is not None
        assert pin.reading_label["period_start"] == "2026-07-01"
        assert "result_sha256_v1" in pin.reading_label
        assert "result_sha256_v1" not in body["reading_label"]
        # The pin is updated in place: the SQL (slots and all) is untouched.
        assert pin.sql == SLOT_SQL
        assert pin.current_version_id == built.pins[0].current_version_id

        # One model call, with the view as run for the selection.
        assert len(model.calls) == 1
        system, messages, purpose = model.calls[0]
        assert purpose == "update_reading"
        assert [t["toolSpec"]["name"] for t in model.tool_config["tools"]] == [  # type: ignore[index]
            "submit_reading"
        ]
        request = messages[-1]["content"][0]["text"]
        assert "View title (it stays as it is): Revenue, August vs July" in request
        assert "Current Reading: Revenue rose 10% from July." in request
        assert "Period: July 2026 (2026-07-01 to 2026-08-01, end exclusive)" in request
        assert "written for August 2026, compared with July 2026" in request
        assert "DATE '2026-07-01'" in request and "{{" not in request
        assert "cur | prev" in request and "95 | 100" in request
        assert "Write a new Reading for the selection above" in request
        assert "new title" not in request
        assert system  # the answer skill plus the Dataset capsule, cached as usual

        operation = run_db(get_operation(workspace_id, uuid.UUID(body["operation_id"])))
        assert operation is not None
        assert operation.op_type == "reading_updated" and operation.undoable
        assert operation.summary == "Updated the reading of 'Revenue, August vs July'"
    finally:
        run_db(_cleanup(workspace_id, user_id))


@pytest.mark.parametrize("fresh", [False, True])
def test_reading_uses_the_requested_result_without_replacing_the_saved_view(
    monkeypatch: pytest.MonkeyPatch, fresh: bool
) -> None:
    workspace_id, user_id = uuid.uuid4(), uuid.uuid4()
    connection_id, dataset_id = uuid.uuid4(), uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id, role="admin"))
    try:
        built = run_db(_report(workspace_id, user_id, dataset_id))
        tile_id = built.pins[0].id
        model = FakeInsightClient([_reading_turn()])
        _setup(
            monkeypatch, pool=StubPool(rows=[{"cur": 95, "prev": 100}]), client=model
        )
        client = TestClient(create_app())
        url = _url(workspace_id, built.dashboard.id, tile_id)
        headers = _auth(user_id, workspace_id)
        response = client.post(
            url, headers=headers, json={"force_refresh": True} if fresh else {}
        )
        assert response.status_code == 200, response.text
        assert len(model.calls) == 1
        request = model.calls[0][1][-1]["content"][0]["text"]
        assert ("95 | 100" if fresh else "110 | 100") in request
        pin = run_db(get_pin(workspace_id, tile_id))
        assert pin and pin.last_result_rows == [{"cur": 110, "prev": 100}]
        data_url = url.removesuffix("reading") + "data"
        for live in (False, True):
            view = client.get(data_url, headers=headers, params={"force_refresh": live})
            assert view.status_code == 200
            label = view.json()["reading_label"]
            assert label.get("result_status") == (None if fresh == live else "changed")
            assert "result_sha256_v1" not in label
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_a_title_renamed_by_hand_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    workspace_id, user_id = uuid.uuid4(), uuid.uuid4()
    connection_id, dataset_id = uuid.uuid4(), uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id, role="admin"))
    try:
        built = run_db(_report(workspace_id, user_id, dataset_id))
        tile_id = built.pins[0].id

        async def rename() -> None:
            async with metadata_session() as session:
                await session.execute(
                    text("UPDATE pins SET title = 'My revenue' WHERE id = :id"),
                    {"id": tile_id},
                )
                await session.commit()
            await record_operation(
                workspace_id,
                built.dashboard.id,
                RetitleTileOp(
                    tile_id=str(tile_id),
                    previous_title="Revenue, August vs July",
                    new_title="My revenue",
                ),
                summary="Renamed",
                source="manual",
            )

        run_db(rename())
        _setup(
            monkeypatch,
            pool=StubPool(rows=[{"cur": 95, "prev": 100}]),
            client=FakeInsightClient([_reading_turn()]),
        )

        response = TestClient(create_app()).post(
            _url(workspace_id, built.dashboard.id, tile_id),
            headers=_auth(user_id, workspace_id),
            json=JULY_RANGE,
        )

        assert response.status_code == 200, response.text
        assert response.json()["title"] == "My revenue"
        pin = run_db(get_pin(workspace_id, tile_id))
        assert pin is not None
        assert pin.title == "My revenue"
        assert pin.prose == "Revenue fell 5% from June."
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_a_non_editor_is_refused_and_a_tile_off_the_report_is_not_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_id, user_id = uuid.uuid4(), uuid.uuid4()
    connection_id, dataset_id = uuid.uuid4(), uuid.uuid4()
    run_db(
        _seed(
            workspace_id,
            user_id,
            connection_id,
            dataset_id,
            role="viewer",
            dataset_grant=(True, False),
        )
    )
    try:
        built = run_db(_report(workspace_id, user_id, dataset_id))
        model = FakeInsightClient([_reading_turn()])
        _setup(monkeypatch, pool=StubPool(rows=[{"cur": 1, "prev": 1}]), client=model)
        client = TestClient(create_app())

        refused = client.post(
            _url(workspace_id, built.dashboard.id, built.pins[0].id),
            headers=_auth(user_id, workspace_id),
            json=JULY_RANGE,
        )
        assert refused.status_code == 403, refused.text
        assert model.calls == []
    finally:
        run_db(_cleanup(workspace_id, user_id))

    admin_workspace, admin = uuid.uuid4(), uuid.uuid4()
    admin_connection, admin_dataset = uuid.uuid4(), uuid.uuid4()
    run_db(_seed(admin_workspace, admin, admin_connection, admin_dataset, role="admin"))
    try:
        built = run_db(_report(admin_workspace, admin, admin_dataset))
        model = FakeInsightClient([_reading_turn()])
        _setup(monkeypatch, pool=StubPool(rows=[{"cur": 1, "prev": 1}]), client=model)
        missing = TestClient(create_app()).post(
            _url(admin_workspace, built.dashboard.id, uuid.uuid4()),
            headers=_auth(admin, admin_workspace),
            json=JULY_RANGE,
        )
        assert missing.status_code == 404, missing.text
        assert model.calls == []
    finally:
        run_db(_cleanup(admin_workspace, admin))


@pytest.mark.parametrize("selection", [JULY_RANGE, {"force_refresh": True}])
def test_a_failed_run_or_an_empty_result_is_a_409_with_no_model_call(
    monkeypatch: pytest.MonkeyPatch,
    selection: dict[str, object],
) -> None:
    workspace_id, user_id = uuid.uuid4(), uuid.uuid4()
    connection_id, dataset_id = uuid.uuid4(), uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id, role="admin"))
    try:
        built = run_db(_report(workspace_id, user_id, dataset_id))
        tile_id = built.pins[0].id
        model = FakeInsightClient([_reading_turn()])
        client = TestClient(create_app())

        _setup(monkeypatch, pool=FailingPool(), client=model)
        failed = client.post(
            _url(workspace_id, built.dashboard.id, tile_id),
            headers=_auth(user_id, workspace_id),
            json=selection,
        )
        assert failed.status_code == 409, failed.text
        assert "could not run for this selection" in failed.json()["detail"]

        _setup(monkeypatch, pool=StubPool(rows=[]), client=model)
        empty = client.post(
            _url(workspace_id, built.dashboard.id, tile_id),
            headers=_auth(user_id, workspace_id),
            json=selection,
        )
        assert empty.status_code == 409, empty.text
        assert empty.json()["detail"] == "Nothing to describe for this selection."

        assert model.calls == []
        pin = run_db(get_pin(workspace_id, tile_id))
        assert pin is not None and pin.prose == "Revenue rose 10% from July."
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_a_reminder_is_sent_once_then_a_missing_reading_is_a_502(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_id, user_id = uuid.uuid4(), uuid.uuid4()
    connection_id, dataset_id = uuid.uuid4(), uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id, role="admin"))
    try:
        built = run_db(_report(workspace_id, user_id, dataset_id))
        tile_id = built.pins[0].id
        pool = StubPool(rows=[{"cur": 95, "prev": 100}])
        client = TestClient(create_app())

        forgetful = FakeInsightClient(
            [TurnResponse(text="Revenue fell.", tool_calls=[])]
        )
        _setup(monkeypatch, pool=pool, client=forgetful)
        failed = client.post(
            _url(workspace_id, built.dashboard.id, tile_id),
            headers=_auth(user_id, workspace_id),
            json=JULY_RANGE,
        )
        assert failed.status_code == 502, failed.text
        assert failed.json()["detail"] == "Couldn't update the reading; try again."
        assert len(forgetful.calls) == 2
        assert "submit_reading" in forgetful.calls[1][1][-1]["content"][0]["text"]
        pin = run_db(get_pin(workspace_id, tile_id))
        assert pin is not None and pin.prose == "Revenue rose 10% from July."

        recovers = FakeInsightClient(
            [TurnResponse(text="", tool_calls=[]), _reading_turn()]
        )
        _setup(monkeypatch, pool=pool, client=recovers)
        ok = client.post(
            _url(workspace_id, built.dashboard.id, tile_id),
            headers=_auth(user_id, workspace_id),
            json=JULY_RANGE,
        )
        assert ok.status_code == 200, ok.text
        assert len(recovers.calls) == 2
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_undo_restores_the_old_reading_and_label(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_id, user_id = uuid.uuid4(), uuid.uuid4()
    connection_id, dataset_id = uuid.uuid4(), uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id, role="admin"))
    try:
        built = run_db(_report(workspace_id, user_id, dataset_id))
        tile_id = built.pins[0].id
        before = run_db(get_pin(workspace_id, tile_id))
        assert before is not None
        _setup(
            monkeypatch,
            pool=StubPool(rows=[{"cur": 95, "prev": 100}]),
            client=FakeInsightClient([_reading_turn()]),
        )
        response = TestClient(create_app()).post(
            _url(workspace_id, built.dashboard.id, tile_id),
            headers=_auth(user_id, workspace_id),
            json=JULY_RANGE,
        )
        operation_id = uuid.UUID(response.json()["operation_id"])

        async def undo() -> None:
            async with metadata_session() as session:
                await undo_operation(session, operation_id, workspace_id=workspace_id)

        run_db(undo())
        after = run_db(get_pin(workspace_id, tile_id))
        assert after is not None
        assert after.prose == before.prose
        assert after.title == before.title
        assert after.reading_label == before.reading_label
        undone = run_db(get_operation(workspace_id, operation_id))
        assert undone is not None and undone.status == "undone"
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_undo_refuses_when_the_reading_changed_since() -> None:
    from backend.reports.reading import WrittenReading, save_reading
    from backend.shared.errors import OperationStateConflictError

    workspace_id, user_id = uuid.uuid4(), uuid.uuid4()
    connection_id, dataset_id = uuid.uuid4(), uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id, role="admin"))
    try:
        built = run_db(_report(workspace_id, user_id, dataset_id))
        tile_id = built.pins[0].id
        first = run_db(
            save_reading(
                workspace_id,
                dashboard_id=built.dashboard.id,
                tile_id=tile_id,
                written=WrittenReading(reading="One."),
                label={"written_at": "2026-10-01T00:00:00+00:00", "filters": []},
            )
        )
        run_db(
            save_reading(
                workspace_id,
                dashboard_id=built.dashboard.id,
                tile_id=tile_id,
                written=WrittenReading(reading="Two."),
                label={"written_at": "2026-10-02T00:00:00+00:00", "filters": []},
            )
        )

        async def undo() -> None:
            async with metadata_session() as session:
                await undo_operation(
                    session, first.operation.id, workspace_id=workspace_id
                )

        with pytest.raises(OperationStateConflictError):
            run_db(undo())
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_the_request_names_the_selection_sql_and_at_most_fifty_rows() -> None:
    from backend.reports.reading import (
        MAX_ROWS,
        reading_request,
        selection_in_words,
    )

    selection = selection_in_words(AUGUST_WINDOW, [("squad", ["North", "South"])])
    assert "Period: August 2026 (2026-08-01 to 2026-09-01, end exclusive)" in selection
    assert (
        "Previous period: July 2026 (2026-07-01 to 2026-08-01, end exclusive)"
        in selection
    )
    assert "Filters: squad = North, South" in selection
    assert "not filtered by period" in selection_in_words(None, [])
    assert "Filters: none" in selection_in_words(None, [])

    rows = [{"n": index} for index in range(MAX_ROWS + 5)]
    request = reading_request(
        title="T", reading=None, selection=selection, sql="SELECT 1", rows=rows
    )
    assert "Current Reading: (none)" in request
    # The selection and its rows come before the text being replaced.
    assert request.index("Selection to write for") < request.index("View title")
    assert f"{MAX_ROWS + 5} rows; the first {MAX_ROWS} are shown" in request
    assert f"\n{MAX_ROWS - 1}\n" in request and f"\n{MAX_ROWS}\n" not in request


def test_the_tool_asks_for_the_reading_only_and_a_title_from_the_model_is_ignored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.reports.reading import SUBMIT_READING_TOOL

    schema = SUBMIT_READING_TOOL["toolSpec"]["inputSchema"]["json"]
    assert list(schema["properties"]) == ["reading"]
    assert schema["required"] == ["reading"]

    workspace_id, user_id = uuid.uuid4(), uuid.uuid4()
    connection_id, dataset_id = uuid.uuid4(), uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id, role="admin"))
    try:
        built = run_db(_report(workspace_id, user_id, dataset_id))
        tile_id = built.pins[0].id
        chatty = TurnResponse(
            text="",
            tool_calls=[
                ToolCall(
                    "r1",
                    "submit_reading",
                    {"title": "Another title", "reading": "Revenue fell 5%."},
                )
            ],
            stop_reason="tool_use",
        )
        _setup(
            monkeypatch,
            pool=StubPool(rows=[{"cur": 95, "prev": 100}]),
            client=FakeInsightClient([chatty]),
        )
        response = TestClient(create_app()).post(
            _url(workspace_id, built.dashboard.id, tile_id),
            headers=_auth(user_id, workspace_id),
            json=JULY_RANGE,
        )
        assert response.status_code == 200, response.text
        pin = run_db(get_pin(workspace_id, tile_id))
        assert pin is not None
        assert pin.prose == "Revenue fell 5%."
        assert pin.title == "Revenue, August vs July"
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_the_request_carries_the_totals_of_all_rows_not_only_those_shown() -> None:
    from backend.reports.reading import MAX_ROWS, reading_request

    sql = 'SELECT squad, SUM(revenue) AS revenue FROM "public"."orders" GROUP BY squad'
    rows = [{"squad": f"S{index}", "revenue": 10} for index in range(MAX_ROWS + 5)]
    request = reading_request(
        title="T", reading=None, selection="S", sql=sql, rows=rows
    )
    assert f'Totals of all rows: {{"revenue": {10 * (MAX_ROWS + 5)}}}' in request
    # After the rows, before the SQL.
    assert request.index("the first 50 are shown") < request.index("Totals of all rows")
    assert request.index("Totals of all rows") < request.index("SQL as run")

    without = reading_request(
        title="T", reading=None, selection="S", sql="SELECT 1", rows=rows
    )
    assert "Totals of all rows" not in without


def test_periods_are_named_as_a_reader_names_them() -> None:
    """Update reading names the periods in words, so the model does not repeat
    the months the old text named."""
    from datetime import date

    from backend.query.period_slots import PeriodWindow
    from backend.reports.reading import (
        period_in_words,
        reading_request,
        window_in_words,
    )

    assert period_in_words(date(2026, 7, 1), date(2026, 8, 1)) == "July 2026"
    assert period_in_words(date(2026, 6, 1), date(2026, 9, 1)) == "June to August 2026"
    assert (
        period_in_words(date(2025, 12, 1), date(2026, 2, 1))
        == "December 2025 to January 2026"
    )
    assert (
        period_in_words(date(2026, 7, 3), date(2026, 7, 10))
        == "3 Jul 2026 to 9 Jul 2026"
    )
    august = PeriodWindow(
        start=date(2026, 8, 1),
        end=date(2026, 9, 1),
        previous_start=date(2026, 7, 1),
        previous_end=date(2026, 8, 1),
    )
    assert window_in_words(august) == "August 2026, compared with July 2026"
    request = reading_request(
        title="T",
        reading="R",
        selection="S",
        sql="SELECT 1",
        rows=[{"n": 1}],
        written_for=window_in_words(august),
    )
    assert "written for August 2026, compared with July 2026" in request
