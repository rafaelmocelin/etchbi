"""The chat answer loop: explore with run_sql, finish with submit_answer."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Callable
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, cast

import pytest

from backend.agents.answer_loop import (
    EDIT_REPORT_TOOL,
    FAILED_TURN_MESSAGE,
    MAX_QUERIES,
    MODEL_REJECTED_TURN_MESSAGE,
    MODEL_UNAVAILABLE_TURN_MESSAGE,
    QUERY_BUDGET_ERROR,
    RUN_SQL_TOOL,
    SLOTS_IN_RUN_SQL_ERROR,
    SUBMIT_REMINDER,
    SUBMIT_REPORT_TOOL,
    TOOL_ERROR_INPUT_CUT,
    TOOL_ERROR_INPUT_LIMIT,
    TYPED_VALUES_ERROR,
    AnswerLoop,
    AnswerTurnResult,
    PublishedReport,
)
from backend.agents.model_client import CanvasToolOutcome, ToolCall, TurnResponse
from backend.context.manifest import ContextManifest, section_for_content
from backend.context.prompt import CompiledContext
from backend.query.display_values import FORMATS
from backend.query.period_slots import FixedPeriod, PeriodWindow, PresetPeriod
from backend.query.pool import QueryResult
from backend.reports.view_run import ViewToPublish
from backend.shared.errors import (
    ContextLengthExceeded,
    CustomerDBQueryError,
    ModelRateLimitError,
    ModelRequestRejected,
    ModelTransientError,
    ReportBuildRefused,
)
from backend.shared.sse_events import SSEEvent, TypedSSEEvent

REVENUE_SQL = "SELECT region, SUM(revenue) AS revenue FROM t GROUP BY region"
REGION_ROWS: list[dict[str, object]] = [
    {"region": "Europe", "revenue": Decimal("120")},
    {"region": "Asia", "revenue": Decimal("80")},
]


class ScriptedClient:
    """A model client replaying a script of responses (or exceptions to raise)."""

    def __init__(self, script: list[object]) -> None:
        self._script = list(script)
        self.calls: list[list[dict[str, Any]]] = []
        self.tool_config: dict[str, Any] | None = None
        self.manifests: list[dict[str, object]] = []

    def set_tool_config(self, tool_config: dict[str, Any]) -> None:
        self.tool_config = tool_config

    def set_context_manifest(
        self, manifest: dict[str, object], policy_version: str
    ) -> None:
        del policy_version
        self.manifests.append(manifest)

    async def invoke_turn(
        self,
        *,
        system: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        purpose: str,
        conversation_id: str | None = None,
        on_text_delta: Any = None,
    ) -> TurnResponse:
        del system, purpose, conversation_id, on_text_delta
        self.calls.append([dict(message) for message in messages])
        index = min(len(self.calls) - 1, len(self._script) - 1)
        item = self._script[index]
        if isinstance(item, Exception):
            raise item
        assert isinstance(item, TurnResponse)
        return item


class Pool:
    """Customer pool returning queued outcomes per call; the last one repeats."""

    def __init__(self, *outcomes: object) -> None:
        self._outcomes = list(outcomes) or [REGION_ROWS]
        self.calls: list[tuple[str, str]] = []

    async def execute(
        self,
        workspace_id: uuid.UUID,
        connection_id: uuid.UUID,
        sql: str,
        *,
        purpose: str,
        dataset_id: uuid.UUID | None = None,
        conversation_id: uuid.UUID | None = None,
    ) -> QueryResult:
        del workspace_id, connection_id, dataset_id, conversation_id
        self.calls.append((sql, purpose))
        outcome = self._outcomes[min(len(self.calls) - 1, len(self._outcomes) - 1)]
        if isinstance(outcome, Exception):
            raise outcome
        return QueryResult(rows=outcome)  # type: ignore[arg-type]


def _context() -> CompiledContext:
    return CompiledContext(
        system=[{"text": "answer instructions"}],
        messages=[{"role": "user", "content": [{"text": "What was revenue?"}]}],
        manifest=ContextManifest(
            policy_version="answer-v1",
            role="answer",
            workspace_id="ws",
            sections=[
                section_for_content(
                    name="tool_loop",
                    content="",
                    source_type="runtime",
                    status="omitted",
                )
            ],
        ),
    )


def _sql(call_id: str, sql: str = REVENUE_SQL, purpose: str = "explore") -> ToolCall:
    return ToolCall(call_id, "run_sql", {"sql": sql, "purpose": purpose})


def _submit(call_id: str = "submit", **fields: Any) -> ToolCall:
    """A `submit_answer` call. `sql` (with optional `chart` and `title`) is the
    answer visual, placed after the text; pass `visuals=` for the full contract."""
    fields.setdefault("markdown", "Europe led.")
    sql = fields.pop("sql", None)
    if sql is not None:
        visual: dict[str, Any] = {"id": "answer", "sql": sql}
        for key in ("chart", "title"):
            if key in fields:
                visual[key] = fields.pop(key)
        fields["visuals"] = [visual]
        fields["markdown"] += "\n\n[[visual:answer]]"
    return ToolCall(call_id, "submit_answer", fields)


def _response(text: str = "", *calls: ToolCall) -> TurnResponse:
    return TurnResponse(
        text=text,
        tool_calls=list(calls),
        stop_reason="tool_use" if calls else "end_turn",
    )


async def _run(
    script: list[object],
    pool: Pool | None = None,
    *,
    canvas_specs: list[dict[str, Any]] | None = None,
    canvas_handler: Callable[..., Any] | None = None,
    max_model_calls: int = 24,
    relation: tuple[str | None, str] | None = None,
    report_publisher: Any = None,
    period_anchor: date | None = None,
    **loop_kwargs: Any,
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
        canvas_tool_specs=canvas_specs or [],
        canvas_tool_handler=canvas_handler,
        max_model_calls=max_model_calls,
        relation=relation,
        report_publisher=report_publisher,
        period_anchor=period_anchor,
        model_retry_base_delay_seconds=0,
        **loop_kwargs,
    )
    result = await loop.run("What was revenue?")
    return result, events, client, the_pool


def _sync(*args: Any, **kwargs: Any) -> Any:
    return asyncio.run(_run(*args, **kwargs))


def _kinds(events: list[TypedSSEEvent]) -> list[SSEEvent]:
    return [event.event for event in events]


def _tool_result_json(messages: list[dict[str, Any]], index: int = -1) -> Any:
    blocks = messages[-1]["content"]
    return blocks[index]["toolResult"]["content"][0]["json"]


# --- the happy path ---------------------------------------------------------


def test_explore_then_submit_gives_prose_widget_and_a_designated_run() -> None:
    result, events, client, pool = _sync(
        [
            _response("Checking revenue by region.", _sql("q1")),
            _response(
                "",
                _submit(
                    sql=REVENUE_SQL,
                    title="Revenue by region",
                    chart={"type": "bar", "x": "region", "y": ["revenue"]},
                    follow_ups=["Which region grew most?"],
                ),
            ),
        ]
    )

    assert result.state == "complete"
    assert result.content == "Europe led.\n\n[[visual:answer]]"
    assert result.widget_spec is not None
    assert result.widget_spec["widget"] == "ranked_breakdown"
    assert result.widget_spec["title"] == "Revenue by region"
    assert [run["designated"] for run in result.sql_runs if "designated" in run] == [
        True
    ]
    assert pool.calls == [(REVENUE_SQL, "explore")]
    assert result.follow_ups == [
        {"label": "Which region grew most?", "prefill": "Which region grew most?"}
    ]
    # Prose, then the widget, then follow-ups, once each; the route emits `done`.
    tail = [
        kind
        for kind in _kinds(events)
        if kind in {SSEEvent.PROSE_CHUNK, SSEEvent.WIDGET, SSEEvent.FOLLOW_UPS}
    ]
    assert tail == [SSEEvent.PROSE_CHUNK, SSEEvent.WIDGET, SSEEvent.FOLLOW_UPS]
    assert SSEEvent.DONE not in _kinds(events)
    assert len(client.calls) == 2


def test_the_model_reads_rows_the_way_the_control_arm_does_plus_group_totals() -> None:
    result, _events, client, _pool = _sync(
        [
            _response("", _sql("q1")),
            _response("", _submit(sql=REVENUE_SQL)),
        ]
    )

    payload = _tool_result_json(client.calls[1])
    assert payload == {
        "row_count": 2,
        "truncated": False,
        "rows": [
            {
                "region": "Europe",
                "revenue": 120,
                "revenue (share of total)": "60.0%",
            },
            {
                "region": "Asia",
                "revenue": 80,
                "revenue (share of total)": "40.0%",
            },
        ],
        # A grouped result also carries the totals of its columns that add up.
        "totals_of_all_rows": {"revenue": 200},
    }
    assert result.state == "complete"


def test_the_model_sees_at_most_200_rows_but_the_chart_uses_all() -> None:
    many: list[dict[str, object]] = [
        {"n": index, "total": index} for index in range(300)
    ]

    result, _events, client, _pool = _sync(
        [
            _response("", _sql("q1")),
            _response("", _submit(sql=REVENUE_SQL, chart={"type": "table"})),
        ],
        Pool(many),
    )

    payload = _tool_result_json(client.calls[1])
    assert payload["row_count"] == 300
    assert payload["truncated"] is True
    assert len(payload["rows"]) == 200
    assert result.widget_spec is not None
    assert len(result.widget_spec["rows"]) == 300  # type: ignore[arg-type]


def test_totals_of_all_rows_cover_every_row_not_only_the_ones_shown() -> None:
    sql = "SELECT n, SUM(total) AS total, AVG(total) AS mean FROM t GROUP BY n"
    many: list[dict[str, object]] = [
        {"n": index, "total": Decimal("1.5"), "mean": Decimal("1.5")}
        for index in range(300)
    ]

    result, _events, client, _pool = _sync(
        [_response("", _sql("q1", sql)), _response("", _submit(sql=sql))],
        Pool(many),
    )

    payload = _tool_result_json(client.calls[1])
    assert len(payload["rows"]) == 200
    # 300 x 1.5, exact; the average is not additive, so it has no total.
    assert payload["totals_of_all_rows"] == {"total": 450}
    # Stored on the run so a later turn's history reads the same totals.
    assert result.sql_runs[0]["column_totals"] == {"total": 450}


def test_the_journey_query_total_is_exact_where_adding_rows_drops_a_carry() -> None:
    sql = (
        "SELECT date_trunc('week', date)::date AS week_start, "
        "SUM(cpa) + SUM(rs) + SUM(sls) + SUM(adj) AS total_revenue "
        'FROM "gold"."daily_kpis" GROUP BY 1 ORDER BY 1'
    )
    weeks = [
        "1234567.89",
        "800000.00",
        "700000.10",
        "650000.20",
        "600000.30",
        "796036.97",
    ]
    rows: list[dict[str, object]] = [
        {
            "week_start": date(2026, 7, 27) + timedelta(weeks=index),
            "total_revenue": Decimal(value),
        }
        for index, value in enumerate(weeks)
    ]

    _result, _events, client, _pool = _sync(
        [_response("", _sql("q1", sql)), _response("", _submit(sql=sql))], Pool(rows)
    )

    payload = _tool_result_json(client.calls[1])
    assert payload["totals_of_all_rows"] == {"total_revenue": 4780605.46}


def test_totals_of_a_limited_query_are_named_as_the_returned_rows_only() -> None:
    # A top-5 sum read as "totals of all rows" became "all August FTDs".
    sql = "SELECT operator, SUM(ftd) AS ftds FROM t GROUP BY 1 ORDER BY 2 DESC LIMIT 2"
    rows: list[dict[str, object]] = [
        {"operator": "Goldline", "ftds": 1343},
        {"operator": "Apex Play", "ftds": 1319},
    ]

    _result, _events, client, _pool = _sync(
        [_response("", _sql("q1", sql)), _response("", _submit(sql=sql))], Pool(rows)
    )

    payload = _tool_result_json(client.calls[1])
    assert "totals_of_all_rows" not in payload
    assert payload["totals_of_returned_rows_only"] == {"ftds": 2662}


def test_a_top_n_share_column_carries_the_returned_rows_combined_share() -> None:
    sql = (
        "SELECT site, SUM(rev) AS rev, SUM(rev) / SUM(SUM(rev)) OVER () AS share "
        "FROM t GROUP BY 1 ORDER BY 2 DESC LIMIT 2"
    )
    rows: list[dict[str, object]] = [
        {"site": "emberwheel.com", "rev": 647710.61, "share": Decimal("0.13549")},
        {"site": "orchidplay.net", "rev": 557029.38, "share": Decimal("0.11652")},
    ]
    call = ToolCall(
        "q1",
        "run_sql",
        {"sql": sql, "purpose": "explore", "formats": {"share": "percent"}},
    )

    _result, _events, client, _pool = _sync(
        [_response("", call), _response("", _submit(sql=sql))], Pool(rows)
    )

    totals = _tool_result_json(client.calls[1])["totals_of_returned_rows_only"]
    assert totals["share"] == 0.25201
    assert totals["share (display)"] == "25.2%"


def test_money_reaches_the_model_as_one_short_display_and_an_exact_amount() -> None:
    sql = "SELECT site, SUM(rev) AS rev FROM t GROUP BY 1 ORDER BY 2 DESC"
    rows: list[dict[str, object]] = [
        {"site": "emberwheel.com", "rev": Decimal("4780605.46")},
        {"site": "orchidplay.net", "rev": Decimal("534.29")},
    ]
    call = ToolCall(
        "q1",
        "run_sql",
        {"sql": sql, "purpose": "explore", "formats": {"rev": "currency"}},
    )

    _result, _events, client, _pool = _sync(
        [_response("", call), _response("", _submit(sql=sql))], Pool(rows)
    )

    payload = _tool_result_json(client.calls[1])
    first, second = payload["rows"]
    assert list(first) == [
        "site",
        "rev",
        "rev (display)",
        "rev (exact)",
        "rev (share of total)",
    ]
    assert first["rev (display)"] == "$4.78M"
    assert first["rev (exact)"] == "$4,780,605.46"
    assert second["rev (display)"] == "$534.29"
    assert "rev (exact)" not in second
    totals = payload["totals_of_all_rows"]
    assert totals["rev (display)"] == "$4.78M"
    assert totals["rev (exact)"] == "$4,781,139.75"


def test_there_are_no_totals_for_one_row_or_for_ratio_only_results() -> None:
    ratio_sql = "SELECT region, SUM(a) / SUM(b) AS rate FROM t GROUP BY region"
    rate_rows: list[dict[str, object]] = [
        {"region": "Europe", "rate": Decimal("0.5")},
        {"region": "Asia", "rate": Decimal("0.25")},
    ]
    _result, _events, client, _pool = _sync(
        [_response("", _sql("q1", ratio_sql)), _response("", _submit(sql=ratio_sql))],
        Pool(rate_rows),
    )
    assert "totals_of_all_rows" not in _tool_result_json(client.calls[1])

    result, _events, client, _pool = _sync(
        [_response("", _sql("q1")), _response("", _submit(sql=REVENUE_SQL))],
        Pool(REGION_ROWS[:1]),
    )
    assert "totals_of_all_rows" not in _tool_result_json(client.calls[1])
    assert "column_totals" not in result.sql_runs[0]


RATE_SQL = "SELECT squad, SUM(a) / SUM(b) AS s2d, SUM(b) AS n FROM t GROUP BY squad"
RATE_ROWS: list[dict[str, object]] = [
    {"squad": "Core", "s2d": Decimal("0.6597"), "n": Decimal("1200.5")},
    {"squad": "North", "s2d": Decimal("0.66650"), "n": Decimal("800")},
]


def _formatted_sql(call_id: str, formats: object, sql: str = RATE_SQL) -> ToolCall:
    return ToolCall(
        call_id,
        "run_sql",
        {"sql": sql, "purpose": "explore", "formats": formats},
    )


def test_declared_formats_add_display_strings_beside_each_value() -> None:
    result, _events, client, _pool = _sync(
        [
            _response("", _formatted_sql("q1", {"s2d": "percent", "n": "count"})),
            _response("", _submit(sql=RATE_SQL)),
        ],
        Pool(RATE_ROWS),
    )

    payload = _tool_result_json(client.calls[1])
    first = payload["rows"][0]
    assert list(first) == [
        "squad",
        "s2d",
        "s2d (display)",
        "n",
        "n (display)",
        "n (share of total)",
    ]
    # The share follows the display string, and is 1,200.5 of 2,000.5.
    assert first["n (share of total)"] == "60.0%"
    assert first["s2d"] == 0.6597
    assert first["s2d (display)"] == "66.0%"
    assert first["n (display)"] == "1,201"
    assert payload["rows"][1]["s2d (display)"] == "66.7%"
    # The totals of the additive columns carry the same siblings.
    assert payload["totals_of_all_rows"] == {
        "n": 2000.5,
        "n (display)": "2,001",
    }
    # The run keeps what the model declared, for the history of later turns.
    assert result.sql_runs[0]["formats"] == {"s2d": "percent", "n": "count"}


def test_without_formats_the_payload_is_exactly_what_it_was() -> None:
    _result, _events, client, _pool = _sync(
        [_response("", _sql("q1", RATE_SQL)), _response("", _submit(sql=RATE_SQL))],
        Pool(RATE_ROWS),
    )

    payload = _tool_result_json(client.calls[1])
    assert payload == {
        "row_count": 2,
        "truncated": False,
        "rows": [
            {
                "squad": "Core",
                "s2d": 0.6597,
                "n": 1200.5,
                "n (share of total)": "60.0%",
            },
            {
                "squad": "North",
                "s2d": 0.6665,
                "n": 800,
                "n (share of total)": "40.0%",
            },
        ],
        "totals_of_all_rows": {"n": 2000.5},
    }
    empty = _sync(
        [_response("", _formatted_sql("q1", {}, RATE_SQL)), _response("", _submit())],
        Pool(RATE_ROWS),
    )
    assert _tool_result_json(empty[2].calls[1]) == payload
    assert "formats" not in empty[0].sql_runs[0]


def test_an_unknown_format_is_a_tool_error_and_the_query_is_not_run() -> None:
    result, _events, client, pool = _sync(
        [
            _response("", _formatted_sql("q1", {"s2d": "percentage"})),
            _response("", _formatted_sql("q2", {"s2d": "percent"})),
            _response("", _submit(sql=RATE_SQL)),
        ],
        Pool(RATE_ROWS),
    )

    error = _tool_result_json(client.calls[1])["error"]
    assert error.startswith("`formats.s2d` must be one of: percent, change, points")
    # Only the corrected call ran, and the failed one cost no query.
    assert len(pool.calls) == 1
    assert [run["formats"] for run in result.sql_runs] == [{"s2d": "percent"}]
    assert _tool_result_json(client.calls[2])["rows"][0]["s2d (display)"] == "66.0%"


def test_a_format_for_a_column_the_result_lacks_is_ignored() -> None:
    _result, _events, client, _pool = _sync(
        [
            _response("", _formatted_sql("q1", {"s2d": "percent", "nope": "count"})),
            _response("", _submit(sql=RATE_SQL)),
        ],
        Pool(RATE_ROWS),
    )

    first = _tool_result_json(client.calls[1])["rows"][0]
    assert list(first) == ["squad", "s2d", "s2d (display)", "n", "n (share of total)"]


def test_display_strings_cover_only_the_rows_the_model_sees_but_totals_cover_all() -> (
    None
):
    sql = "SELECT n, SUM(total) AS total FROM t GROUP BY n"
    many: list[dict[str, object]] = [
        {"n": index, "total": Decimal("1.5")} for index in range(300)
    ]

    _result, _events, client, _pool = _sync(
        [
            _response("", _formatted_sql("q1", {"total": "number"}, sql)),
            _response("", _submit(sql=sql)),
        ],
        Pool(many),
    )

    payload = _tool_result_json(client.calls[1])
    assert len(payload["rows"]) == 200
    assert payload["rows"][199]["total (display)"] == "1.50"
    assert payload["totals_of_all_rows"]["total (display)"] == "450.00"


SHARE_SQL = "SELECT squad, SUM(n) AS signups, AVG(n) AS mean FROM t GROUP BY squad"
SHARE_ROWS: list[dict[str, object]] = [
    {"squad": "New Markets", "signups": Decimal("2217"), "mean": Decimal("5.5")},
    {"squad": "North Hub", "signups": Decimal("10935"), "mean": Decimal("6.1")},
]


def _share_payload(sql: str, rows: list[dict[str, object]]) -> dict[str, Any]:
    _result, _events, client, _pool = _sync(
        [_response("", _sql("q1", sql)), _response("", _submit(sql=sql))], Pool(rows)
    )
    return _tool_result_json(client.calls[1])


def test_a_full_grouped_result_carries_each_groups_share_of_its_additive_columns() -> (
    None
):
    result, _events, client, _pool = _sync(
        [
            _response("", _formatted_sql("q1", {"signups": "count"}, SHARE_SQL)),
            _response("", _submit(sql=SHARE_SQL)),
        ],
        Pool(SHARE_ROWS),
    )

    rows = _tool_result_json(client.calls[1])["rows"]
    # 2,217 of 13,152 is 16.857%: one decimal, half up. The share follows the
    # display string, and the average (not additive) has none.
    assert list(rows[0]) == [
        "squad",
        "signups",
        "signups (display)",
        "signups (share of total)",
        "mean",
    ]
    assert rows[0]["signups (share of total)"] == "16.9%"
    assert rows[1]["signups (share of total)"] == "83.1%"
    # Kept on the run so the history prints the same strings.
    assert result.sql_runs[0]["share_columns"] == ["signups"]


def test_a_result_that_may_leave_groups_out_has_no_shares() -> None:
    for sql in (
        SHARE_SQL + " ORDER BY 2 DESC LIMIT 1",
        SHARE_SQL + " HAVING SUM(n) > 100",
        SHARE_SQL + " OFFSET 1",
    ):
        payload = _share_payload(sql, SHARE_ROWS)
        assert all("(share of total)" not in key for key in payload["rows"][0])
        # The totals stay, named as the returned rows' only.
        assert "totals_of_all_rows" not in payload
        assert "totals_of_returned_rows_only" in payload


def test_a_single_row_a_negative_value_or_a_zero_total_has_no_shares() -> None:
    one = _share_payload(SHARE_SQL, SHARE_ROWS[:1])
    assert "(share of total)" not in str(one)

    mixed = _share_payload(
        SHARE_SQL,
        [
            {"squad": "A", "signups": Decimal("30"), "mean": Decimal("1")},
            {"squad": "B", "signups": Decimal("-10"), "mean": Decimal("1")},
        ],
    )
    assert "(share of total)" not in str(mixed)

    zero = _share_payload(
        SHARE_SQL,
        [
            {"squad": "A", "signups": Decimal("0"), "mean": Decimal("1")},
            {"squad": "B", "signups": Decimal("0"), "mean": Decimal("1")},
        ],
    )
    assert "(share of total)" not in str(zero)


def test_a_null_value_has_no_share_and_ungrouped_results_are_untouched() -> None:
    nulls = _share_payload(
        SHARE_SQL,
        [
            {"squad": "A", "signups": Decimal("30"), "mean": Decimal("1")},
            {"squad": "B", "signups": None, "mean": Decimal("1")},
            {"squad": "C", "signups": Decimal("10"), "mean": Decimal("1")},
        ],
    )
    assert [row.get("signups (share of total)") for row in nulls["rows"]] == [
        "75.0%",
        None,
        "25.0%",
    ]

    plain_sql = "SELECT squad, n FROM t"
    plain = _share_payload(plain_sql, [{"squad": "A", "n": 1}, {"squad": "B", "n": 3}])
    assert plain == {
        "row_count": 2,
        "truncated": False,
        "rows": [{"squad": "A", "n": 1}, {"squad": "B", "n": 3}],
    }


def test_a_report_turns_run_sql_carries_display_strings_too() -> None:
    result, _events, client, _pool = _sync(
        [
            _response("", _formatted_sql("q1", {"s2d": "percent"})),
            _response("", _report_call("r1", views=[_view("Signups")])),
        ],
        Pool(RATE_ROWS),
        report_publisher=_Publisher(),
    )

    payload = _tool_result_json(client.calls[1], index=0)
    assert payload["rows"][0]["s2d (display)"] == "66.0%"
    assert result.sql_runs[0]["formats"] == {"s2d": "percent"}


def test_the_run_sql_tool_describes_formats_and_lists_every_format_name() -> None:
    spec = RUN_SQL_TOOL["toolSpec"]
    properties = spec["inputSchema"]["json"]["properties"]
    assert properties["formats"]["additionalProperties"]["enum"] == list(FORMATS)
    assert "`(display)`" in spec["description"]
    # One form per figure: the old "exactly as given" instruction is gone.
    assert "exactly as given" not in spec["description"]
    assert "`(exact)`" in spec["description"]
    assert "leading + or -" in spec["description"]
    assert "(exact)" in properties["formats"]["description"]
    # Shares and differences come from EtchBI or SQL, never from the model's head.
    assert "`<column> (share of total)`" in spec["description"]
    # Cast, so an integer column is not divided down to 0.
    assert "x::numeric / SUM(x) OVER ()" in spec["description"]
    assert spec["inputSchema"]["json"]["required"] == ["sql", "purpose"]


def test_dates_reach_the_model_as_iso_strings() -> None:
    rows: list[dict[str, object]] = [{"day": date(2026, 3, 1), "orders": 5}]

    _result, _events, client, _pool = _sync(
        [_response("", _sql("q1")), _response("", _submit())], Pool(rows)
    )

    assert _tool_result_json(client.calls[1])["rows"] == [
        {"day": "2026-03-01", "orders": 5}
    ]


def test_run_sql_emits_the_query_events_and_records_the_run() -> None:
    result, events, _client, _pool = _sync(
        [_response("", _sql("q1")), _response("", _submit(sql=REVENUE_SQL))]
    )

    assert _kinds(events)[:2] == [SSEEvent.QUERY_STARTED, SSEEvent.QUERY_COMPLETED]
    run = result.sql_runs[0]
    assert run["row_count"] == 2
    assert run["purpose"] == "explore"
    assert len(run["result_rows"]) == 2  # type: ignore[arg-type]
    assert {"query_id", "timeline_seq", "duration_ms", "result_sample"} <= set(run)
    assert "evidence_envelope" not in run
    assert "analysis_contract_id" not in run


def test_only_the_answer_tools_are_offered() -> None:
    _result, _events, client, _pool = _sync([_response("", _submit())])

    names = [tool["toolSpec"]["name"] for tool in client.tool_config["tools"]]  # type: ignore[index]
    assert names == ["run_sql", "submit_answer", "submit_report"]


def test_the_report_tools_leave_the_comparison_to_the_model() -> None:
    submit = SUBMIT_REPORT_TOOL["toolSpec"]["description"]
    edit = EDIT_REPORT_TOOL["toolSpec"]["description"]

    assert "Every view should compare" not in submit
    assert "no comparison" in submit
    assert "Nothing in the report requires a comparison" in submit
    assert "compares with the previous period" not in edit
    assert "unless the user asked for no comparison" in edit


def test_the_manifest_records_the_tool_loop_after_a_query() -> None:
    _result, _events, client, _pool = _sync(
        [_response("", _sql("q1")), _response("", _submit())]
    )

    loop_sizes = [
        next(s for s in m["sections"] if s["name"] == "tool_loop")["estimated_chars"]  # type: ignore[index, union-attr]
        for m in client.manifests
    ]
    assert loop_sizes[0] == 0
    assert loop_sizes[-1] > 0


# --- submit_answer ----------------------------------------------------------


def test_a_submitted_query_equal_to_an_earlier_run_is_reused_not_rerun() -> None:
    result, _events, _client, pool = _sync(
        [
            _response("", _sql("q1")),
            _response(
                "",
                _submit(
                    sql=(
                        "SELECT region,\n  SUM(revenue) AS revenue"
                        "   FROM t GROUP BY region"
                    )
                ),
            ),
        ]
    )

    assert len(pool.calls) == 1
    assert len(result.sql_runs) == 1
    assert result.sql_runs[0]["designated"] is True
    assert result.widget_spec is not None


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("'São   Paulo'", "'São Paulo'"),
        ('"Q  1"', '"Q 1"'),
        ("$$North  West$$", "$$North West$$"),
        ("1 -- note\n + 2", "1 -- note + 2"),
    ],
)
def test_result_reuse_preserves_sql_token_contents(first: str, second: str) -> None:
    explored, submitted = f"SELECT {first}", f"SELECT {second}"
    result, _, _, pool = _sync(
        [
            _response("", _sql("query", explored)),
            _response("", _submit(sql=submitted)),
        ]
    )

    assert pool.calls == [(explored, "explore"), (submitted, "visual: answer")]
    assert [run["sql"] for run in result.sql_runs if run.get("designated")] == [
        submitted
    ]


def test_a_submitted_visual_not_yet_run_is_run_and_the_answer_one_designated() -> None:
    result, events, _client, pool = _sync([_response("", _submit(sql=REVENUE_SQL))])

    assert pool.calls == [(REVENUE_SQL, "visual: answer")]
    assert result.sql_runs[0]["purpose"] == "visual: answer"
    assert result.sql_runs[0]["designated"] is True
    assert SSEEvent.QUERY_STARTED in _kinds(events)


def test_a_failing_submitted_query_goes_back_to_the_model_which_resubmits() -> None:
    result, _events, client, pool = _sync(
        [
            _response("", _submit(sql="SELECT broken")),
            _response("", _submit(sql=REVENUE_SQL, markdown="Fixed answer.")),
        ],
        Pool(CustomerDBQueryError("boom"), REGION_ROWS),
    )

    error = _tool_result_json(client.calls[1])
    assert "RUN_SQL_ERROR" in error["error"]
    assert result.content.startswith("Fixed answer.")
    assert result.state == "complete"
    designated = [run for run in result.sql_runs if run.get("designated")]
    assert [run["sql"] for run in designated] == [REVENUE_SQL]
    assert len(pool.calls) == 2


TYPED_VALUES_SQL = (
    "SELECT 'Europe' AS region, 120 AS revenue UNION ALL SELECT 'Asia', 80"
)


def test_a_submitted_query_that_types_in_its_values_goes_back_to_the_model() -> None:
    # Values typed into SQL would chart correctly today and never refresh.
    result, _events, client, pool = _sync(
        [
            _response("", _submit(sql=TYPED_VALUES_SQL)),
            _response("", _submit(sql=REVENUE_SQL, markdown="From the table.")),
        ],
        Pool(REGION_ROWS),
        relation=(None, "t"),
    )

    error = _tool_result_json(client.calls[1])
    assert "does not read the dataset table" in error["error"]
    assert result.content.startswith("From the table.")
    designated = [run for run in result.sql_runs if run.get("designated")]
    assert [run["sql"] for run in designated] == [REVENUE_SQL]
    assert len(pool.calls) == 1


def test_a_query_reading_the_table_in_a_cte_is_accepted() -> None:
    cte_sql = (
        "WITH r AS (SELECT region, SUM(revenue) AS revenue FROM t GROUP BY region) "
        "SELECT * FROM r"
    )
    result, _events, _client, _pool = _sync(
        [_response("", _submit(sql=cte_sql))],
        Pool(REGION_ROWS),
        relation=("public", "t"),
    )
    assert result.state == "complete"
    assert [run["sql"] for run in result.sql_runs if run.get("designated")] == [cte_sql]


def test_a_submit_without_markdown_goes_back_to_the_model() -> None:
    result, _events, client, _pool = _sync(
        [
            _response("", ToolCall("s1", "submit_answer", {"markdown": "  "})),
            _response("", _submit(markdown="Now with text.")),
        ]
    )

    assert "markdown" in _tool_result_json(client.calls[1])["error"]
    assert result.content == "Now with text."


def test_an_answer_with_no_sql_ships_without_a_widget_or_designated_run() -> None:
    result, events, _client, pool = _sync(
        [_response("", _submit(markdown="Which month do you mean?"))]
    )

    assert result.content == "Which month do you mean?"
    assert result.widget_spec is None
    assert result.sql_runs == []
    assert pool.calls == []
    assert SSEEvent.WIDGET not in _kinds(events)


def test_an_empty_search_ships_the_answer_with_no_visuals() -> None:
    result, events, _client, _pool = _sync(
        [
            _response("", _sql("q1")),
            _response("", _submit(markdown="Nothing matched.")),
        ],
        Pool([]),
        relation=("public", "t"),
    )

    assert result.content == "Nothing matched."
    assert result.widget_spec is None
    assert result.visuals == []
    assert not any(run.get("designated") for run in result.sql_runs)
    assert result.state == "complete"
    assert SSEEvent.WIDGET not in _kinds(events)


def test_a_chart_naming_missing_columns_goes_back_to_the_model() -> None:
    result, _events, client, _pool = _sync(
        [
            _response("", _sql("q1")),
            _response(
                "",
                _submit(
                    sql=REVENUE_SQL,
                    chart={"type": "line", "x": "nope", "y": ["also_nope"]},
                ),
            ),
            _response("", _submit(sql=REVENUE_SQL, chart={"type": "table"})),
        ]
    )

    error = _tool_result_json(client.calls[2])["error"]
    assert 'Visual "answer"' in error
    assert "`nope`, `also_nope`" in error
    assert "`region`, `revenue`" in error
    assert result.state == "complete"
    assert result.widget_spec is not None


def test_follow_ups_are_capped_at_three() -> None:
    result, _events, _client, _pool = _sync(
        [_response("", _submit(follow_ups=["a?", "b?", "c?", "d?"]))]
    )

    assert [item["label"] for item in result.follow_ups] == ["a?", "b?", "c?"]


# --- visuals: the narrative with visuals placed in it ----------------------

TREND_SQL = "SELECT day, SUM(revenue) AS revenue FROM t GROUP BY day"
TREND_ROWS: list[dict[str, object]] = [
    {"day": date(2026, 8, 1), "revenue": Decimal("90")},
    {"day": date(2026, 8, 2), "revenue": Decimal("110")},
]
NARRATIVE = (
    "Europe led revenue.\n\n[[visual:answer]]\n\n"
    "It grew through the month.\n\n[[visual:trend]]\n\nThat is the story."
)


def _visuals(*visuals: dict[str, Any]) -> dict[str, Any]:
    return {"markdown": NARRATIVE, "visuals": list(visuals)}


def _answer_visual(**fields: Any) -> dict[str, Any]:
    return {
        "id": "answer",
        "title": "Revenue by region",
        "sql": REVENUE_SQL,
        "chart": {"type": "bar", "x": "region", "y": ["revenue"]},
        **fields,
    }


def _trend_visual(**fields: Any) -> dict[str, Any]:
    return {
        "id": "trend",
        "title": "Revenue by day",
        "sql": TREND_SQL,
        "chart": {"type": "line", "x": "day", "y": ["revenue"]},
        **fields,
    }


def _explore_both() -> TurnResponse:
    return _response("", _sql("q1", REVENUE_SQL), _sql("q2", TREND_SQL))


def test_an_answer_with_a_supporting_visual_publishes_both_in_the_models_order() -> (
    None
):
    result, events, _client, pool = _sync(
        [
            _explore_both(),
            _response(
                "",
                ToolCall(
                    "s1",
                    "submit_answer",
                    _visuals(_answer_visual(), _trend_visual()),
                ),
            ),
        ],
        Pool(REGION_ROWS, TREND_ROWS),
        relation=("public", "t"),
    )

    assert result.state == "complete"
    assert result.content == NARRATIVE
    assert len(pool.calls) == 2  # both visuals reuse the explored runs
    assert [visual["id"] for visual in result.visuals] == ["answer", "trend"]
    answer, trend = result.visuals
    assert answer["widget_spec"] == result.widget_spec
    assert answer["widget_spec"]["widget"] == "ranked_breakdown"  # type: ignore[index]
    assert trend["widget_spec"]["widget"] == "time_trend"  # type: ignore[index]
    assert answer["title"] == "Revenue by region"
    assert answer["sql"] == REVENUE_SQL
    assert answer["chart"] == {"type": "bar", "x": "region", "y": ["revenue"]}
    by_sql = {run["sql"]: run for run in result.sql_runs}
    assert answer["query_id"] == by_sql[REVENUE_SQL]["query_id"]
    assert trend["query_id"] == by_sql[TREND_SQL]["query_id"]
    # Only the answer visual's run is the answer's query (what Keep reads).
    assert by_sql[REVENUE_SQL]["designated"] is True
    assert "designated" not in by_sql[TREND_SQL]
    widgets = [
        event.payload
        for event in events
        if event.event == SSEEvent.WIDGET  # type: ignore[union-attr]
    ]
    assert [widget.visual_id for widget in widgets] == ["answer", "trend"]  # type: ignore[attr-defined]
    tail = [
        kind
        for kind in _kinds(events)
        if kind in {SSEEvent.PROSE_CHUNK, SSEEvent.WIDGET, SSEEvent.FOLLOW_UPS}
    ]
    assert tail == [SSEEvent.PROSE_CHUNK, SSEEvent.WIDGET, SSEEvent.WIDGET]


def test_two_visuals_with_the_same_query_share_one_run_and_one_designation() -> None:
    result, _events, _client, pool = _sync(
        [
            _response("", _sql("q1", REVENUE_SQL)),
            _response(
                "",
                ToolCall(
                    "s1",
                    "submit_answer",
                    {
                        "markdown": (
                            "Europe led.\n\n[[visual:answer]]\n\n[[visual:rows]]"
                        ),
                        "visuals": [
                            _answer_visual(),
                            {
                                "id": "rows",
                                "sql": REVENUE_SQL,
                                "chart": {"type": "table"},
                            },
                        ],
                    },
                ),
            ),
        ],
        relation=("public", "t"),
    )

    assert len(pool.calls) == 1
    assert result.visuals[0]["query_id"] == result.visuals[1]["query_id"]
    assert result.visuals[1]["widget_spec"]["widget"] == "tabular"  # type: ignore[index]
    assert [run.get("designated") for run in result.sql_runs] == [True]


def test_a_visual_without_a_chart_gets_the_shape_pick_and_may_omit_its_title() -> None:
    result, _events, _client, _pool = _sync(
        [
            _response("", _sql("q1")),
            _response(
                "",
                ToolCall(
                    "s1",
                    "submit_answer",
                    {
                        "markdown": "Europe led.\n\n[[visual:answer]]",
                        "visuals": [{"id": "answer", "sql": REVENUE_SQL}],
                    },
                ),
            ),
        ],
        relation=("public", "t"),
    )

    assert result.visuals[0]["title"] is None
    assert result.visuals[0]["widget_spec"]["widget"] == "ranked_breakdown"  # type: ignore[index]


def test_a_table_chart_naming_stray_columns_is_accepted() -> None:
    result, _events, _client, _pool = _sync(
        [
            _response("", _sql("q1")),
            _response(
                "",
                _submit(
                    sql=REVENUE_SQL,
                    chart={"type": "table", "x": "nope", "y": ["also_nope"]},
                ),
            ),
        ],
    )

    assert result.state == "complete"
    assert result.visuals[0]["widget_spec"]["widget"] == "tabular"  # type: ignore[index]


def _mechanical_problem(
    first: dict[str, Any],
    expected: list[str],
    *,
    pool: Pool | None = None,
    relation: tuple[str | None, str] | None = None,
) -> tuple[AnswerTurnResult, str]:
    """Submit `first`, which must go back with `expected`; then the corrected one."""
    result, _events, client, _pool = _sync(
        [
            _explore_both(),
            _response("", ToolCall("s1", "submit_answer", first)),
            _response(
                "",
                ToolCall(
                    "s2",
                    "submit_answer",
                    _visuals(_answer_visual(), _trend_visual()),
                ),
            ),
        ],
        pool or Pool(REGION_ROWS, TREND_ROWS),
        relation=relation or ("public", "t"),
    )
    error = _tool_result_json(client.calls[2])["error"]
    assert error.startswith("The answer was not saved. Fix these")
    for text in expected:
        assert text in error
    assert result.state == "complete"
    assert [visual["id"] for visual in result.visuals] == ["answer", "trend"]
    return result, error


def test_a_visual_that_is_never_placed_goes_back_to_the_model() -> None:
    _mechanical_problem(
        {
            "markdown": "Europe led.\n\n[[visual:answer]]",
            "visuals": [_answer_visual(), _trend_visual()],
        },
        ['Visual "trend" ("Revenue by day")', "never placed"],
    )


def test_a_placement_without_a_visual_goes_back_to_the_model() -> None:
    _mechanical_problem(
        {
            "markdown": NARRATIVE + "\n\n[[visual:ghost]]",
            "visuals": [_answer_visual(), _trend_visual()],
        },
        ['Visual "ghost"', "no visual has that id"],
    )


def test_a_visual_placed_twice_goes_back_to_the_model() -> None:
    _mechanical_problem(
        {
            "markdown": NARRATIVE + "\n\n[[visual:trend]]",
            "visuals": [_answer_visual(), _trend_visual()],
        },
        ['Visual "trend" ("Revenue by day")', "placed more than once"],
    )


def test_a_duplicate_visual_id_goes_back_to_the_model() -> None:
    _mechanical_problem(
        _visuals(_answer_visual(), _trend_visual(), _trend_visual()),
        ['Visual "trend" ("Revenue by day")', "more than one visual"],
    )


def test_a_visual_whose_sql_fails_goes_back_to_the_model() -> None:
    _result, error = _mechanical_problem(
        _visuals(_answer_visual(), _trend_visual(sql="SELECT broken FROM t")),
        ['Visual "trend" ("Revenue by day")', "RUN_SQL_ERROR"],
        pool=Pool(REGION_ROWS, TREND_ROWS, CustomerDBQueryError("boom"), TREND_ROWS),
    )
    assert 'Visual "answer"' not in error


def test_a_visual_that_types_its_values_goes_back_to_the_model() -> None:
    _mechanical_problem(
        _visuals(_answer_visual(), _trend_visual(sql=TYPED_VALUES_SQL)),
        ['Visual "trend" ("Revenue by day")', "does not read the dataset table"],
    )


def test_a_visual_with_no_rows_goes_back_to_the_model() -> None:
    empty_sql = "SELECT day, SUM(revenue) AS revenue FROM t WHERE false GROUP BY day"
    _mechanical_problem(
        _visuals(_answer_visual(), _trend_visual(sql=empty_sql)),
        ['Visual "trend" ("Revenue by day")', "returned no rows"],
        pool=Pool(REGION_ROWS, TREND_ROWS, [], TREND_ROWS),
    )


def test_a_chart_naming_a_column_the_result_lacks_goes_back_with_the_columns() -> None:
    _mechanical_problem(
        _visuals(
            _answer_visual(),
            _trend_visual(chart={"type": "line", "x": "month", "y": ["revenue"]}),
        ),
        ['Visual "trend" ("Revenue by day")', "`month`", "`day`, `revenue`"],
    )


def test_every_problem_comes_back_in_one_error() -> None:
    _result, error = _mechanical_problem(
        {
            "markdown": "Europe led.\n\n[[visual:answer]]\n\n[[visual:ghost]]",
            "visuals": [
                _answer_visual(chart={"type": "bar", "x": "nope", "y": ["revenue"]}),
                _trend_visual(),
            ],
        },
        ['Visual "ghost"', 'Visual "trend"', 'Visual "answer"'],
    )
    assert error.count("\n- ") == 3


def test_an_answer_that_read_the_table_needs_its_answer_visual() -> None:
    result, _events, client, _pool = _sync(
        [
            _explore_both(),
            _response(
                "",
                ToolCall(
                    "s1",
                    "submit_answer",
                    {
                        "markdown": "Revenue grew.\n\n[[visual:trend]]",
                        "visuals": [_trend_visual()],
                    },
                ),
            ),
            _response(
                "",
                ToolCall(
                    "s2",
                    "submit_answer",
                    {
                        "markdown": "Revenue grew.\n\n[[visual:answer]]",
                        "visuals": [_trend_visual(id="answer")],
                    },
                ),
            ),
        ],
        Pool(REGION_ROWS, TREND_ROWS),
        relation=("public", "t"),
    )

    error = _tool_result_json(client.calls[2])["error"]
    assert 'Visual "answer"' in error and "answer visual" in error
    assert result.state == "complete"
    assert [visual["id"] for visual in result.visuals] == ["answer"]


def test_an_answer_visual_is_not_required_when_no_query_read_the_table() -> None:
    result, events, _client, _pool = _sync(
        [
            _response("", _sql("q1")),
            _response("", _submit(markdown="Which region do you mean?")),
        ],
        Pool([]),
        relation=("public", "t"),
    )

    assert result.state == "complete"
    assert result.visuals == []
    assert SSEEvent.WIDGET not in _kinds(events)


def test_a_placement_in_an_answer_with_no_visuals_goes_back_to_the_model() -> None:
    result, _events, client, _pool = _sync(
        [
            _response("", _submit(markdown="Nothing matched.\n\n[[visual:answer]]")),
            _response("", _submit(markdown="Nothing matched.")),
        ]
    )

    assert "no visual has that id" in _tool_result_json(client.calls[1])["error"]
    assert result.content == "Nothing matched."


def test_an_unseen_supporting_visual_goes_back_once_with_its_rows() -> None:
    result, _events, client, pool = _sync(
        [
            _response("", _sql("q1", REVENUE_SQL)),
            _response(
                "",
                ToolCall(
                    "s1",
                    "submit_answer",
                    _visuals(_answer_visual(), _trend_visual()),
                ),
            ),
            _response(
                "",
                ToolCall(
                    "s2",
                    "submit_answer",
                    _visuals(_answer_visual(), _trend_visual()),
                ),
            ),
        ],
        Pool(REGION_ROWS, TREND_ROWS),
        relation=("public", "t"),
    )

    error = _tool_result_json(client.calls[2])["error"]
    assert 'Visual "trend" ("Revenue by day")' in error
    assert 'Visual "answer"' not in error
    assert "had not seen its query's result" in error and "2026-08-01" in error
    assert result.state == "complete"
    assert len(pool.calls) == 2  # the resubmit reuses the run


def test_a_submit_whose_visuals_is_not_a_list_goes_back_to_the_model() -> None:
    result, _events, client, _pool = _sync(
        [
            _response("", _submit(visuals="nope")),
            _response("", _submit()),
        ]
    )

    assert "`visuals` must be a list" in _tool_result_json(client.calls[1])["error"]
    assert result.state == "complete"


def test_the_submit_tool_takes_visuals_not_a_single_sql() -> None:
    _result, _events, client, _pool = _sync([_response("", _submit())])

    spec = next(
        tool["toolSpec"]
        for tool in client.tool_config["tools"]  # type: ignore[index]
        if tool["toolSpec"]["name"] == "submit_answer"
    )
    properties = spec["inputSchema"]["json"]["properties"]
    assert set(properties) == {"markdown", "visuals", "follow_ups"}
    assert properties["visuals"]["items"]["required"] == ["id", "sql"]
    assert "[[visual:<id>]]" in spec["description"]
    assert spec["inputSchema"]["json"]["required"] == ["markdown"]


# --- ending without a submit ------------------------------------------------


def test_text_without_a_submit_gets_one_reminder_then_a_submit_works() -> None:
    result, _events, client, _pool = _sync(
        [
            _response("Revenue was high."),
            _response("", _submit(markdown="Revenue was high in Europe.")),
        ]
    )

    reminder = client.calls[1][-1]
    assert reminder == {"role": "user", "content": [{"text": SUBMIT_REMINDER}]}
    assert client.calls[1][-2]["role"] == "assistant"
    assert result.content == "Revenue was high in Europe."
    assert result.state == "complete"


def test_text_without_a_submit_twice_becomes_the_answer() -> None:
    result, events, client, _pool = _sync(
        [_response("First thoughts."), _response("Revenue was high in Europe.")]
    )

    assert len(client.calls) == 2
    assert result.content == "Revenue was high in Europe."
    assert result.widget_spec is None
    assert not any(run.get("designated") for run in result.sql_runs)
    assert result.state == "complete"
    assert SSEEvent.PROSE_CHUNK in _kinds(events)


def test_an_empty_second_response_falls_back_to_the_first_text() -> None:
    result, _events, _client, _pool = _sync(
        [_response("Revenue was high."), _response("")]
    )

    assert result.content == "Revenue was high."


def test_no_text_and_no_submit_ends_incomplete_with_a_plain_message() -> None:
    result, events, client, _pool = _sync([_response(""), _response("")])

    assert result.content == FAILED_TURN_MESSAGE
    assert result.state == "incomplete"
    assert result.content.strip()
    roles = [message["role"] for message in client.calls[1]]
    assert roles == ["user", "assistant", "user"]
    assert SSEEvent.PROSE_CHUNK in _kinds(events)


# --- budgets ------------------------------------------------------------------


def test_a_query_past_the_budget_gets_the_budget_error() -> None:
    calls = [_sql(f"q{index}", purpose=f"p{index}") for index in range(MAX_QUERIES + 1)]

    result, _events, client, pool = _sync(
        [_response("", *calls), _response("", _submit())]
    )

    assert len(pool.calls) == MAX_QUERIES
    last = client.calls[1][-1]["content"][-1]["toolResult"]["content"][0]["json"]
    assert last == {"error": QUERY_BUDGET_ERROR}
    assert result.state == "complete"


def test_the_submit_still_runs_its_query_after_the_budget_is_used() -> None:
    calls = [_sql(f"q{index}") for index in range(MAX_QUERIES)]

    result, _events, _client, pool = _sync(
        [_response("", *calls), _response("", _submit(sql="SELECT 1 AS one"))]
    )

    assert pool.calls[-1][0] == "SELECT 1 AS one"
    assert result.state == "complete"


def test_the_model_call_cap_ends_the_turn_incomplete_keeping_the_work() -> None:
    result, _events, client, pool = _sync(
        [_response("Looking.", _sql("q"))], max_model_calls=3
    )

    assert len(client.calls) == 3
    assert result.state == "incomplete"
    assert result.content == FAILED_TURN_MESSAGE
    assert len(result.sql_runs) == 3
    assert [entry["text"] for entry in result.thinking_trace] == ["Looking."] * 3
    assert len(pool.calls) == 3


class _Clock:
    """A clock that moves a fixed step each time the loop reads it."""

    def __init__(self, step: float) -> None:
        self._now = 0.0
        self._step = step

    def __call__(self) -> float:
        self._now += self._step
        return self._now


def test_past_its_budget_the_turn_ends_incomplete_with_the_reason_in_the_trace(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Reads: turn start, then once before each model call.
    with caplog.at_level("WARNING", logger="backend.agents.answer_loop"):
        result, events, client, _pool = _sync(
            [_response("Looking.", _sql("q"))],
            turn_deadline_seconds=100,
            clock=_Clock(60),
        )

    assert len(client.calls) == 1  # the second call never starts
    assert result.state == "incomplete"
    assert result.terminal_reason == "turn_deadline"
    assert result.content == FAILED_TURN_MESSAGE
    assert len(result.sql_runs) == 1  # the work before the deadline is kept
    texts = [entry["text"] for entry in result.thinking_trace]
    assert texts == ["Looking.", "This took longer than 100 seconds, so I stopped."]
    assert any(
        record.message == "Answer turn passed its time budget"
        and record.conversation_id  # type: ignore[attr-defined]
        for record in caplog.records
    )


def test_under_its_budget_the_turn_is_unchanged() -> None:
    result, _events, client, _pool = _sync(
        [_response("Looking.", _sql("q")), _response("", _submit())],
        turn_deadline_seconds=100,
        clock=_Clock(1),
    )

    assert result.state == "complete"
    assert len(client.calls) == 2


def test_the_default_budget_comes_from_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.shared.config import get_settings

    monkeypatch.setenv("ETCHBI_ANSWER_TURN_DEADLINE_SECONDS", "42")
    get_settings.cache_clear()
    try:
        loop = AnswerLoop(
            workspace_id=uuid.uuid4(),
            connection_id=uuid.uuid4(),
            dataset_id=uuid.uuid4(),
            conversation_id=uuid.uuid4(),
            client=ScriptedClient([]),
            customer_pool=Pool(),
            event_sink=lambda _event: None,
            compiled_context=_context(),
        )
        assert loop._turn_deadline == 42.0
    finally:
        monkeypatch.delenv("ETCHBI_ANSWER_TURN_DEADLINE_SECONDS")
        get_settings.cache_clear()
    assert get_settings().etchbi_answer_turn_deadline_seconds == 300.0


def test_a_provider_error_ends_incomplete_without_a_fallback_call() -> None:
    result, _events, client, _pool = _sync(
        [_response("", _sql("q1")), RuntimeError("provider down")]
    )

    assert result.state == "incomplete"
    assert result.content == FAILED_TURN_MESSAGE
    assert len(result.sql_runs) == 1
    assert len(client.calls) == 2


def test_a_transient_timeout_is_retried() -> None:
    ReadTimeoutError = type("ReadTimeoutError", (Exception,), {})

    result, events, client, _pool = _sync(
        [ReadTimeoutError("slow"), _response("", _submit())]
    )

    assert len(client.calls) == 2
    assert result.state == "complete"
    assert any(event.event == SSEEvent.THINKING_TRACE_ENTRY for event in events)


@pytest.mark.parametrize(
    ("error", "message", "reason"),
    [
        (
            ModelRequestRejected("model HTTP 400: Operation not allowed"),
            MODEL_REJECTED_TURN_MESSAGE,
            "model_rejected",
        ),
        (
            ModelTransientError("model HTTP 503: unavailable"),
            MODEL_UNAVAILABLE_TURN_MESSAGE,
            "model_unavailable",
        ),
        (
            ModelRateLimitError("model HTTP 429: slow down"),
            MODEL_UNAVAILABLE_TURN_MESSAGE,
            "model_unavailable",
        ),
        (ContextLengthExceeded("too long"), FAILED_TURN_MESSAGE, "error"),
        (RuntimeError("boom"), FAILED_TURN_MESSAGE, "error"),
    ],
)
def test_a_model_failure_ends_the_turn_with_copy_for_its_cause(
    error: Exception, message: str, reason: str
) -> None:
    result, _events, client, _pool = _sync([error])

    assert result.state == "incomplete"
    assert result.content == message
    assert result.terminal_reason == reason
    assert len(client.calls) == 1  # a refusal or an outage is not retried here


def test_a_rejected_request_keeps_the_provider_text_in_the_trace() -> None:
    result, events, _client, _pool = _sync(
        [ModelRequestRejected("model HTTP 400: Operation not allowed")]
    )

    texts = [str(entry["text"]) for entry in result.thinking_trace]
    assert any("Operation not allowed" in text for text in texts)
    assert "Operation not allowed" not in result.content
    assert SSEEvent.THINKING_TRACE_ENTRY in _kinds(events)


def test_the_model_failure_copy_names_no_vendor() -> None:
    for message in (MODEL_REJECTED_TURN_MESSAGE, MODEL_UNAVAILABLE_TURN_MESSAGE):
        for vendor in ("Opper", "OpenAI", "AWS", "Bedrock", "Anthropic", "GLM"):
            assert vendor not in message


# --- narration ----------------------------------------------------------------


def test_narration_is_recorded_once_per_completed_response_not_for_a_submit() -> None:
    result, events, _client, _pool = _sync(
        [
            _response("Pulling revenue by region.", _sql("q1")),
            _response("Europe leads; writing it up.", _submit()),
        ]
    )

    # The second response submitted: its text is a draft of the Answer the
    # submit carries, so only the exploring response is narration.
    assert [entry["text"] for entry in result.thinking_trace] == [
        "Pulling revenue by region."
    ]
    assert all("timeline_seq" in entry for entry in result.thinking_trace)
    assert result.sql_runs[0]["trace_timeline_seq"] == 0
    traced = [e for e in events if e.event == SSEEvent.THINKING_TRACE_ENTRY]
    assert len(traced) == 1
    assert traced[0].payload.delta is False  # type: ignore[union-attr]
    assert "Europe leads" not in result.content


def test_a_submit_report_response_text_is_not_narration() -> None:
    result, _events, _client, _pool = _sync(
        [
            _response("Looking at it.", _sql("q1")),
            _response("Here is the report.", _report_call(views=[_view()])),
        ],
        report_publisher=_Publisher(),
    )

    assert [entry["text"] for entry in result.thinking_trace] == ["Looking at it."]


def test_text_with_no_tool_call_is_narration_once_then_the_answer() -> None:
    result, events, _client, _pool = _sync(
        [_response("Revenue was 200."), _response("Revenue was 200.")]
    )

    assert result.content == "Revenue was 200."
    traced = [e for e in events if e.event == SSEEvent.THINKING_TRACE_ENTRY]
    assert len(traced) == 1


# --- report tools pass through ------------------------------------------------

REPORT_SPECS: list[dict[str, Any]] = [
    {"toolSpec": {"name": "record_memory", "inputSchema": {"json": {}}}},
    {"toolSpec": {"name": "propose_report", "inputSchema": {"json": {}}}},
    {"toolSpec": {"name": "rename_report", "inputSchema": {"json": {}}}},
]


@pytest.fixture(autouse=True)
def _tool_name_sets(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.canvas_edit import tools

    monkeypatch.setattr(tools, "CANVAS_EDIT_TOOL_NAMES", frozenset({"rename_report"}))


def test_report_tools_are_offered_around_the_answer_tools() -> None:
    async def handler(tool: str, arguments: dict[str, Any]) -> CanvasToolOutcome:
        return CanvasToolOutcome(result={"ok": True})

    _result, _events, client, _pool = _sync(
        [_response("", _submit())], canvas_specs=REPORT_SPECS, canvas_handler=handler
    )

    names = [tool["toolSpec"]["name"] for tool in client.tool_config["tools"]]  # type: ignore[index]
    assert names == [
        "record_memory",
        "propose_report",
        "run_sql",
        "submit_answer",
        "submit_report",
        "rename_report",
    ]


def test_a_terminal_report_tool_ends_the_turn_with_its_markdown() -> None:
    seen: list[tuple[str, dict[str, Any]]] = []

    async def handler(tool: str, arguments: dict[str, Any]) -> CanvasToolOutcome:
        seen.append((tool, arguments))
        return CanvasToolOutcome(
            result={"status": "proposed"},
            markdown="Here is the plan for your report.",
            follow_ups=({"label": "Build it", "prefill": "Build it"},),
            terminal=True,
        )

    result, events, client, _pool = _sync(
        [_response("", ToolCall("t1", "propose_report", {"title": "Weekly"}))],
        canvas_specs=REPORT_SPECS,
        canvas_handler=handler,
    )

    assert seen == [("propose_report", {"title": "Weekly"})]
    assert result.content == "Here is the plan for your report."
    assert result.state == "complete"
    assert result.terminal_reason == "canvas_tool"
    assert result.follow_ups == [{"label": "Build it", "prefill": "Build it"}]
    assert len(client.calls) == 1
    chunks = [e for e in events if e.event == SSEEvent.PROSE_CHUNK]
    assert len(chunks) == 1


def test_a_successful_canvas_tool_operation_id_is_kept_on_the_turn() -> None:
    operation_id = uuid.uuid4()

    async def handler(tool: str, arguments: dict[str, Any]) -> CanvasToolOutcome:
        return CanvasToolOutcome(
            result={"status": "applied"},
            markdown="Renamed the report.",
            terminal=True,
            operation_id=operation_id,
        )

    result, _events, _client, _pool = _sync(
        [_response("", ToolCall("rename", "propose_report", {}))],
        canvas_specs=REPORT_SPECS,
        canvas_handler=handler,
    )

    assert result.terminal_reason == "canvas_tool"
    assert result.operation_ids == [operation_id]


def test_a_non_terminal_report_tool_receipt_precedes_the_answer() -> None:
    async def handler(tool: str, arguments: dict[str, Any]) -> CanvasToolOutcome:
        return CanvasToolOutcome(
            result={"status": "recorded"}, markdown="Remembered: show revenue in euros."
        )

    result, events, client, _pool = _sync(
        [
            _response("", ToolCall("m1", "record_memory", {"content": "euros"})),
            _response("", _submit(markdown="Done.")),
        ],
        canvas_specs=REPORT_SPECS,
        canvas_handler=handler,
    )

    assert result.content == "Remembered: show revenue in euros.\n\nDone."
    # The live card reads exactly what is stored.
    chunks = [e.payload.markdown for e in events if e.event == SSEEvent.PROSE_CHUNK]
    assert chunks == [result.content]
    assert _tool_result_json(client.calls[1]) == {"status": "recorded"}


def test_an_unknown_tool_gets_an_error_result() -> None:
    result, _events, client, _pool = _sync(
        [
            _response("", ToolCall("x1", "emit_prose", {"markdown": "old tool"})),
            _response("", _submit()),
        ]
    )

    assert "Unsupported tool" in _tool_result_json(client.calls[1])["error"]
    assert result.state == "complete"


def _tool_errors(result: AnswerTurnResult) -> list[dict[str, Any]]:
    return [
        cast("dict[str, Any]", entry["tool_error"])
        for entry in result.thinking_trace
        if "tool_error" in entry
    ]


def test_every_error_sent_to_the_model_is_kept_in_the_trace_with_its_arguments() -> (
    None
):
    result, _events, _client, _pool = _sync(
        [
            _response("", ToolCall("x1", "emit_prose", {"markdown": "old tool"})),
            _response("", _formatted_sql("q1", {"revenue": "money"})),
            _response("", _submit()),
        ]
    )

    errors = _tool_errors(result)
    assert [error["tool"] for error in errors] == ["emit_prose", "run_sql"]
    assert errors[0]["error"] == "Unsupported tool: emit_prose"
    assert json.loads(errors[0]["input"]) == {"markdown": "old tool"}
    assert errors[1]["error"].startswith("`formats.revenue` must be one of")
    assert json.loads(errors[1]["input"])["formats"] == {"revenue": "money"}
    # Not narration: the chat timeline replays only entries with text.
    entries = [entry for entry in result.thinking_trace if "tool_error" in entry]
    assert all("text" not in entry for entry in entries)
    assert all(isinstance(entry["timeline_seq"], int) for entry in entries)


def test_a_turn_without_errors_keeps_no_error_entries() -> None:
    result, _events, _client, _pool = _sync(
        [_response("", _sql("q1")), _response("", _submit(sql=REVENUE_SQL))]
    )

    assert _tool_errors(result) == []


def test_a_long_rejected_call_keeps_only_the_first_8_kb_of_its_arguments() -> None:
    long_markdown = "x" * 20_000
    result, _events, _client, _pool = _sync(
        [
            _response("", ToolCall("x1", "emit_prose", {"markdown": long_markdown})),
            _response("", _submit()),
        ]
    )

    kept = _tool_errors(result)[0]["input"]
    assert kept.endswith(TOOL_ERROR_INPUT_CUT)
    assert len(kept) == TOOL_ERROR_INPUT_LIMIT + len(TOOL_ERROR_INPUT_CUT)


def test_the_stored_sample_is_the_rows_the_model_saw() -> None:
    many: list[dict[str, object]] = [{"n": index} for index in range(300)]

    result, _events, _client, _pool = _sync(
        [_response("", _sql("q1")), _response("", _submit())], Pool(many)
    )

    run = result.sql_runs[0]
    assert len(run["result_sample"]) == 200  # type: ignore[arg-type]
    assert run["row_count"] == 300
    assert len(run["result_rows"]) == 300  # type: ignore[arg-type]


# --- submit_report ------------------------------------------------------------

SLOT_SQL = (
    "SELECT SUM(x) FILTER (WHERE d >= {{period_start}} AND d < {{period_end}}) "
    "AS cur, SUM(x) FILTER (WHERE d >= {{previous_start}} AND "
    "d < {{previous_end}}) AS prev FROM t"
)
AUGUST = {"kind": "fixed", "start": "2026-08-01", "end": "2026-09-01"}
VIEW_ROWS: list[dict[str, object]] = [{"cur": 110, "prev": 100}]


class _Publisher:
    """Records what the loop publishes, like `reports.build` would write."""

    def __init__(self, refuse: str | None = None, *, undoable: bool = True) -> None:
        self.calls: list[
            tuple[FixedPeriod | PresetPeriod, PeriodWindow, list[ViewToPublish]]
        ] = []
        self._refuse = refuse
        self._undoable = undoable
        self.titles: list[str | None] = []

    async def __call__(
        self,
        period: FixedPeriod | PresetPeriod,
        window: PeriodWindow,
        views: list[ViewToPublish],
        title: str | None = None,
    ) -> PublishedReport:
        self.titles.append(title)
        if self._refuse is not None:
            raise ReportBuildRefused(self._refuse)
        self.calls.append((period, window, views))
        return PublishedReport(
            operation_id=uuid.uuid4(),
            summary=f"Built the report with {len(views)} views",
            undoable=self._undoable,
        )


def _view(
    title: str = "Signups, August vs July",
    sql: str = SLOT_SQL,
    **fields: Any,
) -> dict[str, Any]:
    fields.setdefault("reading", "Signups rose 10% from July.")
    return {"title": title, "sql": sql, **fields}


def _report_call(
    call_id: str = "report",
    *,
    views: list[dict[str, Any]],
    period: dict[str, Any] | None = None,
    **fields: Any,
) -> ToolCall:
    fields.setdefault("markdown", "Signups rose 10% in August.")
    return ToolCall(
        call_id,
        "submit_report",
        {"period": period or AUGUST, "views": views, **fields},
    )


def test_a_report_is_accepted_on_the_first_submit() -> None:
    publisher = _Publisher()
    result, events, client, pool = _sync(
        [
            _response(
                "Let me check August.",
                _sql("q1", "SELECT 1 FROM t"),
                _sql("q2", "SELECT squad, COUNT(*) FROM t GROUP BY 1"),
            ),
            _response(
                "",
                _report_call(
                    title="  August signups vs July  ",
                    views=[
                        _view(
                            chart={"type": "number", "y": ["cur"], "compare": "prev"}
                        ),
                        _view(
                            "By squad", "SELECT squad, COUNT(*) AS n FROM t GROUP BY 1"
                        ),
                    ],
                ),
            ),
        ],
        Pool(
            VIEW_ROWS,
            [{"squad": "North Hub", "n": 3}],
            VIEW_ROWS,
            [{"squad": "North Hub", "n": 3}],
        ),
        report_publisher=publisher,
        relation=("public", "t"),
    )

    assert result.state == "complete"
    assert result.terminal_reason == "submit_report"
    assert result.content == "Signups rose 10% in August."
    assert result.widget_spec is None
    # Every view ran with its slots filled by EtchBI, in submitted order.
    filled = pool.calls[2][0]
    assert "{{" not in filled
    assert "DATE '2026-08-01'" in filled and "DATE '2026-07-01'" in filled
    assert pool.calls[3][0] == "SELECT squad, COUNT(*) AS n FROM t GROUP BY 1"
    # The publisher got the period, its window and the views as the model wrote them.
    ((period, window, views),) = publisher.calls
    assert period == FixedPeriod(start=date(2026, 8, 1), end=date(2026, 9, 1))
    assert window == PeriodWindow(
        date(2026, 8, 1), date(2026, 9, 1), date(2026, 7, 1), date(2026, 8, 1)
    )
    assert [view.title for view in views] == ["Signups, August vs July", "By squad"]
    assert publisher.titles == ["August signups vs July"]
    assert views[0].sql == SLOT_SQL
    assert views[0].reading == "Signups rose 10% from July."
    assert views[0].rows == VIEW_ROWS
    assert views[0].chart == {"type": "number", "y": ["cur"], "compare": "prev"}
    # The filled default-period runs are the designated ones.
    designated = [run for run in result.sql_runs if run.get("designated")]
    assert [run["view_index"] for run in designated] == [0, 1]
    assert designated[0]["sql"] == filled
    assert not result.sql_runs[0].get("designated")
    assert not result.sql_runs[1].get("designated")
    # The message arrives whole, with no widget and a canvas-reload event.
    kinds = _kinds(events)
    assert SSEEvent.WIDGET not in kinds
    assert kinds.count(SSEEvent.PROSE_CHUNK) == 1
    assert kinds.index(SSEEvent.DASHBOARD_OP_APPLIED) < kinds.index(
        SSEEvent.PROSE_CHUNK
    )
    applied = next(e for e in events if e.event == SSEEvent.DASHBOARD_OP_APPLIED)
    assert applied.payload.op == "report_built"  # type: ignore[union-attr]
    assert applied.payload.undoable is True  # type: ignore[union-attr]
    assert result.operation_ids == [applied.payload.operation_id]  # type: ignore[union-attr]
    started = [e for e in events if e.event == SSEEvent.QUERY_STARTED]
    assert started[2].payload.sql == filled  # type: ignore[union-attr]
    assert len(client.calls) == 2


def test_a_non_undoable_report_operation_still_keeps_its_exact_receipt_id() -> None:
    publisher = _Publisher(undoable=False)
    result, events, _client, _pool = _sync(
        [
            _response("", _sql("q1", "SELECT 1 FROM t")),
            _response("", _report_call(views=[_view()])),
        ],
        Pool(VIEW_ROWS, VIEW_ROWS),
        report_publisher=publisher,
    )
    applied = next(
        event for event in events if event.event == SSEEvent.DASHBOARD_OP_APPLIED
    )
    assert applied.payload.undoable is False  # type: ignore[union-attr]
    assert result.operation_ids == [applied.payload.operation_id]  # type: ignore[union-attr]


def test_a_failing_view_returns_indexed_errors_and_the_resubmit_is_accepted() -> None:
    publisher = _Publisher()
    broken = _view("Bad view", "SELECT nope FROM t")
    fixed = _view("Bad view", "SELECT 1 AS cur, 1 AS prev FROM t")
    good = _view("Good view")

    result, _events, client, pool = _sync(
        [
            _response("", _sql("q1", "SELECT 1 FROM t")),
            _response("", _report_call("r1", views=[good, broken])),
            _response("", _report_call("r2", views=[good, fixed])),
        ],
        Pool(
            VIEW_ROWS,
            VIEW_ROWS,
            CustomerDBQueryError("column nope does not exist"),
            VIEW_ROWS,
        ),
        report_publisher=publisher,
    )

    error = _tool_result_json(client.calls[2])["error"]
    assert 'View 2 of 2 ("Bad view")' in error
    assert "View 1" not in error
    assert "submit_report again with the whole report" in error
    # The first rejection published nothing; the resubmit did, reusing the view
    # that had already run for the same period instead of running it again.
    assert len(publisher.calls) == 1
    assert [view.title for view in publisher.calls[0][2]] == ["Good view", "Bad view"]
    assert len(pool.calls) == 4
    assert result.state == "complete"
    # Only the accepted report's runs are designated.
    assert sum(1 for run in result.sql_runs if run.get("designated")) == 2


def test_every_failing_view_is_named_in_one_error() -> None:
    result, _events, client, _pool = _sync(
        [
            _response(
                "",
                _report_call(
                    views=[
                        _view("First", "SELECT nope FROM t"),
                        _view("Second", "SELECT {{period_begin}} FROM t"),
                        {"sql": "SELECT 1 FROM t", "reading": "x"},
                    ]
                ),
            ),
            _response("", _submit(markdown="Giving up.")),
        ],
        Pool(CustomerDBQueryError("no")),
        report_publisher=_Publisher(),
    )

    error = _tool_result_json(client.calls[1])["error"]
    assert 'View 1 of 3 ("First")' in error
    assert 'View 2 of 3 ("Second")' in error and "{{period_begin}}" in error
    assert "View 3 of 3: a view needs a `title`." in error
    assert result.content == "Giving up."


def test_an_unknown_slot_is_a_tool_error_that_names_it_and_runs_nothing() -> None:
    publisher = _Publisher()
    _result, _events, client, pool = _sync(
        [
            _response(
                "", _report_call(views=[_view(sql="SELECT {{this_month}} FROM t")])
            ),
            _response("", _submit()),
        ],
        report_publisher=publisher,
    )

    error = _tool_result_json(client.calls[1])["error"]
    assert "Unknown period slot {{this_month}}" in error
    assert pool.calls == []
    assert publisher.calls == []


BREAKDOWN_SQL = (
    "SELECT {{breakdown}}, SUM(revenue) FILTER (WHERE d >= {{period_start}} AND "
    "d < {{period_end}}) AS cur FROM t GROUP BY {{breakdown}}"
)
BREAKDOWN = {
    "options": [{"column": "region", "label": "Region"}, {"column": "operator"}],
    "default": "region",
}


def test_a_breakdown_view_is_stored_and_every_option_runs_once() -> None:
    publisher = _Publisher()
    result, _events, _client, pool = _sync(
        [
            _response("", _sql("q1", REVENUE_SQL)),
            _response(
                "",
                _report_call(
                    views=[
                        _view("Revenue by group", BREAKDOWN_SQL, breakdown=BREAKDOWN)
                    ]
                ),
            ),
        ],
        Pool(REGION_ROWS, REGION_ROWS, [{"operator": "A", "cur": 1}]),
        report_publisher=publisher,
    )

    assert result.terminal_reason == "submit_report"
    # The default column is filled into the view's own run; the other option runs too.
    assert 'GROUP BY "region"' in pool.calls[1][0]
    assert 'GROUP BY "operator"' in pool.calls[2][0]
    assert "{{" not in pool.calls[1][0] and "{{" not in pool.calls[2][0]
    ((_period, _window, views),) = publisher.calls
    assert views[0].sql == BREAKDOWN_SQL
    assert views[0].breakdown == {
        "options": [{"column": "region", "label": "Region"}, {"column": "operator"}],
        "default": "region",
    }


def test_a_breakdown_without_its_slot_is_a_tool_error_and_runs_nothing() -> None:
    publisher = _Publisher()
    _result, _events, client, pool = _sync(
        [
            _response(
                "", _report_call(views=[_view(sql=SLOT_SQL, breakdown=BREAKDOWN)])
            ),
            _response("", _submit()),
        ],
        report_publisher=publisher,
    )

    error = _tool_result_json(client.calls[1])["error"]
    assert "declares `breakdown` but its SQL has no {{breakdown}} slot" in error
    assert pool.calls == []
    assert publisher.calls == []


def test_a_breakdown_slot_without_a_declaration_is_a_tool_error() -> None:
    publisher = _Publisher()
    _result, _events, client, pool = _sync(
        [
            _response("", _report_call(views=[_view(sql=BREAKDOWN_SQL)])),
            _response("", _submit()),
        ],
        report_publisher=publisher,
    )

    error = _tool_result_json(client.calls[1])["error"]
    assert "the view declares no `breakdown`" in error
    assert pool.calls == []
    assert publisher.calls == []


def test_a_breakdown_whose_default_is_not_an_option_is_a_tool_error() -> None:
    bad = {"options": [{"column": "region"}, {"column": "operator"}], "default": "x"}
    publisher = _Publisher()
    _result, _events, client, pool = _sync(
        [
            _response(
                "", _report_call(views=[_view(sql=BREAKDOWN_SQL, breakdown=bad)])
            ),
            _response("", _submit()),
        ],
        report_publisher=publisher,
    )

    error = _tool_result_json(client.calls[1])["error"]
    assert "`breakdown` needs" in error
    assert pool.calls == []
    assert publisher.calls == []


def test_a_breakdown_option_that_fails_is_a_problem_naming_its_column() -> None:
    bad = {"options": [{"column": "region"}, {"column": "nope"}], "default": "region"}
    publisher = _Publisher()
    _result, _events, client, _pool = _sync(
        [
            _response(
                "", _report_call(views=[_view(sql=BREAKDOWN_SQL, breakdown=bad)])
            ),
            _response("", _submit()),
        ],
        Pool(REGION_ROWS, CustomerDBQueryError("boom")),
        report_publisher=publisher,
    )

    error = _tool_result_json(client.calls[1])["error"]
    assert "View 1 of 1" in error
    assert "grouped by `nope`" in error
    assert publisher.calls == []


def test_a_view_that_never_reads_the_table_is_a_typed_values_error() -> None:
    publisher = _Publisher()
    _result, _events, client, pool = _sync(
        [
            _response(
                "",
                _report_call(
                    views=[
                        _view(sql="SELECT 110 AS cur, 100 AS prev"),
                        _view("Reads it"),
                    ]
                ),
            ),
            _response("", _submit()),
        ],
        report_publisher=publisher,
        relation=("public", "t"),
    )

    error = _tool_result_json(client.calls[1])["error"]
    assert 'View 1 of 2 ("Signups, August vs July")' in error
    assert TYPED_VALUES_ERROR in error
    assert publisher.calls == []
    # The other view still ran, so one resubmit can fix only the broken one.
    assert len(pool.calls) == 1


def test_a_preset_period_resolves_on_the_datasets_latest_data_date() -> None:
    publisher = _Publisher()
    result, _events, _client, pool = _sync(
        [
            _response(
                "",
                _report_call(
                    period={"kind": "preset", "preset": "last_month"}, views=[_view()]
                ),
            )
        ],
        Pool(VIEW_ROWS),
        report_publisher=publisher,
        period_anchor=date(2026, 9, 14),
    )

    ((period, window, _views),) = publisher.calls
    assert period == PresetPeriod(preset="last_month")  # type: ignore[arg-type]
    assert window == PeriodWindow(
        date(2026, 8, 1), date(2026, 9, 1), date(2026, 7, 1), date(2026, 8, 1)
    )
    assert "DATE '2026-08-01'" in pool.calls[0][0]
    assert result.state == "complete"


def test_a_preset_without_a_latest_data_date_is_an_error_not_a_guess() -> None:
    publisher = _Publisher()
    _result, _events, client, pool = _sync(
        [
            _response(
                "",
                _report_call(
                    period={"kind": "preset", "preset": "last_month"}, views=[_view()]
                ),
            ),
            _response("", _submit()),
        ],
        report_publisher=publisher,
        period_anchor=None,
    )

    assert "latest data date" in _tool_result_json(client.calls[1])["error"]
    assert pool.calls == []


@pytest.mark.parametrize(
    "period",
    [
        None,
        {"kind": "fixed", "start": "2026-09-01", "end": "2026-08-01"},
        {"kind": "preset", "preset": "last_fortnight"},
        {"kind": "fixed", "start": "August"},
    ],
)
def test_an_invalid_period_goes_back_to_the_model(
    period: dict[str, Any] | None,
) -> None:
    publisher = _Publisher()
    call = ToolCall(
        "r",
        "submit_report",
        {"markdown": "Report.", "period": period, "views": [_view()]},
    )
    _result, _events, client, pool = _sync(
        [_response("", call), _response("", _submit())], report_publisher=publisher
    )

    assert "`period`" in _tool_result_json(client.calls[1])["error"]
    assert pool.calls == []
    kept = _tool_errors(_result)
    assert [error["tool"] for error in kept] == ["submit_report"]
    assert "`period`" in kept[0]["error"]
    assert publisher.calls == []


def test_a_view_with_no_rows_for_the_period_is_an_error() -> None:
    publisher = _Publisher()
    _result, _events, client, _pool = _sync(
        [_response("", _report_call(views=[_view()])), _response("", _submit())],
        Pool([]),
        report_publisher=publisher,
    )

    error = _tool_result_json(client.calls[1])["error"]
    assert "no rows" in error and "2026-08-01" in error
    assert publisher.calls == []


@pytest.mark.parametrize(
    ("fields", "needle"),
    [
        ({"markdown": " "}, "markdown"),
        ({"views": []}, "views"),
        ({"views": "none"}, "views"),
    ],
)
def test_a_report_missing_a_required_field_goes_back(
    fields: dict[str, Any], needle: str
) -> None:
    arguments = {"markdown": "Report.", "period": AUGUST, "views": [_view()], **fields}
    _result, _events, client, _pool = _sync(
        [
            _response("", ToolCall("r", "submit_report", arguments)),
            _response("", _submit()),
        ],
        report_publisher=_Publisher(),
    )

    assert needle in _tool_result_json(client.calls[1])["error"]


def test_slots_in_run_sql_are_a_mechanical_error_and_not_run() -> None:
    result, _events, client, pool = _sync(
        [
            _response("", _sql("q1", "SELECT 1 FROM t WHERE d >= {{period_start}}")),
            _response("", _submit()),
        ]
    )

    assert _tool_result_json(client.calls[1])["error"] == SLOTS_IN_RUN_SQL_ERROR
    assert pool.calls == []
    assert result.sql_runs == []


def test_a_view_without_slots_is_accepted_and_runs_as_written() -> None:
    publisher = _Publisher()
    sql = "SELECT operator, COUNT(*) AS n FROM t GROUP BY 1"
    _result, _events, _client, pool = _sync(
        [_response("", _report_call(views=[_view("All-time operators", sql)]))],
        Pool([{"operator": "A", "n": 2}]),
        report_publisher=publisher,
    )

    assert pool.calls[0][0] == sql
    assert publisher.calls[0][2][0].sql == sql


def test_a_report_view_typing_the_reports_own_dates_is_sent_back() -> None:
    publisher = _Publisher()
    typed = (
        "SELECT SUM(x) AS n FROM t WHERE d >= DATE '2026-08-01' AND d <= '2026-08-31'"
    )
    _result, _events, client, pool = _sync(
        [
            _response("", _report_call(views=[_view("August total", typed)])),
            _response("", _submit()),
        ],
        report_publisher=publisher,
    )

    error = _tool_result_json(client.calls[1])["error"]
    assert "types the report's own dates (2026-08-01, 2026-08-31)" in error
    assert pool.calls == []
    assert publisher.calls == []


def _op_summary(events: list[TypedSSEEvent]) -> str:
    (event,) = [e for e in events if e.event == SSEEvent.DASHBOARD_OP_APPLIED]
    return str(event.payload.summary)  # type: ignore[union-attr]


def test_the_receipt_names_a_view_that_counts_different_rows() -> None:
    """RB-11: the squad view left the manual rows in while the others took them
    out; the user reads that in the receipt, the model is not asked about it."""
    manual_out = SLOT_SQL.replace("FROM t", "FROM t WHERE is_manual = false")
    views = [
        _view("Signups", manual_out),
        _view("FTDs", manual_out.replace("SUM(x)", "SUM(y)")),
        _view("Squads", SLOT_SQL),
    ]
    _result, events, _client, _pool = _sync(
        [_response("", _report_call(views=views))],
        Pool(VIEW_ROWS),
        report_publisher=_Publisher(),
    )

    assert _op_summary(events) == (
        "Built the report with 3 views · Counts different rows from the other "
        'views: "Squads"'
    )


def test_the_receipt_says_nothing_when_every_view_counts_the_same_rows() -> None:
    _result, events, _client, _pool = _sync(
        [_response("", _report_call(views=[_view("A"), _view("B")]))],
        Pool(VIEW_ROWS),
        report_publisher=_Publisher(),
    )

    assert _op_summary(events) == "Built the report with 2 views"


def test_a_publisher_refusal_ends_the_turn_with_its_message() -> None:
    result, events, client, _pool = _sync(
        [
            _response("", _sql("q1", "SELECT 1 FROM t")),
            _response("", _report_call(views=[_view()])),
        ],
        Pool(VIEW_ROWS),
        report_publisher=_Publisher(
            refuse="The sample dataset does not support dashboards."
        ),
    )

    assert result.content == "The sample dataset does not support dashboards."
    assert result.state == "complete"
    assert result.operation_ids == []
    assert SSEEvent.DASHBOARD_OP_APPLIED not in _kinds(events)
    assert len(client.calls) == 2


def test_a_report_cannot_be_built_without_a_publisher() -> None:
    _result, _events, client, pool = _sync(
        [_response("", _report_call(views=[_view()])), _response("", _submit())]
    )

    assert "cannot be built" in _tool_result_json(client.calls[1])["error"]
    assert pool.calls == []


# -- text written from rows the model has seen --------------------------------


def test_an_answer_whose_rows_were_never_seen_gets_them_back_first() -> None:
    """A submit with SQL the model never ran returns its rows; the resubmit is
    accepted without running the query again."""
    result, _events, client, pool = _sync(
        [
            _response("", _submit(sql=REVENUE_SQL, markdown="Europe led (guess).")),
            _response("", _submit(sql=REVENUE_SQL, markdown="Europe led.")),
        ],
        Pool(REGION_ROWS),
    )

    error = _tool_result_json(client.calls[1])["error"]
    assert "had not seen its query's result" in error
    assert "submit_answer" in error
    assert '"row_count"' in error and "Europe" in error
    assert result.state == "complete"
    assert result.content.startswith("Europe led.")
    assert len(pool.calls) == 1
    assert [run for run in result.sql_runs if run.get("designated")]


def test_rows_explored_under_another_alias_count_as_seen() -> None:
    """The same numbers read back under different column names are the same result."""
    result, _events, client, _pool = _sync(
        [
            _response("", _sql("q1", "SELECT region AS r, SUM(x) AS s FROM t")),
            _response("", _submit(sql=REVENUE_SQL, markdown="Europe led.")),
        ],
        Pool(
            REGION_ROWS,
            [{"region": r["region"], "revenue": r["revenue"]} for r in REGION_ROWS],
        ),
    )

    assert result.content.startswith("Europe led.")
    assert len(client.calls) == 2


# -- a result is seen when its rows were seen, not its exact shape (AV-15) ----

OTHER_SQL = "SELECT region, SUM(revenue) AS total FROM t GROUP BY 1 ORDER BY 2"
EIGHT_REGIONS: list[dict[str, object]] = [
    {"region": f"R{n}", "revenue": Decimal(100 - n), "orders": n * 7} for n in range(8)
]


def _read_then_submit(
    seen: list[dict[str, object]], query: list[dict[str, object]]
) -> tuple[Any, Any, Any]:
    """The model reads `seen`, then submits a query that returns `query`."""
    result, _events, client, pool = _sync(
        [
            _response("", _sql("q1", REVENUE_SQL)),
            _response("", _submit(sql=OTHER_SQL, markdown="First.")),
            _response("", _submit(sql=OTHER_SQL, markdown="Second.")),
        ],
        Pool(seen, query),
    )
    return result, client, pool


def _accepted_at_once(client: Any) -> bool:
    return len(client.calls) == 2


def test_a_visual_query_that_renames_the_columns_of_a_seen_result_is_accepted() -> None:
    result, client, _pool = _read_then_submit(
        REGION_ROWS,
        [{"area": r["region"], "total": r["revenue"]} for r in REGION_ROWS],
    )

    assert _accepted_at_once(client)
    assert result.content.startswith("First.")


def test_a_visual_query_that_re_sorts_a_seen_result_is_accepted() -> None:
    _result, client, _pool = _read_then_submit(REGION_ROWS, REGION_ROWS[::-1])

    assert _accepted_at_once(client)


def test_a_visual_query_returning_a_subset_of_a_seen_result_is_accepted() -> None:
    _result, client, _pool = _read_then_submit(EIGHT_REGIONS, EIGHT_REGIONS[:3])

    assert _accepted_at_once(client)


def test_a_visual_query_that_drops_a_column_the_model_saw_is_accepted() -> None:
    _result, client, _pool = _read_then_submit(
        EIGHT_REGIONS,
        [{"region": r["region"], "revenue": r["revenue"]} for r in EIGHT_REGIONS],
    )

    assert _accepted_at_once(client)


def test_a_derived_column_the_model_never_saw_goes_back_with_the_rows() -> None:
    derived: list[dict[str, object]] = [
        {"region": "Europe", "revenue": Decimal("120"), "share": Decimal("0.6")},
        {"region": "Asia", "revenue": Decimal("80"), "share": Decimal("0.4")},
    ]
    result, client, pool = _read_then_submit(REGION_ROWS, derived)

    error = _tool_result_json(client.calls[2])["error"]
    assert "had not seen its query's result" in error and "0.6" in error
    # Once the model has read the returned rows the same submit is accepted.
    assert result.content.startswith("Second.")
    assert len(client.calls) == 3
    assert len(pool.calls) == 2


def test_a_seen_number_under_another_rows_label_is_not_seen() -> None:
    swapped: list[dict[str, object]] = [
        {"region": "Europe", "revenue": Decimal("80")},
        {"region": "Asia", "revenue": Decimal("120")},
    ]
    _result, client, _pool = _read_then_submit(REGION_ROWS, swapped)

    assert (
        "had not seen its query's result" in _tool_result_json(client.calls[2])["error"]
    )


def test_values_that_differ_only_by_a_decimal_float_round_trip_are_seen() -> None:
    seen: list[dict[str, object]] = [{"region": "Europe", "rate": Decimal("0.3")}]
    query: list[dict[str, object]] = [{"region": "Europe", "rate": 0.1 + 0.2}]
    _result, client, _pool = _read_then_submit(seen, query)

    assert _accepted_at_once(client)


def test_values_that_differ_at_the_third_decimal_are_not_seen() -> None:
    seen: list[dict[str, object]] = [{"region": "Europe", "rate": Decimal("0.668")}]
    query: list[dict[str, object]] = [{"region": "Europe", "rate": Decimal("0.6683")}]
    _result, client, _pool = _read_then_submit(seen, query)

    assert (
        "had not seen its query's result" in _tool_result_json(client.calls[2])["error"]
    )


def test_boolean_none_and_padded_labels_match_across_columns() -> None:
    seen: list[dict[str, object]] = [
        {"region": "Europe", "active": True, "note": None, "n": 5}
    ]
    reordered: list[dict[str, object]] = [
        {"note": None, "n": 5, "active": True, "label": " Europe "}
    ]
    _result, client, _pool = _read_then_submit(seen, reordered)
    assert _accepted_at_once(client)

    # False is a known label here (another seen row carries it), so the row is
    # not a relabel and must be covered by a single seen row.
    both: list[dict[str, object]] = [
        *seen,
        {"region": "Asia", "active": False, "note": None, "n": 7},
    ]
    flipped: list[dict[str, object]] = [
        {"region": "Europe", "active": False, "note": None, "n": 5}
    ]
    _result, client, _pool = _read_then_submit(both, flipped)
    assert (
        "had not seen its query's result" in _tool_result_json(client.calls[2])["error"]
    )


# -- derived numbers and relabeled rows (AV-15, round 2) ----------------------

UNSEEN_ERROR = "had not seen its query's result"


def _rejected(client: Any) -> bool:
    return UNSEEN_ERROR in _tool_result_json(client.calls[2])["error"]


FTDS_SEEN: list[dict[str, object]] = [
    {"date": "2026-08-10", "ftds": Decimal("150"), "previous_ftds": Decimal("100")}
]


@pytest.mark.parametrize(
    ("change_column", "value"),
    [
        ("change", Decimal("50")),  # a - b
        ("ratio", 1.5),  # a / b
        ("relative_change", Decimal("0.5")),  # a / b - 1
        ("previous_vs_current", Decimal("-50")),  # b - a (the other order)
        ("change_percent", Decimal("50")),  # (a / b - 1) * 100
        ("change_points", Decimal("5000")),  # (a - b) * 100
    ],
)
def test_a_change_column_beside_the_numbers_it_compares_is_seen(
    change_column: str, value: object
) -> None:
    query: list[dict[str, object]] = [{**FTDS_SEEN[0], change_column: value}]
    _result, client, _pool = _read_then_submit(FTDS_SEEN, query)

    assert _accepted_at_once(client)


def test_a_change_computed_from_seen_floats_is_seen_within_the_tolerance() -> None:
    seen: list[dict[str, object]] = [{"k": "Europe", "now": 0.7, "before": 0.3}]
    query: list[dict[str, object]] = [
        {"k": "Europe", "now": 0.7, "before": 0.3, "rel": 0.7 / 0.3 - 1}
    ]
    _result, client, _pool = _read_then_submit(seen, query)

    assert _accepted_at_once(client)


def test_a_number_that_is_no_allowed_derivation_of_the_row_is_not_seen() -> None:
    # 150 - 100 = 50, not 51; and 150 + 100 is not a derivation at all.
    for value in (Decimal("51"), Decimal("250")):
        query: list[dict[str, object]] = [{**FTDS_SEEN[0], "change": value}]
        _result, client, _pool = _read_then_submit(FTDS_SEEN, query)

        assert _rejected(client)


def test_a_change_derived_from_a_number_the_model_never_saw_is_not_seen() -> None:
    # 70 is unseen, so 150 - 70 = 80 cannot be derived from covered numbers.
    query: list[dict[str, object]] = [
        {"date": "2026-08-10", "ftds": Decimal("150"), "previous": 70, "change": 80}
    ]
    _result, client, _pool = _read_then_submit(FTDS_SEEN, query)

    assert _rejected(client)


def test_a_derived_number_does_not_derive_another() -> None:
    # 50 = 150 - 100 is derivable; 0.5 = 50 / 100 would need it as an input,
    # and 0.5 is not a ratio or change of 150 and 100.
    query: list[dict[str, object]] = [
        {**FTDS_SEEN[0], "change": Decimal("50"), "share_of_previous": 0.5 * 1.01}
    ]
    _result, client, _pool = _read_then_submit(FTDS_SEEN, query)

    assert _rejected(client)


def test_a_change_beside_a_label_the_seen_row_lacks_is_not_seen() -> None:
    query: list[dict[str, object]] = [
        {**FTDS_SEEN[0], "date": "2026-08-17", "change": Decimal("50")}
    ]
    _result, client, _pool = _read_then_submit(FTDS_SEEN, query)

    assert _rejected(client)


WEEKS_SEEN: list[dict[str, object]] = [
    {"week": "2026-08-03", "revenue": Decimal("1234.5"), "orders": 99},
    {"week": "2026-08-10", "revenue": Decimal("987.25"), "orders": 80},
]


def test_weeks_relabeled_from_dates_to_text_with_the_same_numbers_are_seen() -> None:
    query: list[dict[str, object]] = [
        {"label": "Aug 3\u20139", "revenue": Decimal("1234.5"), "orders": 99},
        {"label": "Aug 10\u201316", "revenue": Decimal("987.25"), "orders": 80},
    ]
    _result, client, _pool = _read_then_submit(WEEKS_SEEN, query)

    assert _accepted_at_once(client)


def test_a_relabel_that_two_seen_rows_could_own_is_not_seen() -> None:
    seen: list[dict[str, object]] = [
        {"week": "2026-08-03", "revenue": 500},
        {"week": "2026-08-10", "revenue": 500},
    ]
    query: list[dict[str, object]] = [{"week": "Aug 3\u20139", "revenue": 500}]
    _result, client, _pool = _read_then_submit(seen, query)

    assert _rejected(client)


def test_a_relabel_needs_the_numbers_of_a_single_seen_row() -> None:
    # 1234.5 is the first week's and 80 is the second's.
    query: list[dict[str, object]] = [
        {"label": "Aug 3\u20139", "revenue": Decimal("1234.5"), "orders": 80}
    ]
    _result, client, _pool = _read_then_submit(WEEKS_SEEN, query)

    assert _rejected(client)


def test_a_seen_row_swapped_onto_known_labels_is_not_relabeled() -> None:
    seen: list[dict[str, object]] = [
        {"region": "Europe", "revenue": Decimal("120"), "orders": 7},
        {"region": "Asia", "revenue": Decimal("80"), "orders": 3},
    ]
    swapped: list[dict[str, object]] = [
        {"region": "Europe", "revenue": Decimal("80"), "orders": 3},
        {"region": "Asia", "revenue": Decimal("120"), "orders": 7},
    ]
    _result, client, _pool = _read_then_submit(seen, swapped)

    assert _rejected(client)


def test_a_single_small_number_under_a_new_label_is_not_seen() -> None:
    seen: list[dict[str, object]] = [{"week": "2026-08-03", "rate": Decimal("0.5")}]
    query: list[dict[str, object]] = [{"week": "Aug 3\u20139", "rate": Decimal("0.5")}]
    _result, client, _pool = _read_then_submit(seen, query)

    assert _rejected(client)


def test_a_single_number_of_one_or_more_under_a_new_label_is_seen() -> None:
    seen: list[dict[str, object]] = [{"week": "2026-08-03", "orders": 99}]
    query: list[dict[str, object]] = [{"week": "Aug 3\u20139", "orders": 99}]
    _result, client, _pool = _read_then_submit(seen, query)

    assert _accepted_at_once(client)


def _seen_rows_of(*results: list[dict[str, object]]) -> Any:
    from backend.agents import answer_loop

    seen = answer_loop._SeenRows()
    for rows in results:
        seen.add(answer_loop._result_rows(_run_rows(rows)))
    return seen


def _covers(seen: Any, rows: list[dict[str, object]]) -> bool:
    from backend.agents import answer_loop

    return bool(seen.covers(answer_loop._result_rows(_run_rows(rows))))


def test_a_relabel_matches_the_numbers_as_a_multiset() -> None:
    seen = _seen_rows_of([{"week": "2026-08-03", "a": 5, "b": 3}])

    assert _covers(seen, [{"week": "W1", "a": 3, "b": 5}])
    assert not _covers(seen, [{"week": "W1", "a": 5, "b": 5}])


def test_a_new_label_with_no_numbers_is_not_seen() -> None:
    seen = _seen_rows_of([{"week": "2026-08-03", "a": 5, "b": 3}])

    assert not _covers(seen, [{"week": "W1"}])


def test_a_relabel_sees_rows_from_every_result_the_model_read() -> None:
    seen = _seen_rows_of(
        [{"week": "2026-08-03", "revenue": 1234.5}],
        [{"week": "2026-08-10", "revenue": 987.25}],
    )

    assert _covers(seen, [{"w": "Aug 10\u201316", "r": 987.25}])
    # The same figure in two results is one row, not an ambiguity.
    again = _seen_rows_of(
        [{"week": "2026-08-03", "revenue": 1234.5}],
        [{"week": "2026-08-03", "revenue": 1234.5}],
    )
    assert _covers(again, [{"w": "Aug 3\u20139", "r": 1234.5}])


def _run_rows(rows: list[dict[str, object]]) -> dict[str, object]:
    return {"result_rows": rows}


def test_a_large_result_is_compared_as_a_whole_like_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.agents import answer_loop

    monkeypatch.setattr(answer_loop, "ROW_COVERAGE_MAX_RESULT_ROWS", 3)
    rows: list[dict[str, object]] = [{"k": f"k{n}", "v": n} for n in range(4)]
    seen = answer_loop._SeenRows()
    seen.add(answer_loop._result_rows(_run_rows(rows)))

    # The same values in the same order are seen; a re-sort is not (exact match).
    assert seen.covers(answer_loop._result_rows(_run_rows(rows)))
    assert not seen.covers(answer_loop._result_rows(_run_rows(rows[::-1])))
    # Small results still use the row test against the same seen rows.
    assert seen.covers(answer_loop._result_rows(_run_rows(rows[::-1][:2])))


def test_a_large_seen_set_falls_back_to_the_whole_result_comparison(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.agents import answer_loop

    monkeypatch.setattr(answer_loop, "ROW_COVERAGE_MAX_SEEN_ROWS", 3)
    rows: list[dict[str, object]] = [{"k": f"k{n}", "v": n} for n in range(4)]
    seen = answer_loop._SeenRows()
    seen.add(answer_loop._result_rows(_run_rows(rows)))

    assert not seen.covers(answer_loop._result_rows(_run_rows(rows[:2])))
    assert seen.covers(answer_loop._result_rows(_run_rows(rows)))


def test_a_query_run_in_the_same_response_as_the_submit_is_not_yet_seen() -> None:
    """The model wrote the submit before reading that run's result."""
    _result, _events, client, _pool = _sync(
        [
            _response(
                "",
                _sql("q1", REVENUE_SQL),
                _submit(sql=REVENUE_SQL, markdown="Europe led (guess)."),
            ),
            _response("", _submit(sql=REVENUE_SQL, markdown="Europe led.")),
        ],
        Pool(REGION_ROWS),
    )

    # The second tool result in that turn is the submit's.
    error = _tool_result_json(client.calls[1], index=1)["error"]
    assert "had not seen its query's result" in error


