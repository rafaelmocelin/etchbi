"""`edit_report` in the answer loop: mechanical acceptance, only named views run."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Mapping
from datetime import date
from typing import Any

import pytest

from backend.agents.answer_loop import (
    FILTER_SUM_ERROR,
    NO_REPORT_TO_EDIT_ERROR,
    TYPED_PERIOD_ERROR,
    AnswerLoop,
    AnswerTurnResult,
    PublishedReport,
    _source_correspondence_error,
)
from backend.agents.model_client import ToolCall
from backend.agents.tests.test_answer_loop import (
    REGION_ROWS,
    SLOT_SQL,
    VIEW_ROWS,
    Pool,
    ScriptedClient,
    _context,
    _response,
    _sql,
    _tool_result_json,
)
from backend.query.period_slots import FixedPeriod, PresetPeriod
from backend.reports.view_run import EditableView, ReportEditToApply
from backend.shared.errors import CustomerDBQueryError, ReportBuildRefused
from backend.shared.sse_events import SSEEvent, TypedSSEEvent

AUGUST_PERIOD = FixedPeriod(start=date(2026, 8, 1), end=date(2026, 9, 1))
JULY = {"kind": "fixed", "start": "2026-07-01", "end": "2026-08-01"}
SQL_A = "SELECT 1 AS a FROM t /* view a */"
SQL_B = "SELECT 2 AS b FROM t /* view b */"
SQL_C = "SELECT 3 AS c FROM t /* view c */"
CHANGED_ROWS: list[dict[str, object]] = [{"cur": 1, "prev": 2}]


def _views() -> dict[str, EditableView]:
    return {
        "id-a": EditableView("id-a", "Signups by day", SQL_A, "Reading a."),
        "id-b": EditableView("id-b", "Revenue", SQL_B, "Reading b."),
        "id-c": EditableView("id-c", "Squads", SQL_C, "Reading c."),
    }


class _Editor:
    """The report as the route snapshots it; records what the loop applies."""

    def __init__(
        self,
        views: Mapping[str, EditableView] | None = None,
        period: FixedPeriod | PresetPeriod | None = AUGUST_PERIOD,
        refuse: str | None = None,
    ) -> None:
        self._views = views if views is not None else _views()
        self._period = period
        self._refuse = refuse
        self.applied: list[ReportEditToApply] = []

    def views(self) -> Mapping[str, EditableView]:
        return self._views

    def current_period(self) -> FixedPeriod | PresetPeriod | None:
        return self._period

    async def apply(self, edit: ReportEditToApply) -> PublishedReport:
        if self._refuse is not None:
            raise ReportBuildRefused(self._refuse)
        self.applied.append(edit)
        batch_add = bool(edit.changes) and all(
            change.action == "add" and change.source_id for change in edit.changes
        )
        summary = (
            f"Added {len(edit.changes)} views"
            if batch_add
            else "Edited the report"
        )
        return PublishedReport(operation_id=uuid.uuid4(), summary=summary)


def _edit(call_id: str = "edit", **fields: Any) -> ToolCall:
    fields.setdefault("markdown", "Done.")
    return ToolCall(call_id, "edit_report", fields)


async def _run_edit(
    script: list[object],
    pool: Pool | None = None,
    *,
    editor: _Editor | None = None,
    relation: tuple[str | None, str] | None = None,
    period_anchor: date | None = None,
    report_source_ids: tuple[str, ...] = (),
) -> tuple[AnswerTurnResult, list[TypedSSEEvent], ScriptedClient, Pool]:
    client = ScriptedClient(script)
    the_pool = pool or Pool()
    events: list[TypedSSEEvent] = []

    async def sink(event: TypedSSEEvent) -> None:
        events.append(event)

    loop = AnswerLoop(
        workspace_id=uuid.uuid4(),
        connection_id=uuid.uuid4(),
        dataset_id=uuid.uuid4(),
        conversation_id=uuid.uuid4(),
        client=client,
        customer_pool=the_pool,
        event_sink=sink,
        compiled_context=_context(),
        relation=relation,
        period_anchor=period_anchor,
        report_editor=editor,
        report_source_ids=report_source_ids,
        model_retry_base_delay_seconds=0,
    )
    result = await loop.run("Change the report")
    return result, events, client, the_pool


def _sync(*args: Any, **kwargs: Any) -> Any:
    return asyncio.run(_run_edit(*args, **kwargs))


def test_edit_report_runs_only_added_and_changed_views_and_applies_them() -> None:
    """The editor gets the add and update changes with their rows; a remove carries
    no run and an untouched view is never run."""
    editor = _Editor()
    changes = [
        {
            "action": "add",
            "title": "Refunds",
            "sql": SLOT_SQL,
            "reading": "R.",
            "chart": {"type": "number", "y": ["cur"]},
        },
        {
            "action": "update",
            "view_id": "id-b",
            "sql": SQL_B + " /* v2 */",
            "reading": "New reading b.",
        },
        {"action": "update", "view_id": "id-c", "chart": {"type": "table"}},
        {"action": "remove", "view_id": "id-a"},
    ]
    result, events, client, pool = _sync(
        [
            # The model reads the rows its new Readings describe first.
            _response("Checking.", _sql("q1", "SELECT 1"), _sql("q2", "SELECT 2")),
            _response("Editing.", _edit(changes=changes)),
        ],
        Pool(VIEW_ROWS, CHANGED_ROWS, VIEW_ROWS, CHANGED_ROWS, [{"c": 3}]),
        editor=editor,
    )

    assert result.state == "complete"
    assert result.terminal_reason == "edit_report"
    assert result.content == "Done."
    assert result.widget_spec is None
    applied = next(e for e in events if e.event == SSEEvent.DASHBOARD_OP_APPLIED)
    assert result.operation_ids == [applied.payload.operation_id]  # type: ignore[union-attr]
    # Three view runs only: the add, the changed SQL, and view c's own SQL (a
    # chart change redraws it from rows, and needs no new Reading, so its rows
    # need not have been seen). View a's SQL (removed) and the others never ran.
    assert len(pool.calls) == 5
    assert "DATE '2026-08-01'" in pool.calls[2][0] and "{{" not in pool.calls[2][0]
    assert pool.calls[3][0].startswith(SQL_B)
    assert pool.calls[4][0] == SQL_C
    assert all(SQL_A not in sql for sql, _purpose in pool.calls)
    (edit,) = editor.applied
    assert [(c.action, c.view_id) for c in edit.changes] == [
        ("add", None),
        ("update", "id-b"),
        ("update", "id-c"),
        ("remove", "id-a"),
    ]
    assert edit.changes[0].rows == VIEW_ROWS
    assert edit.changes[0].chart == {"type": "number", "y": ["cur"]}
    assert edit.changes[1].rows == CHANGED_ROWS
    assert edit.changes[1].reading == "New reading b."
    assert edit.changes[2].rows == [{"c": 3}]
    assert edit.changes[2].sql is None
    assert edit.changes[3].rows is None
    assert edit.period is None and edit.title is None
    assert edit.window.start == date(2026, 8, 1)
    # Runs of add and update changes are the designated ones, by change index.
    designated = [run for run in result.sql_runs if run.get("designated")]
    assert [run["view_index"] for run in designated] == [0, 1, 2]
    assert applied.payload.op == "report_edited"  # type: ignore[union-attr]
    assert applied.payload.undoable is True  # type: ignore[union-attr]
    assert [e.event for e in events].count(SSEEvent.PROSE_CHUNK) == 1
    assert SSEEvent.WIDGET not in [e.event for e in events]
    assert len(client.calls) == 2


def test_batch_edit_rejects_an_omitted_source_before_applying() -> None:
    editor = _Editor()
    result, _events, client, _pool = _sync(
        [
            _response(
                "Checking.",
                _sql("q1", "SELECT 1"),
                _sql("q2", "SELECT 2"),
            ),
            _response(
                "Trying.",
                _edit(
                    changes=[
                        {
                            "action": "add",
                            "source_id": "daily",
                            "title": "Daily",
                            "sql": SLOT_SQL,
                            "reading": "Daily reading.",
                        }
                    ]
                ),
            ),
            _response(
                "Finished.",
                ToolCall("answer", "submit_answer", {"markdown": "No edit."}),
            ),
        ],
        Pool(VIEW_ROWS),
        editor=editor,
        report_source_ids=("daily", "comparison"),
    )

    assert result.state == "incomplete"
    assert result.terminal_reason == "report_batch_failed"
    assert "No report views were added" in result.content
    assert editor.applied == []
    assert "do not match the requested views" in str(client.calls[-1])


@pytest.mark.parametrize(
    "submitted",
    [[None, "comparison"], ["daily", "daily"], ["comparison", "daily"]],
)
def test_source_correspondence_rejects_missing_duplicate_or_wrong_ids(
    submitted: list[object],
) -> None:
    assert _source_correspondence_error(
        submitted, ("daily", "comparison")
    ) is not None


def test_batch_edit_applies_both_source_views_in_one_ordered_edit() -> None:
    editor = _Editor()
    result, _events, _client, _pool = _sync(
        [
            _response(
                "Checking.",
                _sql("q1", "SELECT 1"),
                _sql("q2", "SELECT 2"),
            ),
            _response(
                "Added.",
                _edit(
                    changes=[
                        {
                            "action": "add",
                            "source_id": "daily",
                            "title": "Daily",
                            "sql": SLOT_SQL,
                            "reading": "Daily reading.",
                        },
                        {
                            "action": "add",
                            "source_id": "comparison",
                            "title": "Comparison",
                            "sql": SLOT_SQL,
                            "reading": "Comparison reading.",
                        },
                    ]
                ),
            ),
        ],
        Pool(VIEW_ROWS, VIEW_ROWS),
        editor=editor,
        report_source_ids=("daily", "comparison"),
    )

    assert result.terminal_reason == "edit_report"
    assert result.content == "Added 2 views"
    assert len(editor.applied) == 1
    assert [change.source_id for change in editor.applied[0].changes] == [
        "daily",
        "comparison",
    ]


def test_batch_edit_query_failure_cannot_finish_as_a_successful_answer() -> None:
    editor = _Editor()
    result, _events, _client, _pool = _sync(
        [
            _response(
                "Adding both.",
                _edit(
                    changes=[
                        {
                            "action": "add",
                            "source_id": "daily",
                            "title": "Daily",
                            "sql": SLOT_SQL,
                            "reading": "Daily reading.",
                        },
                        {
                            "action": "add",
                            "source_id": "comparison",
                            "title": "Comparison",
                            "sql": SLOT_SQL,
                            "reading": "Comparison reading.",
                        },
                    ]
                ),
            ),
            _response(
                "No report change.",
                ToolCall("answer", "submit_answer", {"markdown": "No report change."}),
            ),
        ],
        Pool(VIEW_ROWS, CustomerDBQueryError("query failed")),
        editor=editor,
        report_source_ids=("daily", "comparison"),
    )

    assert result.state == "incomplete"
    assert result.terminal_reason == "report_batch_failed"
    assert "No report views were added" in result.content
    assert editor.applied == []
    assert result.operation_ids == []


def test_a_period_only_edit_runs_nothing_and_applies() -> None:
    """A new default period needs no view runs: the views follow the Period control."""
    editor = _Editor()
    result, _events, _client, pool = _sync(
        [_response("", _edit(period=JULY))], editor=editor
    )

    assert result.terminal_reason == "edit_report"
    assert pool.calls == []
    (edit,) = editor.applied
    assert edit.changes == []
    assert edit.period == FixedPeriod(start=date(2026, 7, 1), end=date(2026, 8, 1))
    assert edit.window.start == date(2026, 7, 1)
    assert edit.window.previous_start == date(2026, 6, 1)


# --- a period change is written from the new period's rows (RB-11) ----------


def _slot_views() -> dict[str, EditableView]:
    return {
        "id-s": EditableView("id-s", "FTDs by operator", SLOT_SQL, "Reading s."),
        "id-a": EditableView("id-a", "Signups by day", SQL_A, "Reading a."),
    }


def test_a_period_change_hands_back_the_new_periods_rows_before_it_applies() -> None:
    """ "Changed to July. Goldline led with 1,343 FTDs" was August's figure: the
    message about a new period is accepted only once its rows have been read."""
    editor = _Editor(views=_slot_views())
    result, _events, client, pool = _sync(
        [_response("", _edit(period=JULY, markdown="July: 110 FTDs."))],
        Pool(VIEW_ROWS),
        editor=editor,
    )

    error = _tool_result_json(client.calls[1])["error"]
    assert error.startswith("The report was not changed. You had not read its views")
    assert "2026-07-01 to 2026-08-01" in error
    assert 'View id-s ("FTDs by operator"): ' in error
    assert '"cur": 110' in error
    # A view without slots shows the same rows for any period: not run, not listed.
    assert "id-a" not in error
    # The same call, now that the rows were read, applies; nothing is run twice.
    assert len(pool.calls) == 1
    assert "DATE '2026-07-01'" in pool.calls[0][0]
    (edit,) = editor.applied
    assert edit.period == FixedPeriod(start=date(2026, 7, 1), end=date(2026, 8, 1))
    assert result.content == "July: 110 FTDs."
    assert result.terminal_reason == "edit_report"


def test_a_period_change_with_unseen_values_is_rejected_and_seen_ones_apply() -> None:
    """Unseen values for the new period go back; the same views with rows the
    model read (in another shape) apply."""
    editor = _Editor(views=_slot_views())
    _result, _events, client, _pool = _sync(
        [
            _response("", _sql("q1", "SELECT 1")),
            _response("", _edit(period=JULY, markdown="July: 7 FTDs.")),
        ],
        Pool(VIEW_ROWS, [{"cur": 110, "prev": 7}]),
        editor=editor,
    )

    error = _tool_result_json(client.calls[2])["error"]
    assert error.startswith("The report was not changed. You had not read its views")
    assert '"prev": 7' in error
    # Nothing applied on the rejection; the repeated call applies once the
    # rows it came back with were read.
    assert len(client.calls) == 3
    assert len(editor.applied) == 1

    seen_editor = _Editor(views=_slot_views())
    _result, _events, seen_client, _pool = _sync(
        [
            _response("", _sql("q1", "SELECT 1")),
            _response("", _edit(period=JULY, markdown="July: 110 FTDs.")),
        ],
        Pool(VIEW_ROWS, [{"last": 100, "this": 110}]),
        editor=seen_editor,
    )

    assert len(seen_client.calls) == 2
    assert len(seen_editor.applied) == 1


def test_a_period_change_whose_rows_were_already_read_applies_at_once() -> None:
    editor = _Editor(views=_slot_views())
    july = SLOT_SQL.replace("{{period_start}}", "DATE '2026-07-01'")
    july = july.replace("{{period_end}}", "DATE '2026-08-01'")
    july = july.replace("{{previous_start}}", "DATE '2026-06-01'")
    july = july.replace("{{previous_end}}", "DATE '2026-07-01'")
    _result, _events, client, _pool = _sync(
        [_response("", _sql("q1", july)), _response("", _edit(period=JULY))],
        Pool(VIEW_ROWS),
        editor=editor,
    )

    assert len(client.calls) == 2
    assert len(editor.applied) == 1


def test_a_view_removed_in_the_same_edit_is_not_read_for_the_new_period() -> None:
    editor = _Editor(views=_slot_views())
    _result, _events, client, pool = _sync(
        [
            _response(
                "",
                _edit(period=JULY, changes=[{"action": "remove", "view_id": "id-s"}]),
            )
        ],
        editor=editor,
    )

    assert pool.calls == []
    assert len(client.calls) == 1
    assert len(editor.applied) == 1


def test_a_view_that_fails_for_the_new_period_is_a_problem_and_nothing_applies() -> (
    None
):
    editor = _Editor(views=_slot_views())
    _result, _events, client, _pool = _sync(
        [
            _response("", _edit(period=JULY)),
            _response("", ToolCall("s", "submit_answer", {"markdown": "Ok."})),
        ],
        Pool(CustomerDBQueryError("column x does not exist")),
        editor=editor,
    )

    error = _tool_result_json(client.calls[1])["error"]
    assert error.startswith("The report was not changed. Fix these")
    assert 'View id-s ("FTDs by operator")' in error
    assert editor.applied == []


def test_an_edit_without_a_period_reads_no_untouched_view() -> None:
    editor = _Editor(views=_slot_views())
    _result, _events, client, pool = _sync(
        [_response("", _edit(title="Operators"))], editor=editor
    )

    assert pool.calls == []
    assert len(client.calls) == 1
    assert editor.applied[0].title == "Operators"


def test_an_edit_receipt_names_a_view_that_counts_different_rows() -> None:
    views = {
        "id-a": EditableView("id-a", "Signups", SQL_A + " WHERE NOT is_manual", "R"),
        "id-b": EditableView("id-b", "FTDs", SQL_B + " WHERE is_manual = false", "R"),
    }
    editor = _Editor(views=views)
    _result, events, _client, _pool = _sync(
        [
            _response(
                "",
                _edit(
                    changes=[
                        {
                            "action": "add",
                            "title": "Squads",
                            "sql": SLOT_SQL,
                            "reading": "R",
                        }
                    ]
                ),
            )
        ],
        Pool(VIEW_ROWS),
        editor=editor,
    )

    (event,) = [e for e in events if e.event == SSEEvent.DASHBOARD_OP_APPLIED]
    assert event.payload.summary == (  # type: ignore[union-attr]
        'Edited the report · Counts different rows from the other views: "Squads"'
    )


# --- the report's own dates typed into a view (RB-11) -----------------------


def test_a_view_typing_the_reports_dates_does_not_follow_the_period() -> None:
    typed = (
        "SELECT squad, SUM(ftd) AS ftds FROM t WHERE date >= '2026-08-01' "
        "AND date < '2026-09-01' GROUP BY 1"
    )
    editor = _Editor()
    _result, _events, client, pool = _sync(
        [
            _response(
                "",
                _edit(
                    changes=[
                        {
                            "action": "add",
                            "title": "Squads",
                            "sql": typed,
                            "reading": "R",
                        }
                    ]
                ),
            ),
            _response("", _edit("e2", title="Operators")),
        ],
        editor=editor,
    )

    error = _tool_result_json(client.calls[1])["error"]
    assert TYPED_PERIOD_ERROR.format(dates="2026-08-01, 2026-09-01") in error
    assert "{{period_start}}" in error
    assert pool.calls == []


def test_a_new_period_is_the_window_the_changed_views_run_for() -> None:
    """With `period` and a change, the change runs for the new period's window."""
    editor = _Editor()
    _result, _events, _client, pool = _sync(
        [
            _response(
                "",
                _edit(
                    period=JULY,
                    changes=[
                        {"action": "add", "title": "T", "sql": SLOT_SQL, "reading": "R"}
                    ],
                ),
            )
        ],
        editor=editor,
    )

    assert "DATE '2026-07-01'" in pool.calls[0][0]
    assert "DATE '2026-06-01'" in pool.calls[0][0]