def test_a_report_view_whose_rows_were_never_seen_is_returned_with_them() -> None:
    """Each view's Reading is written from its rows: an unseen view comes back
    with its rows, numbered like any other view problem."""
    publisher = _Publisher()
    result, _events, client, _pool = _sync(
        [
            _response("", _report_call("r1", views=[_view("Signups")])),
            _response("", _report_call("r2", views=[_view("Signups")])),
        ],
        Pool(VIEW_ROWS),
        report_publisher=publisher,
    )

    error = _tool_result_json(client.calls[1])["error"]
    assert 'View 1 of 1 ("Signups")' in error
    assert "had not seen its query's result" in error
    assert len(publisher.calls) == 1
    assert result.terminal_reason == "submit_report"


def test_a_report_view_with_a_previous_period_never_queried_is_returned() -> None:
    """One of the real catches: the model read this month, not last month's."""
    publisher = _Publisher()
    result, _events, client, _pool = _sync(
        [
            _response("", _sql("q1", "SELECT 1 FROM t")),
            _response("", _report_call("r1", views=[_view("Signups")])),
            _response("", _report_call("r2", views=[_view("Signups")])),
        ],
        Pool(VIEW_ROWS, [{"cur": 110, "prev": 95}]),
        report_publisher=publisher,
    )

    error = _tool_result_json(client.calls[2])["error"]
    assert 'View 1 of 1 ("Signups")' in error
    assert "had not seen its query's result" in error and "95" in error
    assert len(publisher.calls) == 1
    assert result.terminal_reason == "submit_report"


def test_a_report_view_that_renames_what_the_model_read_is_accepted() -> None:
    publisher = _Publisher()
    _result, _events, client, _pool = _sync(
        [
            _response("", _sql("q1", "SELECT 1 FROM t")),
            _response("", _report_call("r1", views=[_view("Signups")])),
        ],
        Pool(VIEW_ROWS, [{"before": 100, "now": 110}]),
        report_publisher=publisher,
    )

    assert len(client.calls) == 2
    assert len(publisher.calls) == 1


def test_a_grouped_report_view_comes_back_with_its_totals_of_all_rows() -> None:
    sql = (
        "SELECT squad, SUM(x) FILTER (WHERE d >= {{period_start}} "
        "AND d < {{period_end}}) AS cur FROM t GROUP BY squad"
    )
    rows: list[dict[str, object]] = [
        {"squad": "North", "cur": Decimal("10.25")},
        {"squad": "South", "cur": Decimal("20.5")},
    ]
    _result, _events, client, _pool = _sync(
        [
            _response("", _report_call("r1", views=[_view("Squads", sql)])),
            _response("", _report_call("r2", views=[_view("Squads", sql)])),
        ],
        Pool(rows),
        report_publisher=_Publisher(),
    )

    error = _tool_result_json(client.calls[1])["error"]
    assert '"totals_of_all_rows": {"cur": 30.75}' in error