def test_a_title_only_edit_and_a_reading_only_update_run_nothing() -> None:
    editor = _Editor()
    _result, _events, _client, pool = _sync(
        [
            _response(
                "",
                _edit(
                    title="  Q3 report ",
                    changes=[
                        {"action": "update", "view_id": "id-a", "reading": "Fresh."}
                    ],
                ),
            )
        ],
        editor=editor,
    )

    assert pool.calls == []
    (edit,) = editor.applied
    assert edit.title == "Q3 report"
    assert edit.changes[0].reading == "Fresh."
    assert edit.changes[0].rows is None


def test_a_title_update_reruns_the_views_existing_sql() -> None:
    """The widget is redrawn from rows, so a title change runs the view's own SQL."""
    editor = _Editor()
    _result, _events, _client, pool = _sync(
        [
            _response(
                "",
                _edit(
                    changes=[{"action": "update", "view_id": "id-b", "title": "Sales"}]
                ),
            )
        ],
        Pool([{"b": 2}]),
        editor=editor,
    )

    assert [sql for sql, _purpose in pool.calls] == [SQL_B]
    assert editor.applied[0].changes[0].rows == [{"b": 2}]


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        pytest.param(
            {"markdown": " ", "period": JULY}, "needs `markdown`", id="no-markdown"
        ),
        pytest.param(
            {}, "at least one of `changes`, `title` or `period`", id="empty-edit"
        ),
        pytest.param(
            {"changes": [{"action": "remove", "view_id": "nope"}]},
            'Change 1 of 1 (remove "nope")',
            id="unknown-view",
        ),
        pytest.param(
            {"changes": [{"action": "remove", "view_id": "nope"}]},
            'id-a ("Signups by day")',
            id="unknown-view-lists-valid-ids",
        ),
        pytest.param(
            {
                "changes": [
                    {"action": "update", "view_id": "id-a", "reading": "x"},
                    {"action": "remove", "view_id": "id-a"},
                ]
            },
            "more than one change",
            id="a-view-named-twice",
        ),
        pytest.param(
            {"changes": [{"action": "add", "title": "T"}]},
            'Change 1 of 1 (add "T"): an add needs `sql`, `reading`',
            id="add-missing-fields",
        ),
        pytest.param(
            {"changes": [{"action": "update", "view_id": "id-a"}]},
            "at least one of `title`, `sql`, `reading`, `chart` or `breakdown`",
            id="empty-update",
        ),
        pytest.param(
            {"changes": [{"action": "update", "view_id": "id-a", "sql": SQL_A}]},
            "needs a new `reading`",
            id="new-sql-without-reading",
        ),
        pytest.param(
            {"changes": [{"action": "rename"}]},
            '"add", "update" or "remove"',
            id="unknown-action",
        ),
        pytest.param(
            {"period": {"kind": "fixed", "start": "2026-08-01"}},
            "`period` is not valid",
            id="bad-period",
        ),
        pytest.param(
            {
                "changes": [
                    {"action": "remove", "view_id": "id-a"},
                    {"action": "remove", "view_id": "id-b"},
                    {"action": "remove", "view_id": "id-c"},
                ]
            },
            "keeps at least one view",
            id="would-leave-no-views",
        ),
    ],
)
def test_acceptance_errors_come_back_once_and_the_model_can_resubmit(
    arguments: dict[str, Any], expected: str
) -> None:
    """Every mechanical problem returns as one numbered tool error; a corrected
    call is then applied."""
    editor = _Editor()
    arguments.setdefault("markdown", "Done.")
    good = _edit("e2", period=JULY)
    result, _events, client, pool = _sync(
        [_response("", ToolCall("e1", "edit_report", arguments)), _response("", good)],
        editor=editor,
    )

    error = _tool_result_json(client.calls[1])["error"]
    assert expected in error
    assert pool.calls == []
    assert len(editor.applied) == 1
    assert editor.applied[0].period is not None
    assert result.terminal_reason == "edit_report"