def test_a_compare_label_is_text_and_never_a_column_the_result_must_have() -> None:
    from backend.agents.answer_loop import CHART_SCHEMA, _chart_columns_missing

    rows: list[object] = [{"revenue": 10, "july_revenue": 8}]
    chart = {
        "type": "number",
        "y": ["revenue"],
        "compare": "july_revenue",
        "compare_label": "July",
    }

    missing, available = _chart_columns_missing(chart, rows)

    assert missing == []
    assert available == ["revenue", "july_revenue"]
    assert CHART_SCHEMA["properties"]["compare_label"]["type"] == "string"


def test_labels_are_names_and_never_columns_the_result_must_have() -> None:
    from backend.agents.answer_loop import (
        CHART_SCHEMA,
        VISUALS_GUIDE,
        _chart_columns_missing,
    )

    rows: list[object] = [{"revenue": 10, "ftd": 8}]
    chart = {
        "type": "number",
        "y": ["revenue", "ftd"],
        "labels": ["", "First-time deposits"],
    }

    missing, _available = _chart_columns_missing(chart, rows)

    assert missing == []
    assert CHART_SCHEMA["properties"]["labels"]["type"] == "array"
    assert "labels optionally names each y as the reader should see it" in VISUALS_GUIDE


def test_a_detail_column_the_result_lacks_is_reported_missing() -> None:
    from backend.agents.answer_loop import CHART_SCHEMA, _chart_columns_missing

    rows: list[object] = [{"site": "a", "revenue": 10}]
    chart = {"type": "bar", "x": "site", "y": ["revenue"], "detail": "change"}

    missing, _available = _chart_columns_missing(chart, rows)

    assert missing == ["change"]
    assert CHART_SCHEMA["properties"]["detail"]["type"] == "string"