def test_a_view_that_fails_to_run_is_reported_with_its_change_number() -> None:
    """A change whose SQL fails (or returns no rows) names itself; none are applied."""
    editor = _Editor()
    result, _events, client, _pool = _sync(
        [
            _response(
                "",
                _edit(
                    changes=[
                        {
                            "action": "add",
                            "title": "Empty",
                            "sql": SLOT_SQL,
                            "reading": "R",
                        },
                        {"action": "update", "view_id": "id-b", "reading": "ok"},
                    ]
                ),
            ),
            _response("", _edit("e2", period=JULY)),
        ],
        Pool([]),
        editor=editor,
    )

    error = _tool_result_json(client.calls[1])["error"]
    assert 'Change 1 of 2 (add "Empty")' in error
    assert "no rows" in error
    assert "Change 2" not in error
    assert "edit_report again with all the changes" in error
    assert len(editor.applied) == 1
    assert result.terminal_reason == "edit_report"


def test_a_view_that_does_not_read_the_table_is_a_typed_values_error() -> None:
    editor = _Editor()
    _result, _events, client, pool = _sync(
        [
            _response(
                "",
                _edit(
                    changes=[
                        {
                            "action": "add",
                            "title": "Typed",
                            "sql": "SELECT 1 AS x",
                            "reading": "R",
                        }
                    ]
                ),
            ),
            _response("", _edit("e2", period=JULY)),
        ],
        editor=editor,
        relation=("public", "t"),
    )

    assert (
        "does not read the dataset table" in _tool_result_json(client.calls[1])["error"]
    )
    assert pool.calls == []