def test_the_format_fields_are_text_the_result_never_has_to_contain() -> None:
    from backend.agents.answer_loop import CHART_SCHEMA, _chart_columns_missing

    rows: list[object] = [{"site": "a", "gap": 0.1}]
    chart = {
        "type": "bar",
        "x": "site",
        "y": ["gap"],
        "y_format": "points",
        "detail_format": "percent",
    }

    missing, _available = _chart_columns_missing(chart, rows)

    assert missing == []
    props = CHART_SCHEMA["properties"]
    assert props["y_format"]["enum"] == ["number", "currency", "percent", "points"]
    assert props["detail_format"]["enum"] == props["y_format"]["enum"]


def test_the_detail_sign_field_is_a_flag_the_result_never_has_to_contain() -> None:
    from backend.agents.answer_loop import (
        CHART_SCHEMA,
        VISUALS_GUIDE,
        _chart_columns_missing,
    )

    rows: list[object] = [{"site": "a", "gap": 0.1, "chg": 0.2}]
    chart = {
        "type": "bar",
        "x": "site",
        "y": ["gap"],
        "detail": "chg",
        "detail_sign": True,
    }

    missing, _available = _chart_columns_missing(chart, rows)

    assert missing == []
    assert CHART_SCHEMA["properties"]["detail_sign"]["type"] == "boolean"
    assert "detail_sign: true when the detail column is a change" in VISUALS_GUIDE
    assert "Say currency when the values are money" in VISUALS_GUIDE


def test_a_list_of_compare_columns_is_checked_one_by_one() -> None:
    from backend.agents.answer_loop import CHART_SCHEMA, _chart_columns_missing

    rows: list[object] = [{"a": 1, "b": 2, "prior_a": 1}]
    chart = {"type": "number", "y": ["a", "b"], "compare": ["prior_a", "", "prior_c"]}

    missing, _available = _chart_columns_missing(chart, rows)

    assert missing == ["prior_c"]
    options = CHART_SCHEMA["properties"]["compare"]["anyOf"]
    kinds = [option["type"] for option in options]
    assert kinds == ["string", "array"]


def test_a_note_is_text_the_result_never_has_to_contain() -> None:
    from backend.agents.answer_loop import (
        CHART_SCHEMA,
        VISUALS_GUIDE,
        _chart_columns_missing,
    )

    rows: list[object] = [{"site": "a", "n": 1}]
    chart = {"type": "bar", "x": "site", "y": ["n"], "note": "Share of 13,152 signups"}

    missing, _available = _chart_columns_missing(chart, rows)

    assert missing == []
    assert CHART_SCHEMA["properties"]["note"]["type"] == "string"
    assert "note optionally" in VISUALS_GUIDE
    # Free text is still accepted verbatim, but its example must be stable
    # when the query reruns with a different period or population.
    assert "Share of 13,152 signups" not in VISUALS_GUIDE
    assert "static" in CHART_SCHEMA["properties"]["note"]["description"].lower()