def test_edit_report_without_a_report_is_an_error() -> None:
    """With no report editor, edit_report returns the build-one error."""
    result, _events, client, pool = _sync(
        [
            _response("", _edit(period=JULY)),
            _response("", ToolCall("s", "submit_answer", {"markdown": "Ok."})),
        ],
        editor=None,
    )

    assert _tool_result_json(client.calls[1])["error"] == NO_REPORT_TO_EDIT_ERROR
    assert pool.calls == []
    assert result.terminal_reason == "submit_answer"


def test_a_report_with_no_period_asks_for_one() -> None:
    """No period on the report and none given: the model is asked for one."""
    editor = _Editor(period=None)
    _result, _events, client, _pool = _sync(
        [
            _response(
                "",
                _edit(
                    changes=[{"action": "update", "view_id": "id-a", "reading": "x"}]
                ),
            ),
            _response("", _edit("e2", period=JULY)),
        ],
        editor=editor,
    )

    error = _tool_result_json(client.calls[1])["error"]
    assert error == "This report has no period yet; give `period`."
    assert len(editor.applied) == 1


def test_a_refused_edit_is_the_turns_text() -> None:
    """Access refusals are not the model's to fix: the user reads why."""
    editor = _Editor(refuse="You can look at this report, but you cannot change it.")
    result, events, client, _pool = _sync(
        [_response("", _edit(period=JULY))], editor=editor
    )

    assert result.content == "You can look at this report, but you cannot change it."
    assert result.state == "complete"
    assert result.terminal_reason == "report_refused"
    assert result.operation_ids == []
    assert SSEEvent.DASHBOARD_OP_APPLIED not in [e.event for e in events]
    assert len(client.calls) == 1


def test_edit_report_text_is_not_narration() -> None:
    """A response that calls edit_report is writing the message; its text is not
    recorded as a trace entry."""
    result, _events, _client, _pool = _sync(
        [_response("Here is the change.", _edit(period=JULY))], editor=_Editor()
    )

    assert result.thinking_trace == []


def test_edit_report_is_offered_only_with_a_report_editor() -> None:
    with_editor = AnswerLoop._tool_config([], editing=True)["tools"]
    without = AnswerLoop._tool_config([], editing=False)["tools"]

    assert [t["toolSpec"]["name"] for t in with_editor] == [
        "run_sql",
        "submit_answer",
        "submit_report",
        "edit_report",
    ]
    assert [t["toolSpec"]["name"] for t in without] == [
        "run_sql",
        "submit_answer",
        "submit_report",
    ]


# --- the FILTER trap -------------------------------------------------------------

TRAP_SQL = "SELECT SUM(a) + SUM(b) FILTER (WHERE d >= DATE '2026-08-01') AS n FROM t"


def test_the_filter_trap_on_run_sql_returns_the_error_and_runs_nothing() -> None:
    result, events, client, pool = _sync(
        [
            _response("", _sql("q1", TRAP_SQL)),
            _response("", ToolCall("s", "submit_answer", {"markdown": "Ok."})),
        ],
    )

    error = _tool_result_json(client.calls[1])["error"]
    assert error == FILTER_SUM_ERROR.format(expr=error.split("`")[1])
    assert "FILTER applies only to the aggregate right before it" in error
    assert "sum(a) + sum(b) FILTER" in error
    assert pool.calls == []
    assert result.sql_runs[0]["error_code"] == "FilterSumError"
    assert SSEEvent.QUERY_FAILED in [e.event for e in events]