def test_starrocks_tool_descriptions_and_result_metadata_are_scoped_to_one_turn() -> (
    None
):
    from backend.query.dialect import Dialect

    sql = "SELECT `region`, SUM(`revenue`) AS revenue FROM `sales`.`orders` GROUP BY 1"
    result, _, client, pool = _sync(
        [
            _response("", _sql("query", sql)),
            _response(
                "",
                _submit(
                    sql=sql,
                    chart={"type": "bar", "x": "region", "y": ["revenue"]},
                ),
            ),
        ],
        relation=("sales", "orders"),
        dialect=Dialect.STARROCKS,
    )
    assert result.state == "complete"
    assert pool.calls == [(sql, "explore")]
    assert result.sql_runs[0]["sql"] == sql
    payload = _tool_result_json(client.calls[1])
    assert payload["totals_of_all_rows"] == {"revenue": 200}
    native = json.dumps(client.tool_config)
    assert "StarRocks" in native and "DATE_SUB" in native
    assert "PostgreSQL" not in native and "::numeric" not in native
    postgres = json.dumps(AnswerLoop._tool_config([]))
    assert "PostgreSQL" in postgres and "StarRocks" not in postgres


def test_starrocks_report_slots_and_breakdowns_preserve_the_submitted_recipe() -> None:
    from backend.query.dialect import Dialect

    sql = (
        "SELECT {{breakdown}}, SUM(revenue) AS revenue FROM `sales`.`orders` "
        "WHERE `day` >= {{period_start}} AND `day` < {{period_end}} GROUP BY 1"
    )
    publisher = _Publisher()
    result, _, _, pool = _sync(
        [
            _response("", _sql("query", "SELECT * FROM `sales`.`orders`")),
            _response(
                "",
                _report_call(
                    views=[
                        _view(
                            sql=sql,
                            breakdown={
                                "default": "region",
                                "options": [{"column": "region"}, {"column": "site"}],
                            },
                        )
                    ]
                ),
            ),
        ],
        relation=("sales", "orders"),
        report_publisher=publisher,
        dialect=Dialect.STARROCKS,
    )
    assert result.terminal_reason == "submit_report"
    assert "SELECT `region`" in pool.calls[1][0]
    assert "SELECT `site`" in pool.calls[2][0]
    assert "DATE '2026-08-01'" in pool.calls[2][0]
    assert publisher.calls[0][2][0].sql == sql