def test_the_filter_trap_covers_submit_answer_and_report_views() -> None:
    """The check is in `_run_sql`, so every path that runs SQL has it."""
    editor = _Editor()
    slot_trap = (
        "SELECT SUM(a) + SUM(b) FILTER (WHERE d >= {{period_start}}) AS n FROM t"
    )
    _result, _events, client, pool = _sync(
        [
            _response(
                "",
                _edit(
                    changes=[
                        {
                            "action": "add",
                            "title": "Trap",
                            "sql": slot_trap,
                            "reading": "R",
                        }
                    ]
                ),
            ),
            _response("", _edit("e2", period=JULY)),
        ],
        editor=editor,
    )

    error = _tool_result_json(client.calls[1])["error"]
    assert 'Change 1 of 1 (add "Trap")' in error
    assert "FILTER applies only" in error
    assert "{{" not in error.split("`")[1]
    assert pool.calls == []

    _result, _events, client, pool = _sync(
        [
            _response(
                "",
                ToolCall(
                    "s1",
                    "submit_answer",
                    {
                        "markdown": "x\n\n[[visual:answer]]",
                        "visuals": [{"id": "answer", "sql": TRAP_SQL}],
                    },
                ),
            ),
            _response("", ToolCall("s2", "submit_answer", {"markdown": "Ok."})),
        ],
    )
    assert "FILTER applies only" in _tool_result_json(client.calls[1])["error"]
    assert pool.calls == []


BREAKDOWN_SQL = (
    "SELECT {{breakdown}}, SUM(revenue) FILTER (WHERE d >= {{period_start}} AND "
    "d < {{period_end}}) AS cur FROM t GROUP BY {{breakdown}}"
)
BREAKDOWN: dict[str, object] = {
    "options": [{"column": "region", "label": "Region"}, {"column": "operator"}],
    "default": "region",
}


def test_an_update_that_gives_a_breakdown_runs_each_option_and_carries_it() -> None:
    editor = _Editor(
        views={
            "id-s": EditableView(
                "id-s", "Revenue by group", BREAKDOWN_SQL, "Reading s."
            ),
        }
    )
    result, _events, _client, pool = _sync(
        [
            _response(
                "",
                _edit(
                    changes=[
                        {"action": "update", "view_id": "id-s", "breakdown": BREAKDOWN}
                    ]
                ),
            ),
        ],
        Pool(REGION_ROWS, [{"operator": "A", "cur": 1}]),
        editor=editor,
    )

    assert result.terminal_reason == "edit_report"
    assert 'GROUP BY "region"' in pool.calls[0][0]
    assert 'GROUP BY "operator"' in pool.calls[1][0]
    (edit,) = editor.applied
    (change,) = edit.changes
    assert change.breakdown == {
        "options": [{"column": "region", "label": "Region"}, {"column": "operator"}],
        "default": "region",
    }
    assert change.rows == REGION_ROWS


def test_an_update_with_new_sql_without_the_slot_runs_without_the_old_breakdown() -> (
    None
):
    editor = _Editor(
        views={
            "id-s": EditableView(
                "id-s", "Revenue by group", BREAKDOWN_SQL, "Reading s.", None, BREAKDOWN
            ),
        }
    )
    result, _events, client, pool = _sync(
        [
            _response("", _sql("q1", SQL_A)),
            _response(
                "",
                _edit(
                    changes=[
                        {
                            "action": "update",
                            "view_id": "id-s",
                            "sql": SQL_A,
                            "reading": "Now a single total.",
                        }
                    ]
                ),
            ),
        ],
        Pool([{"a": 1}]),
        editor=editor,
    )

    assert result.terminal_reason == "edit_report"
    # The old declaration is dropped with the slot: no option is run for it.
    assert not any("operator" in sql for sql, _purpose in pool.calls)
    (change,) = editor.applied[0].changes
    assert change.breakdown is None


def test_a_breakdown_option_that_fails_is_a_problem_for_its_change() -> None:
    bad = {"options": [{"column": "region"}, {"column": "nope"}], "default": "region"}
    editor = _Editor()
    _result, _events, client, _pool = _sync(
        [
            _response(
                "",
                _edit(
                    changes=[
                        {
                            "action": "add",
                            "title": "Revenue by group",
                            "sql": BREAKDOWN_SQL,
                            "reading": "R",
                            "breakdown": bad,
                        }
                    ]
                ),
            ),
            _response("Stopped."),
        ],
        Pool(REGION_ROWS, CustomerDBQueryError("boom")),
        editor=editor,
    )

    error = _tool_result_json(client.calls[1])["error"]
    assert 'Change 1 of 1 (add "Revenue by group")' in error
    assert "grouped by `nope`" in error
    assert editor.applied == []
