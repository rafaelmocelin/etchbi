"""The chat answer loop (ADR 0024): the model writes the Answer.

The model explores with `run_sql`, then finishes with one `submit_answer` call:
the markdown it wants the user to read, with `[[visual:<id>]]` on its own line
wherever a visual goes, and the visuals themselves, each a query and a chart
request, plus follow-ups. EtchBI runs every visual's query for its full rows,
draws each chart or table from them (`widgets/from_result.py`), saves the turn
and streams it. The visual with id `answer` is the answer visual: required
whenever the answer has data, and the one Keep acts on (the only run marked
`designated`).

A report is built the same way: the model explores, then calls `submit_report`
once with every view (title, SQL written against the period slots, Reading,
optional chart), the report's default period and the chat message. EtchBI fills
the slots for that period and runs each view (`reports.view_run.run_view`); a
view that fails, never reads the table or names an unknown slot goes back to
the model as one error list, otherwise the views are published onto the
conversation's report in one transaction (`reports.build`).

Only mechanical problems go back to the model: SQL that is unsafe or fails, a
view or visual that never reads the table, a visual never placed (or a
placement with no visual), a chart naming a column its result lacks, an unknown
period slot, a submit missing a required field, a response that neither
submitted nor called a tool (one reminder). Nothing here judges the Answer: no
contract, grounding, verification, evidence envelope, widget validation, repair
or rewind.

The model's text between tool calls is held until its response completes and is
recorded as one trace entry, unless that response submitted (then the text is a
draft of the answer the submit carries).

An open report is changed with `edit_report`: a list of changes (add a view,
update view X, remove view X) plus an optional rename and new default period.
Only the views it names are run; the rest are kept exactly as they are
(`reports.edit`). Its acceptance is as mechanical as `submit_report`'s.

The memory tools and `undo_last_operation` chat offers are passed through
untouched: same specs, same handler, same terminal semantics.

This module mirrors the control arm in `evaluation/arms/control_arm.py`, the
loop RB-2 measured: same tools, same shape of the `run_sql` result, plus the
totals of a grouped result's additive columns (`totals_of_all_rows`, RB-8).
"""

from __future__ import annotations

import asyncio
import bisect
import copy
import json
import logging
import math
import time
import uuid
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any, Literal, Protocol

from backend.agents.model_client import (
    CanvasToolOutcome,
    EventSink,
    SupportsCanvasTool,
    SupportsInsightInvoke,
    SupportsQueryExecutor,
    ToolCall,
    TurnResponse,
)
from backend.agents.sql_errors import sql_failure_message, sql_tool_error
from backend.context.manifest import section_for_content
from backend.context.prompt import CompiledContext
from backend.observability.cost_tracker import stamp_tool_outcome
from backend.observability.purposes import ANSWER_QUESTION
from backend.query.additive_columns import (
    column_totals,
    covers_every_group,
    plain_number,
    share_columns,
)
from backend.query.breakdown_slots import (
    BreakdownSpec,
    fill_breakdown,
    has_breakdown_slot,
    parse_breakdown_spec,
)
from backend.query.dialect import Dialect
from backend.query.display_values import (
    FORMATS,
    format_error,
    totals_with_display,
    with_display,
    with_shares,
)
from backend.query.period_slots import (
    FixedPeriod,
    PeriodSlotError,
    PeriodWindow,
    PresetPeriod,
    fill_slots,
    parse_period_spec,
    period_slots_in,
    resolve_window,
    slots_in,
    typed_period_dates,
)
from backend.query.population import views_counting_different_rows
from backend.reports.view_run import (
    EditableView,
    ReportEditToApply,
    ViewChange,
    ViewToPublish,
    run_view,
)
from backend.shared.config import get_settings
from backend.shared.date_presets import DatePreset
from backend.shared.errors import (
    EtchBIError,
    ModelRequestRejected,
    ModelTransientError,
    ReportBuildRefused,
)
from backend.shared.sse_events import (
    DashboardOpApplied,
    FollowUpItem,
    FollowUps,
    ProseChunk,
    QueryCompleted,
    QueryFailed,
    QueryStarted,
    SSEEvent,
    ThinkingTraceEntry,
    TypedSSEEvent,
    Widget,
)
from backend.widgets.from_result import widget_from_result
from backend.widgets.placements import placed_ids

logger = logging.getLogger(__name__)

#: Queries the model may run (more with `reasoning`), then a budget error.
MAX_QUERIES = 12
MAX_QUERIES_WITH_REASONING = 18
#: Model calls per turn, hard cap.
MAX_MODEL_CALLS = 24
#: Rows of a `run_sql` result the model sees; the full result is kept for the chart.
MODEL_ROW_CAP = 200
#: Rows of `query_completed`'s preview.
EVENT_SAMPLE_ROWS = 3
MAX_FOLLOW_UPS = 3

SUBMIT_REMINDER = (
    "Finish by calling submit_answer (or submit_report for a report) with your answer."
)
SUBMIT_REMINDER_WITH_EDIT = (
    "Finish by calling submit_answer (or submit_report for a new report, "
    "edit_report to change the open one) with your answer."
)
SLOTS_IN_RUN_SQL_ERROR = (
    "Period slots such as {{period_start}} are only for submit_report and "
    "edit_report. Explore with real dates."
)
BREAKDOWN_WITHOUT_SLOT_ERROR = (
    "declares `breakdown` but its SQL has no {{breakdown}} slot. Write it where "
    "the column goes, or leave `breakdown` out."
)
REPORT_NOT_AVAILABLE_ERROR = "Reports cannot be built in this conversation."
QUERY_BUDGET_ERROR = (
    "Query budget used. Submit your answer now with the results you have."
)
FAILED_TURN_MESSAGE = "I couldn't finish this answer. Please try again."
REPORT_BATCH_FAILED_MESSAGE = (
    "The requested report addition failed. No report views were added. "
    "Please retry the Add to report action."
)
# The model provider refused the request (a non-retryable 4xx): trying again
# cannot help, and the cause is EtchBI's model setup, not the question.
MODEL_REJECTED_TURN_MESSAGE = (
    "The AI model refused this request, so trying again won't help. "
    "An admin needs to check EtchBI's model settings."
)
# The model never answered (timeout, 5xx, rate limit) after the client's retries.
MODEL_UNAVAILABLE_TURN_MESSAGE = (
    "The AI model didn't respond. Please try again in a moment."
)
TYPED_VALUES_ERROR = (
    "The submitted query does not read the dataset table, so its chart would show "
    "typed-in values that never refresh. Submit the query whose result your "
    "answer rests on (it may be one you already ran)."
)
#: The visual with this id is the answer visual: the result the answer rests on.
ANSWER_VISUAL_ID = "answer"
ANSWER_NOT_SAVED = (
    "The answer was not saved. Fix these and call submit_answer again with the "
    "whole answer:\n"
)
ANSWER_VISUAL_REQUIRED_ERROR = (
    "your queries read the table and returned rows, so the answer needs its "
    "answer visual: a visual with id `answer`, placed with [[visual:answer]] "
    "right after the finding. Its query is the result the answer rests on (it "
    "may be one you already ran)."
)
VISUAL_NOT_PLACED = (
    "it is never placed in the markdown. Put [[visual:{id}]] on a line of its "
    "own where it belongs, or leave the visual out."
)
PLACEMENT_WITHOUT_VISUAL = (
    "[[visual:{id}]] is placed in the markdown but no visual has that id. Add "
    "the visual, or remove the placement."
)
DUPLICATE_VISUAL_ID = "its id is used by more than one visual. Give each its own id."
VISUAL_PLACED_TWICE = (
    "it is placed more than once. Place each visual once, with [[visual:{id}]]."
)
VISUAL_NO_ROWS = (
    "its query returned no rows, so there is nothing to draw. Fix the SQL, or "
    "leave the visual out."
)
CHART_COLUMN_ERROR = (
    "its chart names {columns}, which its query does not return; it returns "
    "{available}. Name columns exactly as the query returns them."
)
UNSEEN_VISUAL_ERROR = (
    "you had not seen its query's result, so the text was not written from it. "
    "Its rows: {rows}. Write the text from these rows."
)
NO_REPORT_TO_EDIT_ERROR = "There is no report yet; build one with submit_report."
FILTER_SUM_ERROR = (
    "In `{expr}`, a FILTER applies only to the aggregate right before it, so the "
    "other terms of this sum read every row the WHERE allows. Put the same FILTER "
    "on every term, or move the condition into WHERE."
)
FILTER_RATIO_ERROR = (
    "In `{expr}`, the FILTER applies only to the denominator, so the numerator "
    "reads every row the WHERE allows. Put the same FILTER on the numerator, or "
    "move the condition into WHERE."
)
UNSEEN_VIEW_ERROR = (
    "you had not seen its query's result, so its Reading was not written from "
    "it. Its rows: {rows}. Write the Reading from these rows."
)
TYPED_PERIOD_ERROR = (
    "its SQL types the report's own dates ({dates}) instead of the period slots "
    "{{{{period_start}}}}, {{{{period_end}}}}, {{{{previous_start}}}} and "
    "{{{{previous_end}}}}, so it would not follow the Period control. Write "
    "those dates with the slots; a view that must not follow the period uses "
    "its own dates."
)
UNSEEN_EDIT_ERROR = (
    "The report was not changed. You had not read its views for the period you "
    "set ({start} to {end}, end exclusive), so your message was not written from "
    "them. Their rows:\n{views}\nWrite the message from these rows and call "
    "edit_report again with the same changes."
)
#: How much of a rejected call's arguments the trace keeps.
TOOL_ERROR_INPUT_LIMIT = 8_192
TOOL_ERROR_INPUT_CUT = " …(cut)"

TurnState = Literal["complete", "incomplete"]

RUN_SQL_TOOL: dict[str, Any] = {
    "toolSpec": {
        "name": "run_sql",
        "description": (
            "Run a read-only SQL query against the customer dataset. "
            "When you will quote a number from the result, name its format in "
            "`formats` and quote the matching `(display)` value as given, or the "
            "`(exact)` value when the exact amount of money matters; when a word "
            "in your sentence already says the direction (rose, fell, up, down), "
            "leave out the value's leading + or -. "
            "Never convert a fraction to a percentage or round it yourself. "
            "Compute changes ((cur - prev) / prev) and differences of rates in SQL "
            "and declare them `change` / `points`; never divide or subtract in "
            "your head. Formats: percent (a 0-1 rate), change (a fractional "
            "change), points (a difference of two rates), currency, count, number. "
            "A grouped result that lists every group carries a `<column> (share of "
            "total)` string on each row; quote it for a group's share. For a share "
            "in a query with LIMIT or HAVING, compute `x::numeric / SUM(x) OVER ()` "
            "in SQL (the window sees every group before the limit) and declare it "
            "`percent`; the result's totals then hold the returned groups' "
            "combined share, so quote that for the top ones together. Compute "
            "differences (`cur - prev`) in SQL too and declare "
            "them `currency` or `count`; never subtract or divide in your head."
        ),
        "inputSchema": {
            "json": {
                "type": "object",
                "properties": {
                    "sql": {
                        "type": "string",
                        "description": "The PostgreSQL query to execute.",
                    },
                    "purpose": {
                        "type": "string",
                        "description": "Brief explanation of the query's purpose.",
                    },
                    "formats": {
                        "type": "object",
                        "description": (
                            "What each result column you will quote is, by column "
                            'name: {"s2d": "percent", "revenue": "currency"}. Each '
                            "row then carries a `<column> (display)` string, and "
                            "money of 1,000 or more also a `<column> (exact)` one."
                        ),
                        "additionalProperties": {
                            "type": "string",
                            "enum": list(FORMATS),
                        },
                    },
                },
                "required": ["sql", "purpose"],
            }
        },
    }
}

_CHART_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "type": {
            "type": "string",
            "enum": ["number", "line", "bar", "table"],
        },
        "x": {"type": "string"},
        "y": {"type": "array", "items": {"type": "string"}},
        "compare": {
            "anyOf": [
                {"type": "string"},
                {"type": "array", "items": {"type": ["string", "null"]}},
            ],
            "description": (
                "A column, or for a row of cards a list with one entry per `y` "
                '(`""` for a card with none).'
            ),
        },
        "detail": {"type": "string"},
        "series": {
            "type": "string",
            "description": (
                "line only: a column whose values each get their own line, for rows "
                "with one row per x and group (for example date, region, ftd). Up to "
                "5 lines are drawn, the largest first."
            ),
        },
        "labels": {
            "type": "array",
            "items": {"type": ["string", "null"]},
            "description": (
                "Optionally names each `y` as the reader should see it, one entry "
                'per `y` (`""` keeps the column\'s name): `First-time deposits`.'
            ),
        },
        "y_format": {
            "type": "string",
            "enum": ["number", "currency", "percent", "points"],
        },
        "detail_format": {
            "type": "string",
            "enum": ["number", "currency", "percent", "points"],
        },
        "detail_sign": {
            "type": "boolean",
            "description": (
                "True when the detail column is a change, so positive values "
                "read with a `+`."
            ),
        },
        "compare_label": {
            "type": "string",
            "description": (
                "What the comparison is, in a word or two: `July`, `last year`, "
                "`the 7-day average`. Text, not a column."
            ),
        },
        "note": {
            "type": "string",
            "description": (
                "Optional static text under the chart. Explain the definition "
                "or scope. Values and rankings can change when the query reruns."
            ),
        },
    },
}

#: The chart request, for the control arm's direct setup to offer the same.
CHART_SCHEMA = _CHART_SCHEMA

ANSWER_VISUAL_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "id": {
            "type": "string",
            "description": (
                "Short lowercase word, no digits, matching a [[visual:<id>]] in "
                "the markdown. `answer` for the answer visual."
            ),
        },
        "title": {
            "type": "string",
            "description": "What the visual measures, short.",
        },
        "sql": {
            "type": "string",
            "description": "The query the visual shows; it runs as written.",
        },
        "chart": _CHART_SCHEMA,
    },
    "required": ["id", "sql"],
}

#: How to write visuals, for the product's `submit_answer` and the control arm's
#: direct setup alike (`evaluation/arms/control_arm.py`), so both are offered the
#: same thing. Names no tool field for the markdown: the control arm's differs.
VISUALS_GUIDE = """To place a visual, put `[[visual:<id>]]` on a line of its own in \
your markdown, right after the sentence it supports, and describe it in \
`visuals` with the same id. Place every visual exactly once. Ids are short \
lowercase words with no digits ("trend", "by-site"). The visual with the id \
`answer` is the answer visual: the result your answer rests on, placed right \
after the finding. After every analytical explanation, immediately place a \
visual showing its evidence, even when the explanation is short or contains \
only a few numbers. Choose the relevant data, cut and chart for that point; \
there is no fixed metric list, chart type or number of explanation visuals. \
One visual can support connected claims when it shows evidence for all of them. \
The reader must not need to ask again to see the numbers behind your explanation. \
Scope notes and clarification questions are not analytical explanations; do not \
invent evidence when no rows match.
Each visual is a query and a chart request. EtchBI runs the query as written \
(it may be one you already ran) and draws the chart from its full result, so \
the query must return exactly what the chart shows. The chart request is \
{"type": "number" | "line" | "bar" | "table", "x": "column", \
"y": ["column", ...], "compare": "column", "detail": "column"}, naming columns \
exactly as the query returns them:
- number: a one-row result; y is the value column, and compare optionally names \
a column holding the value it is compared with, on the same row. With several y \
columns it is a row of cards, one per column; the first is the headline card. \
For a row of cards, compare may be a list with one entry per y ("" for a card \
with none), so each card is compared with its own column.
- line: x is the date or time column (or labels in a set order, such as "Days \
1-7", "Days 8-14", each appearing once) and y one or more measure columns, one \
line each.
- bar: x is the category column and y one or more measure columns (grouped bars \
when several). Bars are drawn in the result's order.
- On line and bar with one measure, compare optionally names a column holding \
the same measure for the period compared with, drawn as a reference line on a \
line and as a lighter bar under each bar.
- bar: detail optionally names a column shown after each bar's value, such as \
its change or its count (one measure only); a share bar can carry its count as \
detail.
- y_format and detail_format optionally say how the numbers read: percent for a \
share or a relative change (0.229 reads 22.9%), points for a difference between \
two rates (0.078 reads 7.8 pts), currency, number; without them EtchBI infers it \
from the result. Say currency when the values are money; the column names may not \
show it.
- detail_sign: true when the detail column is a change, so positive values read \
with a '+'.
- labels optionally names each y as the reader should see it, one entry per y \
("First-time deposits"; "" keeps the column's name): it is a card's name, a \
line's name and a bar's measure name. It is text, not a column.
- compare_label optionally says what the comparison is, in a word or two \
(`July`, `last year`, `the 7-day average`); EtchBI shows it next to the \
compared value. It is text, not a column.
- note optionally explains scope or method ("Share of all eligible signups"). \
It stays fixed on refresh. Put changing amounts, rates and group names in \
the chart's query results and bind the chart to those columns.
- When the explanation rests on several metrics moving in different directions \
(sessions up, signups down), a bar of their changes shows it at a glance.
- table: the whole result.
If you leave `chart` out, EtchBI chooses a chart from the shape of the result. \
A chart that names a column the query does not return is sent back to you.
Give each visual a short `title` saying what it measures, like a report view's \
title ("Revenue · August 2026"); it must read right on its own if the visual is \
kept."""

SUBMIT_ANSWER_TOOL: dict[str, Any] = {
    "toolSpec": {
        "name": "submit_answer",
        "description": (
            "Finish the turn by submitting your Answer. `markdown` is shown to the "
            "user exactly as you write it, with each visual drawn where you place "
            "it. The answer visual (id `answer`) is required whenever the answer "
            "has data. Leave `visuals` out when the answer needs no data, such as "
            "a clarifying question or a search that matched nothing. "
            "`follow_ups` are up to three short questions the user may want to "
            "ask next.\n" + VISUALS_GUIDE
        ),
        "inputSchema": {
            "json": {
                "type": "object",
                "properties": {
                    "markdown": {
                        "type": "string",
                        "description": "Your answer, in markdown.",
                    },
                    "visuals": {
                        "type": "array",
                        "items": ANSWER_VISUAL_SCHEMA,
                        "description": (
                            "The visuals placed in the markdown, each a query "
                            "and a chart request."
                        ),
                    },
                    "follow_ups": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Up to three short follow-up questions.",
                    },
                },
                "required": ["markdown"],
            }
        },
    }
}

_BREAKDOWN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "description": (
        "Only when the user asks to switch the view between columns: the "
        "columns the reader can group by, and the one shown first."
    ),
    "properties": {
        "options": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "column": {"type": "string"},
                    "label": {"type": "string"},
                },
                "required": ["column"],
            },
        },
        "default": {"type": "string"},
    },
    "required": ["options", "default"],
}

_PRESETS = ", ".join(preset.value for preset in DatePreset)

SUBMIT_REPORT_TOOL: dict[str, Any] = {
    "toolSpec": {
        "name": "submit_report",
        "description": (
            "Finish the turn by building a REPORT: several related views the user "
            "can keep, change the period of and share, built here from what you "
            "explored. Use it when the user asks for a report, overview or "
            "dashboard of several views; use submit_answer for one question. "
            "`markdown` is the chat message, shown exactly as you write it: what "
            "the report shows and its headline finding. `views` is every view of "
            "the report, in the order to show them. Each view has a `title` (a "
            "short headline in sentence case), its own `sql`, a `reading` (one or "
            "two sentences with the finding and its context, like the first "
            "paragraph of an answer) and an optional `chart` suggestion, written "
            "exactly as for submit_answer. "
            "Write each view's `sql` with the period slots {{period_start}}, "
            "{{period_end}}, {{previous_start}} and {{previous_end}}. They are "
            "date values: write them WITHOUT quotes, for example "
            "`order_date >= {{period_start}} AND order_date < {{period_end}}`. "
            "`end` is exclusive: it is the first day after the period. EtchBI "
            "fills them for the selected period, so the report's period can be "
            "changed later without asking you again. A view usually compares "
            "the selected period with the previous one "
            "({{previous_start}}/{{previous_end}}), as one row per period or as "
            "side-by-side columns, because a number needs context; when the "
            "user asks for no comparison, leave it out and give the context "
            "another way or not at all. Nothing in the report requires a "
            "comparison. A view that must not follow the period "
            "(for example all-time top operators) leaves the slots out; it is "
            "then shown as not filtered by period. Never type the report's own "
            "dates in place of the slots: such a view is sent back. A view "
            "about part of the "
            "period derives its dates from the slots, so it still follows the "
            "Period control: the last month of the period is "
            "`date >= {{period_end}} - INTERVAL '1 month' AND date < "
            "{{period_end}}`. "
            "`period` is the period the user asked for: a fixed period with "
            'half-open ISO dates for a named period, {"kind": "fixed", '
            '"start": "2026-08-01", "end": "2026-09-01"} for August 2026; or a '
            'preset for relative wording ("last month", "month to date", '
            '"last 30 days"), {"kind": "preset", "preset": "last_month"}. '
            f"Presets: {_PRESETS}. "
            "Only when the user asks to switch a view between columns (for "
            "example, a table the reader can group by region or by operator), "
            "give that view `breakdown`: its `options` (2 to 8 real columns of "
            "the table, each with a short `label` if useful) and its `default`, "
            "one of them. Write {{breakdown}} in its SQL where the column goes, "
            "without quotes and without an alias, for example "
            "`SELECT {{breakdown}}, SUM(ftd) AS ftd ... GROUP BY {{breakdown}}`. "
            "For a trend, use one row per date and column, with the chart "
            '`{"type": "line", "x": "date", "y": ["ftd"], '
            '"series": "<the default column>"}`; a chart\'s columns name the '
            "default column. Never add `breakdown` on your own. "
            "Each view's SQL must read the dataset table and must run as "
            "written once its slots are filled. Slots work only here: use real "
            "dates with run_sql. If something is wrong, the result lists the "
            "problem for each view by number and title; fix it and submit the "
            "whole report again. To change a report that is already open, use "
            "edit_report instead; submit_report replaces every view. To put an "
            "earlier Answer in a new report, rewrite its SQL with the slots the "
            "same way."
        ),
        "inputSchema": {
            "json": {
                "type": "object",
                "properties": {
                    "title": {
                        "type": "string",
                        "description": (
                            "A short name for the report, in sentence case "
                            '(for example "August performance vs July").'
                        ),
                    },
                    "markdown": {
                        "type": "string",
                        "description": "Your message about the report, in markdown.",
                    },
                    "period": {
                        "type": "object",
                        "description": "The report's default period.",
                        "properties": {
                            "kind": {"type": "string", "enum": ["fixed", "preset"]},
                            "start": {
                                "type": "string",
                                "description": "fixed: first day, YYYY-MM-DD.",
                            },
                            "end": {
                                "type": "string",
                                "description": (
                                    "fixed: first day AFTER the period, YYYY-MM-DD."
                                ),
                            },
                            "preset": {
                                "type": "string",
                                "enum": [preset.value for preset in DatePreset],
                                "description": "preset: the relative period.",
                            },
                        },
                        "required": ["kind"],
                    },
                    "views": {
                        "type": "array",
                        "description": "Every view of the report, in display order.",
                        "items": {
                            "type": "object",
                            "properties": {
                                "title": {"type": "string"},
                                "source_id": {
                                    "type": "string",
                                    "description": (
                                        "Source id for a requested Answer view."
                                    ),
                                },
                                "sql": {
                                    "type": "string",
                                    "description": "The view's SQL, with period slots.",
                                },
                                "reading": {"type": "string"},
                                "chart": _CHART_SCHEMA,
                                "breakdown": _BREAKDOWN_SCHEMA,
                            },
                            "required": ["title", "sql", "reading"],
                        },
                    },
                },
                "required": ["markdown", "period", "views"],
            }
        },
    }
}

EDIT_REPORT_TOOL: dict[str, Any] = {
    "toolSpec": {
        "name": "edit_report",
        "description": (
            "Finish the turn by CHANGING the report that is open (listed under "
            "Working surface, each view with its id). Name only the views that "
            "change: views you do not name are kept exactly as they are, not "
            "re-run and not reworded. Use submit_report only to build a new "
            "report from scratch; it replaces every view. "
            "`markdown` is the chat message, shown exactly as you write it: what "
            "changed. `changes` is the list of changes. "
            "`add` puts a new view at the end of the report. It needs `title`, "
            "`sql` and `reading`, plus an optional `chart`, written exactly as "
            "for submit_report, with the period slots {{period_start}}, "
            "{{period_end}}, {{previous_start}} and {{previous_end}} (date "
            "values, written WITHOUT quotes; `end` is exclusive). "
            "`update` changes the view `view_id`. Give only the fields that "
            "change. If you change `sql`, also give a new `reading` for it. A "
            "title the user renamed by hand is kept. "
            "`remove` takes the view `view_id` off the report. "
            "Only when the user asks to switch a view between columns, `add` "
            "or `update` it with a `breakdown` (its `options` and `default`) "
            "and write {{breakdown}} in its SQL where the column goes, as in "
            "submit_report. "
            "`period` changes the report's default period, for example "
            '"show it for July 2026", with the same shape as in submit_report. '
            "The views' SQL follows the Period control already, so a period "
            "change needs no view changes. Write the message about a new period "
            "from the views' rows for it: if you have not read them, the result "
            "gives them to you and nothing changes yet; write the message from "
            "them and call edit_report again. "
            "`title` renames the report; give it only when the user asks to "
            "rename the report. "
            "To add an Answer from the conversation (or the Answer the request "
            "refers to), rewrite its SQL with the period slots so it follows "
            "the Period control, and compare with the previous period unless "
            "the user asked for no comparison. Keep "
            "what it measures, its filters and its grain. If it is not about a "
            "period (for example all-time totals), add its SQL unchanged; never "
            "keep the report's own dates typed in. Its "
            "`reading` is the Answer's first paragraph. "
            "Each new or changed SQL must read the dataset table and must run "
            "once its slots are filled for the report's period. Slots work "
            "only here: use real dates with run_sql. If something is wrong, the "
            "result lists the problem for each change by number; fix it and "
            "call edit_report again with all the changes."
        ),
        "inputSchema": {
            "json": {
                "type": "object",
                "properties": {
                    "markdown": {
                        "type": "string",
                        "description": "Your message about what changed, in markdown.",
                    },
                    "title": {
                        "type": "string",
                        "description": (
                            "A new title for the report, only when the user asks "
                            "to rename the report."
                        ),
                    },
                    "period": {
                        "type": "object",
                        "description": "A new default period for the report.",
                        "properties": {
                            "kind": {"type": "string", "enum": ["fixed", "preset"]},
                            "start": {
                                "type": "string",
                                "description": "fixed: first day, YYYY-MM-DD.",
                            },
                            "end": {
                                "type": "string",
                                "description": (
                                    "fixed: first day AFTER the period, YYYY-MM-DD."
                                ),
                            },
                            "preset": {
                                "type": "string",
                                "enum": [preset.value for preset in DatePreset],
                                "description": "preset: the relative period.",
                            },
                        },
                        "required": ["kind"],
                    },
                    "changes": {
                        "type": "array",
                        "description": "The views to add, update or remove.",
                        "items": {
                            "type": "object",
                            "properties": {
                                "action": {
                                    "type": "string",
                                    "enum": ["add", "update", "remove"],
                                },
                                "view_id": {
                                    "type": "string",
                                    "description": (
                                        "update, remove: the view's id from the "
                                        "Working surface."
                                    ),
                                },
                                "title": {"type": "string"},
                                "source_id": {
                                    "type": "string",
                                    "description": (
                                        "Source id for a requested Answer view."
                                    ),
                                },
                                "sql": {
                                    "type": "string",
                                    "description": "The view's SQL, with period slots.",
                                },
                                "reading": {"type": "string"},
                                "chart": _CHART_SCHEMA,
                                "breakdown": _BREAKDOWN_SCHEMA,
                            },
                            "required": ["action"],
                        },
                    },
                },
                "required": ["markdown"],
            }
        },
    }
}

ANSWER_TOOLS: tuple[dict[str, Any], ...] = (
    RUN_SQL_TOOL,
    SUBMIT_ANSWER_TOOL,
    SUBMIT_REPORT_TOOL,
)


@dataclass(frozen=True, slots=True)
class PublishedReport:
    """What the report publisher tells the loop about the report it wrote."""

    operation_id: uuid.UUID | None
    summary: str
    undoable: bool = True


#: Writes the accepted views onto the conversation's report (`reports.build`).
ReportPublisher = Callable[
    [FixedPeriod | PresetPeriod, PeriodWindow, list[ViewToPublish], str | None],
    Awaitable[PublishedReport],
]


class ReportEditor(Protocol):
    """The open report as `edit_report` sees it; the loop never touches the database."""

    def views(self) -> Mapping[str, EditableView]:
        """The report's views by id, in layout order."""
        ...

    def current_period(self) -> FixedPeriod | PresetPeriod | None:
        """The report's default period (its Period control), if it has one."""
        ...

    async def apply(self, edit: ReportEditToApply) -> PublishedReport:
        """Write the accepted edit onto the report, checking access first."""
        ...


@dataclass(frozen=True, slots=True)
class AnswerTurnResult:
    """What the route persists for the assistant turn."""

    content: str
    sql_runs: list[dict[str, object]]
    widget_spec: dict[str, object] | None
    follow_ups: list[dict[str, object]]
    thinking_trace: list[dict[str, object]]
    state: TurnState
    terminal_reason: str
    #: The answer's visuals in order, each with its own `widget_spec` and
    #: `query_id`; `widget_spec` above is the answer visual's copy.
    visuals: list[dict[str, object]] = field(default_factory=list)
    #: Exact persisted Dashboard operations emitted by this turn.
    operation_ids: list[uuid.UUID] = field(default_factory=list)


class AnswerLoop:
    def __init__(
        self,
        *,
        workspace_id: uuid.UUID,
        connection_id: uuid.UUID,
        dataset_id: uuid.UUID | None,
        conversation_id: uuid.UUID,
        client: SupportsInsightInvoke,
        customer_pool: SupportsQueryExecutor,
        event_sink: EventSink,
        compiled_context: CompiledContext,
        reasoning: bool = False,
        canvas_tool_specs: Sequence[dict[str, Any]] = (),
        canvas_tool_handler: SupportsCanvasTool | None = None,
        relation: tuple[str | None, str] | None = None,
        dialect: Dialect = Dialect.POSTGRESQL,
        period_anchor: date | None = None,
        report_publisher: ReportPublisher | None = None,
        report_editor: ReportEditor | None = None,
        max_model_calls: int = MAX_MODEL_CALLS,
        model_retry_base_delay_seconds: float = 1.0,
        turn_deadline_seconds: float | None = None,
        report_source_ids: Sequence[str] = (),
        report_operation_required: bool = False,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._workspace_id = workspace_id
        self._connection_id = connection_id
        self._dataset_id = dataset_id
        self._conversation_id = conversation_id
        self._client = client
        self._pool = customer_pool
        self._event_sink = event_sink
        self._context = compiled_context
        self._query_cap = MAX_QUERIES_WITH_REASONING if reasoning else MAX_QUERIES
        self._max_model_calls = max_model_calls
        # The turn's wall-clock budget (AV-10), measured on `clock` from the
        # start of `run`.
        self._turn_deadline = float(
            turn_deadline_seconds
            if turn_deadline_seconds is not None
            else get_settings().etchbi_answer_turn_deadline_seconds
        )
        self._clock = clock
        self._retry_base_delay = model_retry_base_delay_seconds
        self._canvas_tool_names = frozenset(
            str(spec.get("toolSpec", {}).get("name", "")) for spec in canvas_tool_specs
        ) - {""}
        self._canvas_handler = canvas_tool_handler
        # (schema, table) the submitted SQL must read; None skips the check.
        self._relation = relation
        self._dialect = dialect
        # The Dataset's latest data date, which relative periods resolve on.
        self._period_anchor = period_anchor
        self._report_publisher = report_publisher
        self._report_editor = report_editor
        self._report_source_ids = tuple(report_source_ids)
        self._report_operation_required = report_operation_required or bool(
            self._report_source_ids
        )
        self._set_tools(
            self._tool_config(
                canvas_tool_specs,
                editing=report_editor is not None,
                dialect=dialect,
                batch_sources=bool(self._report_source_ids),
            )
        )

        self._timeline_seq = 0
        self._last_trace_seq: int | None = None

    # -- tools ---------------------------------------------------------------

    @staticmethod
    def _tool_config(
        canvas_tool_specs: Sequence[dict[str, Any]],
        *,
        dialect: Dialect = Dialect.POSTGRESQL,
        editing: bool = False,
        batch_sources: bool = False,
    ) -> dict[str, Any]:
        """Memory tools first, then the answer tools (with `edit_report` when a
        report is open), then undo.

        So a preference-only turn is not answered as SQL and an open report does
        not crowd out a question.
        """
        answer_tools = copy.deepcopy(
            [*ANSWER_TOOLS, *([EDIT_REPORT_TOOL] if editing else [])]
        )
        # Only modify this turn's copy. Other workspaces may use different engines.
        dialect.adapter.instructions.describe_tools(answer_tools)
        if batch_sources:
            for spec in answer_tools:
                tool_spec = spec.get("toolSpec", {})
                name = tool_spec.get("name")
                schema = tool_spec.get("inputSchema", {}).get("json", {})
                list_key = "views" if name == "submit_report" else "changes"
                if name in {"submit_report", "edit_report"}:
                    item_schema = (
                        schema.get("properties", {}).get(list_key, {}).get("items", {})
                    )
                    required = item_schema.setdefault("required", [])
                    if "source_id" not in required:
                        required.append("source_id")
        if not canvas_tool_specs:
            return {"tools": answer_tools}
        from backend.canvas_edit.tools import CANVAS_EDIT_TOOL_NAMES

        leading: list[dict[str, Any]] = []
        trailing: list[dict[str, Any]] = []
        for spec in canvas_tool_specs:
            name = str(spec.get("toolSpec", {}).get("name", ""))
            (trailing if name in CANVAS_EDIT_TOOL_NAMES else leading).append(spec)
        return {"tools": [*leading, *answer_tools, *trailing]}

    def _set_tools(self, tool_config: dict[str, Any]) -> None:
        setter = getattr(self._client, "set_tool_config", None)
        if callable(setter):
            setter(tool_config)

    # -- the turn ------------------------------------------------------------

    async def run(
        self, question: str, *, purpose: str = ANSWER_QUESTION
    ) -> AnswerTurnResult:
        del question  # already the last message of the compiled context
        self._timeline_seq = 0
        self._last_trace_seq = None
        # Rows the model has read back (as values, so a view whose SQL is
        # written with slots matches the same numbers it explored), and the
        # results returned in this response, which count once the model reads
        # them. A result is seen when each of its rows is covered by a row the
        # model read (see `_SeenRows`), not only when it is the same shape.
        self._seen_results = _SeenRows()
        self._returned_results: list[_ResultRows] = []
        sql_runs: list[dict[str, object]] = []
        trace: list[dict[str, object]] = []
        # Server-authored receipts from non-terminal report tools (a remembered
        # preference). They precede the model's own words, as they did before.
        receipts: list[str] = []
        messages = list(self._context.messages)
        system = self._context.system
        queries_used = 0
        model_calls = 0
        reminded = False
        fallback_text = ""
        turn_started = self._clock()

        try:
            while True:
                if model_calls >= self._max_model_calls:
                    return await self._give_up(
                        receipts, sql_runs, trace, "model_call_cap"
                    )
                elapsed = self._clock() - turn_started
                if elapsed >= self._turn_deadline:
                    logger.warning(
                        "Answer turn passed its time budget",
                        extra={
                            "conversation_id": str(self._conversation_id),
                            "workspace_id": str(self._workspace_id),
                            "elapsed_seconds": round(elapsed, 1),
                            "budget_seconds": self._turn_deadline,
                        },
                    )
                    await self._record_trace(
                        trace,
                        f"This took longer than {self._turn_deadline:g} seconds, "
                        "so I stopped.",
                    )
                    return await self._give_up(
                        receipts, sql_runs, trace, "turn_deadline"
                    )
                response = await self._invoke(
                    system=system,
                    messages=messages,
                    purpose=purpose,
                )
                model_calls += 1

                text = response.text.strip() if response.text else ""
                submits = any(
                    _resolved_tool_name(call)
                    in {"submit_answer", "submit_report", "edit_report"}
                    for call in response.tool_calls
                )
                assistant_blocks: list[dict[str, Any]] = []
                if response.text and text:
                    assistant_blocks.append({"text": response.text})
                for call in response.tool_calls:
                    assistant_blocks.append(
                        {
                            "toolUse": {
                                "toolUseId": call.tool_use_id,
                                "name": call.name,
                                "input": call.input,
                            }
                        }
                    )
                if assistant_blocks:
                    messages.append({"role": "assistant", "content": assistant_blocks})
                # The model's words are recorded as one entry, only now that the
                # response is complete. A response that submitted is writing the
                # Answer (the submit carries it), and the text of a final
                # response with no tool call is published as the Answer itself.
                if text and not submits and (response.tool_calls or not reminded):
                    await self._record_trace(trace, response.text)

                if not response.tool_calls:
                    # Neither a tool call nor a submit. One mechanical reminder,
                    # then the text itself becomes the Answer.
                    if text:
                        fallback_text = text
                    if not reminded:
                        reminded = True
                        if not assistant_blocks:
                            # Providers need the roles to alternate.
                            messages.append(
                                {
                                    "role": "assistant",
                                    "content": [{"text": "(no response)"}],
                                }
                            )
                        reminder = (
                            SUBMIT_REMINDER_WITH_EDIT
                            if self._report_editor is not None
                            else SUBMIT_REMINDER
                        )
                        messages.append(
                            {"role": "user", "content": [{"text": reminder}]}
                        )
                        continue
                    if fallback_text:
                        return await self._publish(
                            [*receipts, fallback_text],
                            sql_runs,
                            None,
                            [],
                            trace,
                            "complete",
                            "end_turn",
                        )
                    return await self._give_up(receipts, sql_runs, trace, "no_answer")

                tool_results: list[dict[str, Any]] = []
                canvas_ends = False
                canvas_follow_ups: list[dict[str, object]] = []
                canvas_operation_ids: list[uuid.UUID] = []
                submitted: dict[str, Any] | None = None
                for call in response.tool_calls:
                    name = _resolved_tool_name(call)
                    if name in self._canvas_tool_names and self._canvas_handler:
                        outcome = await self._canvas_handler(
                            name, dict(call.input or {})
                        )
                        if outcome.operation_id is not None:
                            canvas_operation_ids.append(outcome.operation_id)
                        await self._stamp_canvas_outcome(response, call, outcome)
                        if outcome.markdown:
                            receipts.append(outcome.markdown)
                            if outcome.terminal:
                                await self._emit(
                                    TypedSSEEvent(
                                        event=SSEEvent.PROSE_CHUNK,
                                        payload=ProseChunk(markdown=outcome.markdown),
                                    )
                                )
                        tool_results.append(
                            _tool_result(call.tool_use_id, outcome.result)
                        )
                        if outcome.terminal:
                            canvas_ends = True
                            if outcome.follow_ups:
                                canvas_follow_ups = [
                                    dict(item) for item in outcome.follow_ups
                                ]
                        continue
                    if name == "run_sql":
                        if slots_in(_clean_sql(call.input.get("sql"))):
                            tool_results.append(
                                self._refuse(trace, call, SLOTS_IN_RUN_SQL_ERROR)
                            )
                            continue
                        if queries_used >= self._query_cap:
                            tool_results.append(
                                self._refuse(trace, call, QUERY_BUDGET_ERROR)
                            )
                            continue
                        formats = call.input.get("formats")
                        bad_formats = format_error(formats)
                        if bad_formats is not None:
                            # Mechanical, like a failing query: nothing is run.
                            tool_results.append(self._refuse(trace, call, bad_formats))
                            continue
                        queries_used += 1
                        run = await self._run_sql(
                            _clean_sql(call.input.get("sql")),
                            str(call.input.get("purpose") or "answer_question"),
                            sql_runs,
                            formats=formats,
                        )
                        if "tool_error" not in run:
                            self._returned_results.append(_result_rows(run))
                        tool_results.append(
                            _tool_result(
                                call.tool_use_id,
                                _model_payload(run, dialect=self._dialect),
                            )
                        )
                        continue
                    if name == "submit_answer":
                        if self._report_operation_required:
                            tool_results.append(
                                self._refuse(
                                    trace,
                                    call,
                                    "This request requires adding every requested "
                                    "source "
                                    "to the Report. Repair failed queries and call "
                                    "submit_report or edit_report; do not finish with "
                                    "submit_answer.",
                                )
                            )
                            continue
                        rejection = await self._accept_submit(call.input, sql_runs)
                        if isinstance(rejection, str):
                            tool_results.append(self._refuse(trace, call, rejection))
                            continue
                        submitted = rejection
                        continue
                    if name == "submit_report":
                        report = await self._accept_report(call.input, sql_runs)
                        if isinstance(report, str):
                            tool_results.append(self._refuse(trace, call, report))
                            continue
                        submitted = report
                        continue
                    if name == "edit_report":
                        edit = await self._accept_edit(call.input, sql_runs)
                        if isinstance(edit, str):
                            tool_results.append(self._refuse(trace, call, edit))
                            continue
                        submitted = edit
                        continue
                    tool_results.append(
                        self._refuse(trace, call, f"Unsupported tool: {call.name}")
                    )

                # A report tool that ends the turn outranks a submit in the same
                # response: its server-authored text is the whole content.
                if canvas_ends:
                    return await self._publish_canvas(
                        receipts,
                        sql_runs,
                        canvas_follow_ups,
                        trace,
                        operation_ids=canvas_operation_ids,
                    )
                if submitted is not None:
                    return await self._publish_submitted(
                        submitted, receipts, sql_runs, trace
                    )
                messages.append({"role": "user", "content": tool_results})
                # The model reads these results before its next response.
                for returned in self._returned_results:
                    self._seen_results.add(returned)
                self._returned_results.clear()
        except asyncio.CancelledError:
            # Python 3.11+ re-raises CancelledError on the next await unless
            # uncancelled; the route still has to persist what the turn did.
            task = asyncio.current_task()
            if task is not None:
                task.uncancel()
            return AnswerTurnResult(
                content="\n\n".join(
                    [
                        *receipts,
                        REPORT_BATCH_FAILED_MESSAGE
                        if self._report_operation_required
                        else FAILED_TURN_MESSAGE,
                    ]
                ),
                sql_runs=sql_runs,
                widget_spec=None,
                follow_ups=[],
                thinking_trace=trace,
                state="incomplete",
                terminal_reason=(
                    "report_batch_failed"
                    if self._report_operation_required
                    else "cancelled"
                ),
            )
        except Exception as exc:
            logger.exception(
                "Answer turn failed",
                extra={
                    "conversation_id": str(self._conversation_id),
                    "workspace_id": str(self._workspace_id),
                },
            )
            message, reason = _model_failure(exc)
            if reason != "error":
                # The provider's own words, so "View trace" explains the failure.
                await self._record_trace(trace, f"The model call failed: {exc}"[:600])
            return await self._give_up(receipts, sql_runs, trace, reason, message)

    # -- model calls ---------------------------------------------------------

    async def _invoke(
        self,
        *,
        system: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        purpose: str,
    ) -> TurnResponse:
        """One model call, retrying only transient transport timeouts."""
        max_attempts = max(1, get_settings().etchbi_model_max_attempts)
        self._update_client_manifest(messages)
        for attempt in range(1, max_attempts + 1):
            try:
                return await self._client.invoke_turn(
                    system=system,
                    messages=messages,
                    purpose=purpose,
                    conversation_id=str(self._conversation_id),
                )
            except Exception as exc:
                if not _is_retryable_model_timeout(exc) or attempt >= max_attempts:
                    raise
                await self._emit(
                    TypedSSEEvent(
                        event=SSEEvent.THINKING_TRACE_ENTRY,
                        payload=ThinkingTraceEntry(
                            text="Still waiting on the model; retrying the same step."
                        ),
                    )
                )
                delay = self._retry_base_delay * (2 ** (attempt - 1))
                if delay > 0:
                    await asyncio.sleep(delay)
        raise RuntimeError("Answer model retry loop exited unexpectedly.")

    def _update_client_manifest(self, messages: list[dict[str, Any]]) -> None:
        """Record the tool-loop's size on the manifest each `llm_calls` row carries."""
        setter = getattr(self._client, "set_context_manifest", None)
        if not callable(setter):
            return
        tool_results = [
            block["toolResult"]
            for message in messages
            for block in message.get("content", [])
            if isinstance(block, dict) and isinstance(block.get("toolResult"), dict)
        ]
        sections = [
            (
                section_for_content(
                    name="tool_loop",
                    content=json.dumps(tool_results, sort_keys=True, default=str),
                    source_type="runtime",
                )
                if section.name == "tool_loop" and tool_results
                else section
            )
            for section in self._context.manifest.sections
        ]
        manifest = self._context.manifest.model_copy(update={"sections": sections})
        setter(manifest.model_dump(mode="json"), manifest.policy_version)

    # -- run_sql -------------------------------------------------------------

    async def _run_sql(
        self,
        sql: str,
        purpose: str,
        sql_runs: list[dict[str, object]],
        *,
        window: PeriodWindow | None = None,
        formats: Mapping[str, str] | None = None,
    ) -> dict[str, object]:
        """Run one query: events, the stored `sql_run`, and the rows for the model.

        `formats` are the column formats the model declared; they are kept on
        the run so the rows read back, now and in later turns, carry display
        strings.

        With `window`, `sql` is a report view's SQL written against period slots:
        it is filled and run through `run_view`, and the filled SQL is what the
        events and the stored run carry.
        """
        view_sql = sql
        sql = self._dialect.prepare(
            fill_slots(view_sql, window) if window is not None else view_sql
        )
        query_id = str(uuid.uuid4())
        timeline_seq = self._next_timeline_seq()
        trace_seq = self._last_trace_seq
        await self._emit(
            TypedSSEEvent(
                event=SSEEvent.QUERY_STARTED,
                payload=QueryStarted(query_id=query_id, sql=sql, purpose=purpose),
            )
        )
        started = time.monotonic()
        trap, ratio_trap = self._dialect.adapter.mixed_filters(sql)
        if trap is not None or ratio_trap is not None:
            # Mechanical, like a failing query: nothing is run, the model fixes
            # the SQL. A fact about the SQL (it reads rows the FILTER was meant
            # to exclude), not a judgment of the answer.
            message = (
                FILTER_SUM_ERROR.format(expr=trap)
                if trap is not None
                else FILTER_RATIO_ERROR.format(expr=ratio_trap)
            )
            await self._emit(
                TypedSSEEvent(
                    event=SSEEvent.QUERY_FAILED,
                    payload=QueryFailed(
                        query_id=query_id,
                        duration_ms=0,
                        error_code="FilterSumError",
                        message=message,
                    ),
                )
            )
            run: dict[str, object] = {
                "query_id": query_id,
                "timeline_seq": timeline_seq,
                "trace_timeline_seq": trace_seq,
                "sql": sql,
                "purpose": purpose,
                "row_count": 0,
                "duration_ms": 0,
                "result_sample": [],
                "error_code": "FilterSumError",
                "error": message,
                "tool_error": message,
            }
            sql_runs.append(run)
            return run
        try:
            if window is not None:
                ran = await run_view(
                    _SlotView(view_sql),
                    workspace_id=self._workspace_id,
                    connection_id=self._connection_id,
                    dataset_id=self._dataset_id,
                    pool=self._pool,
                    anchor=self._period_anchor,
                    purpose=purpose,
                    window=window,
                    conversation_id=self._conversation_id,
                    transform=self._dialect.prepare,
                    dialect=self._dialect,
                )
                result_rows: list[dict[str, object]] = ran.rows
            else:
                result = await self._pool.execute(
                    self._workspace_id,
                    self._connection_id,
                    sql,
                    purpose=purpose,
                    dataset_id=self._dataset_id,
                    conversation_id=self._conversation_id,
                )
                result_rows = list(result.rows)
        except EtchBIError as exc:
            duration_ms = int((time.monotonic() - started) * 1000)
            error_code = type(exc).__name__
            message = sql_failure_message(exc)
            logger.warning(
                "Answer SQL query failed",
                extra={
                    "conversation_id": str(self._conversation_id),
                    "workspace_id": str(self._workspace_id),
                    "query_id": query_id,
                    "error_code": error_code,
                },
            )
            await self._emit(
                TypedSSEEvent(
                    event=SSEEvent.QUERY_FAILED,
                    payload=QueryFailed(
                        query_id=query_id,
                        duration_ms=duration_ms,
                        error_code=error_code,
                        message=message,
                    ),
                )
            )
            run = {
                "query_id": query_id,
                "timeline_seq": timeline_seq,
                "trace_timeline_seq": trace_seq,
                "sql": sql,
                "purpose": purpose,
                "row_count": 0,
                "duration_ms": duration_ms,
                "result_sample": [],
                "error_code": error_code,
                "error": message,
                "tool_error": sql_tool_error(exc, dialect=self._dialect),
            }
            sql_runs.append(run)
            return run

        duration_ms = int((time.monotonic() - started) * 1000)
        rows = result_rows
        await self._emit(
            TypedSSEEvent(
                event=SSEEvent.QUERY_COMPLETED,
                payload=QueryCompleted(
                    query_id=query_id,
                    row_count=len(rows),
                    duration_ms=duration_ms,
                    result_sample=rows[:EVENT_SAMPLE_ROWS],
                ),
            )
        )
        run = {
            "query_id": query_id,
            "timeline_seq": timeline_seq,
            "trace_timeline_seq": trace_seq,
            "sql": sql,
            "purpose": purpose,
            "row_count": len(rows),
            "duration_ms": duration_ms,
            # Exactly the rows the model's `run_sql` result showed, so the trace
            # and the harness read what it saw.
            "result_sample": rows[:MODEL_ROW_CAP],
            "result_rows": rows,
        }
        inspected = self._dialect.inspection_sql(sql) if len(rows) > 1 else ""
        totals = column_totals(inspected, rows)
        if totals:
            # Over every row, not the capped ones the model sees.
            run["column_totals"] = totals
            # Which of them also carry each group's share, when this result lists
            # every group. A result over the row cap fails, so none is cut short.
            shares = share_columns(inspected, rows, totals)
            if shares:
                run["share_columns"] = shares
        if formats:
            run["formats"] = dict(formats)
        sql_runs.append(run)
        return run

    # -- submit_answer ---------------------------------------------------------

    async def _accept_submit(
        self, arguments: dict[str, Any], sql_runs: list[dict[str, object]]
    ) -> dict[str, Any] | str:
        """The parsed submission with every visual run, or the errors to hand back.

        Each visual is checked the way a report view is: it must read the
        Dataset table, run, return rows and have been seen by the model. Every
        problem is collected, so one error names each failing visual and the
        model resubmits the whole answer. Only the answer visual's run is marked
        `designated`: Keep, the trace and history read it as the answer's query.
        Nothing here judges what a visual says or whether it fits the question.
        """
        markdown = arguments.get("markdown")
        if not isinstance(markdown, str) or not markdown.strip():
            return "submit_answer needs `markdown`: write the answer text."
        markdown = markdown.strip()
        problems: list[str] = []
        visuals = _parse_visuals(arguments.get("visuals"), problems)

        placed = placed_ids(markdown)
        known = {visual["id"] for visual in visuals}
        for visual_id in dict.fromkeys(placed):
            if visual_id not in known:
                problems.append(
                    f'- Visual "{visual_id}": '
                    + PLACEMENT_WITHOUT_VISUAL.format(id=visual_id)
                )
        for visual in visuals:
            if visual["id"] not in placed:
                problems.append(
                    f"- {_visual_label(visual)}: "
                    + VISUAL_NOT_PLACED.format(id=visual["id"])
                )
            elif placed.count(visual["id"]) > 1:
                problems.append(
                    f"- {_visual_label(visual)}: "
                    + VISUAL_PLACED_TWICE.format(id=visual["id"])
                )

        if self._read_table_with_rows(sql_runs) and not any(
            visual["id"] == ANSWER_VISUAL_ID for visual in visuals
        ):
            problems.append(
                f'- Visual "{ANSWER_VISUAL_ID}": {ANSWER_VISUAL_REQUIRED_ERROR}'
            )

        runs: dict[str, dict[str, object]] = {}
        for visual in visuals:
            problem, run = await self._run_visual(visual, sql_runs)
            if problem is not None:
                problems.append(f"- {_visual_label(visual)}: {problem}")
            elif run is not None:
                runs[visual["id"]] = run
        if problems:
            return ANSWER_NOT_SAVED + "\n".join(problems)

        answer_run = runs.get(ANSWER_VISUAL_ID)
        if answer_run is not None:
            answer_run["designated"] = True
        return {
            "markdown": markdown,
            "visuals": [{**visual, "run": runs[visual["id"]]} for visual in visuals],
            "follow_ups": _follow_ups(arguments.get("follow_ups")),
        }

    def _read_table_with_rows(self, sql_runs: list[dict[str, object]]) -> bool:
        """Whether any query this turn read the Dataset table and returned rows.

        With no known relation nothing can be said, so nothing is required.
        """
        if self._relation is None:
            return False
        schema_name, table_name = self._relation
        for run in sql_runs:
            rows = run.get("result_rows")
            if "tool_error" in run or not isinstance(rows, list) or not rows:
                continue
            if self._dialect.reads_relation(
                self._dialect.prepare(str(run.get("sql", ""))),
                schema_name=schema_name,
                table_name=table_name,
            ):
                return True
        return False

    async def _run_visual(
        self, visual: dict[str, Any], sql_runs: list[dict[str, object]]
    ) -> tuple[str | None, dict[str, object] | None]:
        """One visual's query: `(problem, None)` or `(None, its run)`.

        Mirrors a report view's checks (`_run_view_sql`): the SQL reads the
        Dataset table, an identical earlier run is reused rather than rerun, the
        query runs and returns rows, the chart names only columns the result has,
        and the model has seen the result.
        """
        sql = visual["sql"]
        if self._relation is not None:
            schema_name, table_name = self._relation
            if not self._dialect.reads_relation(
                self._dialect.prepare(sql),
                schema_name=schema_name,
                table_name=table_name,
            ):
                return TYPED_VALUES_ERROR, None
        run = _earlier_successful_run(sql, sql_runs, dialect=self._dialect)
        if run is None:
            run = await self._run_sql(
                sql, f"visual: {visual['title'] or visual['id']}", sql_runs
            )
            if "tool_error" in run:
                return str(run["tool_error"]), None
        rows = run.get("result_rows")
        result_rows = rows if isinstance(rows, list) else []
        if not result_rows:
            return VISUAL_NO_ROWS, None
        missing, available = _chart_columns_missing(visual["chart"], result_rows)
        if missing:
            return (
                CHART_COLUMN_ERROR.format(
                    columns=", ".join(f"`{name}`" for name in missing),
                    available=", ".join(f"`{name}`" for name in available),
                ),
                None,
            )
        unseen = self._unseen(run)
        if unseen is not None:
            return UNSEEN_VISUAL_ERROR.format(rows=unseen), None
        return None, run

    # -- submit_report ---------------------------------------------------------

    async def _accept_report(
        self, arguments: dict[str, Any], sql_runs: list[dict[str, object]]
    ) -> dict[str, Any] | str:
        """The parsed report with every view run, or the mechanical errors.

        Each view's SQL is filled for the default period and must parse, read the
        Dataset table and run. Every problem is collected, so one error names each
        failing view by number and title and the model resubmits the whole report.
        Nothing here judges what a view says or whether it fits the request.
        """
        if self._report_publisher is None:
            return REPORT_NOT_AVAILABLE_ERROR
        markdown = arguments.get("markdown")
        if not isinstance(markdown, str) or not markdown.strip():
            return (
                "submit_report needs `markdown`: write your message about the report."
            )
        try:
            period = parse_period_spec(arguments.get("period"))
            window = self._window_for(period)
        except PeriodSlotError as exc:
            return str(exc)
        raw_views = arguments.get("views")
        if not isinstance(raw_views, list) or not raw_views:
            return "submit_report needs `views`: a list with at least one view."

        if self._report_source_ids:
            problem = _source_correspondence_error(
                [
                    view.get("source_id") if isinstance(view, dict) else None
                    for view in raw_views
                ],
                self._report_source_ids,
            )
            if problem:
                return f"The report was not saved. {problem}"

        total = len(raw_views)
        problems: list[str] = []
        accepted: list[tuple[ViewToPublish, dict[str, object]]] = []
        for number, raw in enumerate(raw_views, start=1):
            title = raw.get("title") if isinstance(raw, dict) else None
            label = (
                f'View {number} of {total} ("{title.strip()}")'
                if isinstance(title, str) and title.strip()
                else f"View {number} of {total}"
            )
            problem, built = await self._run_report_view(raw, window, sql_runs)
            if problem is not None:
                problems.append(f"- {label}: {problem}")
            elif built is not None:
                accepted.append(built)
        if problems:
            return (
                "The report was not saved. Fix these and call submit_report again "
                "with the whole report:\n" + "\n".join(problems)
            )
        for index, (_view, run) in enumerate(accepted):
            run["designated"] = True
            run["view_index"] = index
        return {
            "kind": "report",
            "markdown": markdown.strip(),
            "period": period,
            "window": window,
            "views": [view for view, _run in accepted],
            "title": (
                arguments["title"].strip()
                if isinstance(arguments.get("title"), str)
                and arguments["title"].strip()
                else None
            ),
        }

    def _window_for(self, period: FixedPeriod | PresetPeriod) -> PeriodWindow:
        """The window a period resolves to; a relative one needs the anchor date."""
        if period.kind == "preset" and self._period_anchor is None:
            raise PeriodSlotError(
                "A relative period needs the Dataset's latest data date, which "
                "is not known yet. Use a fixed period."
            )
        return resolve_window(period, self._period_anchor or date.min)

    async def _run_report_view(
        self,
        raw: object,
        window: PeriodWindow,
        sql_runs: list[dict[str, object]],
    ) -> tuple[str | None, tuple[ViewToPublish, dict[str, object]] | None]:
        """One view: `(problem, None)` or `(None, (view, its default-period run))`."""
        if not isinstance(raw, dict):
            return "a view needs a `title`, `sql` and `reading`.", None
        title = raw.get("title")
        sql = _clean_sql(raw.get("sql"))
        if not isinstance(title, str) or not title.strip():
            return "a view needs a `title`.", None
        if not sql:
            return "a view needs `sql`.", None
        breakdown = raw.get("breakdown")
        problem, run, result_rows = await self._run_view_sql(
            sql, title.strip(), window, sql_runs, breakdown=breakdown
        )
        if problem is not None or run is None:
            return problem, None
        reading = raw.get("reading")
        chart = raw.get("chart")
        declared = parse_breakdown_spec(breakdown)
        return None, (
            ViewToPublish(
                title=title.strip(),
                sql=sql,
                reading=reading.strip() if isinstance(reading, str) else "",
                chart=chart if isinstance(chart, dict) else None,
                rows=result_rows,
                source_id=(
                    raw.get("source_id")
                    if isinstance(raw.get("source_id"), str)
                    else None
                ),
                breakdown=declared.as_json() if declared is not None else None,
            ),
            run,
        )

    async def _run_view_sql(
        self,
        sql: str,
        title: str,
        window: PeriodWindow,
        sql_runs: list[dict[str, object]],
        *,
        reading_written: bool = True,
        breakdown: object = None,
    ) -> tuple[str | None, dict[str, object] | None, list[dict[str, object]]]:
        """Run a view's slot SQL for `window`: `(problem, run, rows)`.

        Shared by `submit_report` and `edit_report`: fill the slots, check the
        query reads the Dataset table, run it (or reuse an identical earlier
        run) and require rows. When the view comes with a new Reading
        (`reading_written`), the model must already have seen these rows.

        `breakdown` is the view's declaration (a spec, its stored dict, or
        `None`). The default column is filled into the run that becomes the
        view's rows; every other option is run too, and a failure of any of
        them is a problem for the view.
        """
        typed = typed_period_dates(sql, window, dialect=self._dialect)
        if typed:
            dates = ", ".join(value.isoformat() for value in typed)
            return TYPED_PERIOD_ERROR.format(dates=dates), None, []
        try:
            spec = parse_breakdown_spec(breakdown)
            if spec is not None and not has_breakdown_slot(sql):
                return BREAKDOWN_WITHOUT_SLOT_ERROR, None, []
            default_sql = fill_breakdown(sql, spec, dialect=self._dialect)
            filled = fill_slots(default_sql, window)
        except PeriodSlotError as exc:
            return str(exc), None, []
        if self._relation is not None:
            schema_name, table_name = self._relation
            if not self._dialect.reads_relation(
                self._dialect.prepare(filled),
                schema_name=schema_name,
                table_name=table_name,
            ):
                return TYPED_VALUES_ERROR, None, []
        run = _earlier_successful_run(filled, sql_runs, dialect=self._dialect)
        if run is None:
            run = await self._run_sql(
                default_sql, f"report view: {title}", sql_runs, window=window
            )
            if "tool_error" in run:
                return str(run["tool_error"]), None, []
        if spec is not None:
            problem = await self._run_other_breakdowns(
                sql, spec, title, window, sql_runs
            )
            if problem is not None:
                return problem, None, []
        rows = run.get("result_rows")
        result_rows = [dict(row) for row in rows] if isinstance(rows, list) else []
        if not result_rows:
            return (
                "its query returned no rows for the report's period "
                f"({window.start.isoformat()} to {window.end.isoformat()}, end "
                "exclusive), so there is nothing to draw. Fix the SQL or the period.",
                None,
                [],
            )
        if reading_written:
            unseen = self._unseen(run)
            if unseen is not None:
                return UNSEEN_VIEW_ERROR.format(rows=unseen), None, []
        return None, run, result_rows

    async def _run_other_breakdowns(
        self,
        sql: str,
        spec: BreakdownSpec,
        title: str,
        window: PeriodWindow,
        sql_runs: list[dict[str, object]],
    ) -> str | None:
        """Run every non-default option of a breakdown once; a failure is a problem.

        Mechanical only: the rows are not read, the query just has to run.
        """
        for option in spec.options:
            if option.column == spec.default:
                continue
            other_sql = fill_breakdown(sql, spec, option.column, dialect=self._dialect)
            run = await self._run_sql(
                other_sql,
                f"report view: {title} by {option.column}",
                sql_runs,
                window=window,
            )
            if "tool_error" in run:
                return (
                    f"its query failed when grouped by `{option.column}` "
                    f"(breakdown option): {run['tool_error']}"
                )
        return None

    def _unseen(self, run: dict[str, object]) -> str | None:
        """The result as the model reads it, when it has not read it yet.

        `None` when the model has already read every row of it (in any column
        order or name, sort, or as a subset of a larger result). Otherwise the
        result counts as returned (it goes back in the tool result) and its
        payload is the text to send.
        """
        result = _result_rows(run)
        if self._seen_results.covers(result):
            return None
        self._returned_results.append(result)
        return json.dumps(_model_payload(run, dialect=self._dialect), default=str)

    # -- edit_report -----------------------------------------------------------

    async def _accept_edit(
        self, arguments: dict[str, Any], sql_runs: list[dict[str, object]]
    ) -> dict[str, Any] | str:
        """The parsed edit with every added or changed view run, or the errors.

        Every problem is collected and labelled by change number, so the model
        fixes them and calls `edit_report` again with all the changes. Views the
        edit does not name are not run. Nothing here judges what a view says.
        """
        editor = self._report_editor
        if editor is None:
            return NO_REPORT_TO_EDIT_ERROR
        markdown = arguments.get("markdown")
        if not isinstance(markdown, str) or not markdown.strip():
            return "edit_report needs `markdown`: write your message about the change."
        raw_changes = arguments.get("changes")
        if raw_changes is None:
            raw_changes = []
        if not isinstance(raw_changes, list):
            return "`changes` must be a list of changes."
        if self._report_source_ids:
            if (
                any(
                    not isinstance(change, dict) or change.get("action") != "add"
                    for change in raw_changes
                )
                or _text(arguments.get("title")) is not None
                or arguments.get("period") is not None
            ):
                return (
                    "The requested Answer views must be added together without "
                    "other report changes; no views were saved."
                )
            source_ids = [
                change.get("source_id")
                if isinstance(change, dict) and change.get("action") == "add"
                else None
                for change in raw_changes
            ]
            problem = _source_correspondence_error(source_ids, self._report_source_ids)
            if problem:
                return f"The report was not changed. {problem}"
        new_title = _text(arguments.get("title"))
        raw_period = arguments.get("period")
        if not raw_changes and new_title is None and not raw_period:
            return "edit_report needs at least one of `changes`, `title` or `period`."
        try:
            period = parse_period_spec(raw_period) if raw_period else None
            effective = period or editor.current_period()
            if effective is None:
                return "This report has no period yet; give `period`."
            window = self._window_for(effective)
        except PeriodSlotError as exc:
            return str(exc)

        views = editor.views()
        total = len(raw_changes)
        problems: list[str] = []
        accepted: list[tuple[int, ViewChange, dict[str, object] | None]] = []
        seen_ids: set[str] = set()
        view_count = len(views)
        for number, raw in enumerate(raw_changes, start=1):
            label = _change_label(raw, number, total, views)
            problem, change, run = await self._accept_change(
                raw, views, seen_ids, window, sql_runs
            )
            if problem is not None:
                problems.append(f"- {label}: {problem}")
            if change is not None:
                accepted.append((number - 1, change, run))
                if change.action == "add":
                    view_count += 1
                elif change.action == "remove":
                    view_count -= 1
        if not problems and raw_changes and view_count < 1:
            problems.append(
                "- A report keeps at least one view; use submit_report to start again."
            )
        if problems:
            return (
                "The report was not changed. Fix these and call edit_report "
                "again with all the changes:\n" + "\n".join(problems)
            )
        if period is not None:
            unread = await self._views_unread_for_period(
                views, accepted, window, sql_runs
            )
            if isinstance(unread, list):
                return (
                    "The report was not changed. Fix these and call edit_report "
                    "again with all the changes:\n" + "\n".join(unread)
                )
            if unread:
                return UNSEEN_EDIT_ERROR.format(
                    start=window.start.isoformat(),
                    end=window.end.isoformat(),
                    views=unread,
                )
        for index, _change, run in accepted:
            if run is not None:
                run["designated"] = True
                run["view_index"] = index
        return {
            "kind": "edit",
            "markdown": markdown.strip(),
            "edit": ReportEditToApply(
                changes=[change for _index, change, _run in accepted],
                window=window,
                period=period,
                title=new_title,
            ),
        }

    async def _views_unread_for_period(
        self,
        views: Mapping[str, EditableView],
        accepted: list[tuple[int, ViewChange, dict[str, object] | None]],
        window: PeriodWindow,
        sql_runs: list[dict[str, object]],
    ) -> str | list[str]:
        """The rows of the report's views for a period the edit sets, when unread.

        Every view the edit leaves on the report and whose SQL follows the period
        is run for `window` (reusing a run of the same SQL), so the message about
        the new period is written from its rows (RB-11): an empty string when the
        model has read them all, else their rows as it reads them. A view that
        fails for the new period comes back as a list of problems. A view without
        slots shows the same rows for any period and is not run.
        """
        named = {
            change.view_id: (change, run)
            for _index, change, run in accepted
            if change.view_id is not None
        }
        to_read: list[tuple[str, dict[str, object] | None, str | None, str, object]] = [
            (
                f'New view "{change.title}"',
                run,
                change.sql,
                change.title or "",
                change.breakdown,
            )
            for _index, change, run in accepted
            if change.action == "add"
        ]
        for view_id, view in views.items():
            change, run = named.get(view_id, (None, None))
            if change is not None and change.action == "remove":
                continue
            sql = (change.sql if change is not None else None) or view.sql
            title = (change.title if change is not None else None) or view.title
            declared = _declared_breakdown(
                change.breakdown if change is not None else None,
                change.sql if change is not None else None,
                view.breakdown,
            )
            to_read.append(
                (f'View {view_id} ("{title}")', run, sql, title or "", declared)
            )

        problems: list[str] = []
        unread: list[str] = []
        for label, run, view_sql, view_title, declared in to_read:
            if view_sql is None or not period_slots_in(view_sql):
                continue
            if run is None:
                try:
                    default_sql = fill_breakdown(
                        view_sql, parse_breakdown_spec(declared), dialect=self._dialect
                    )
                    filled = fill_slots(default_sql, window)
                except PeriodSlotError as exc:
                    problems.append(f"- {label}: {exc}")
                    continue
                run = _earlier_successful_run(filled, sql_runs, dialect=self._dialect)
                if run is None:
                    run = await self._run_sql(
                        default_sql,
                        f"report view: {view_title}",
                        sql_runs,
                        window=window,
                    )
            if "tool_error" in run:
                problems.append(f"- {label}: {run['tool_error']}")
                continue
            payload = self._unseen(run)
            if payload is not None:
                unread.append(f"- {label}: {payload}")
        if problems:
            return problems
        return "\n".join(unread)

    async def _accept_change(
        self,
        raw: object,
        views: Mapping[str, EditableView],
        seen_ids: set[str],
        window: PeriodWindow,
        sql_runs: list[dict[str, object]],
    ) -> tuple[str | None, ViewChange | None, dict[str, object] | None]:
        """One change: `(problem, None, None)` or `(None, change, its run or None)`."""
        if not isinstance(raw, dict):
            return (
                'a change needs an `action` of "add", "update" or "remove".',
                None,
                None,
            )
        action = raw.get("action")
        title = _text(raw.get("title"))
        sql = _clean_sql(raw.get("sql")) or None
        reading = _text(raw.get("reading"))
        chart = raw.get("chart") if isinstance(raw.get("chart"), dict) else None
        try:
            given = parse_breakdown_spec(raw.get("breakdown"))
        except PeriodSlotError as exc:
            return str(exc), None, None
        if action == "add":
            missing = [
                name
                for name, value in (
                    ("title", title),
                    ("sql", sql),
                    ("reading", reading),
                )
                if value is None
            ]
            if missing:
                return (
                    "an add needs " + ", ".join(f"`{name}`" for name in missing) + ".",
                    None,
                    None,
                )
            assert title is not None
            assert sql is not None
            problem, run, rows = await self._run_view_sql(
                sql, title, window, sql_runs, breakdown=given
            )
            if problem is not None:
                return problem, None, None
            return (
                None,
                ViewChange(
                    action="add",
                    title=title,
                    sql=sql,
                    reading=reading,
                    chart=chart,
                    rows=rows,
                    source_id=(
                        raw.get("source_id")
                        if isinstance(raw.get("source_id"), str)
                        else None
                    ),
                    breakdown=given.as_json() if given is not None else None,
                ),
                run,
            )
        if action not in {"update", "remove"}:
            return (
                'a change needs an `action` of "add", "update" or "remove".',
                None,
                None,
            )
        view_id = _text(raw.get("view_id"))
        existing = views.get(view_id) if view_id is not None else None
        if view_id is None or existing is None:
            listing = "; ".join(
                f'{key} ("{view.title}")' for key, view in views.items()
            )
            return (
                f"`view_id` {view_id!r} is not a view of this report. "
                f"Valid ids: {listing or 'none'}.",
                None,
                None,
            )
        if view_id in seen_ids:
            return f"view {view_id} is named by more than one change.", None, None
        seen_ids.add(view_id)
        if action == "remove":
            return None, ViewChange(action="remove", view_id=view_id), None
        if (
            title is None
            and sql is None
            and reading is None
            and chart is None
            and given is None
        ):
            return (
                "an update needs at least one of `title`, `sql`, `reading`, "
                "`chart` or `breakdown`.",
                None,
                None,
            )
        if sql is not None and reading is None:
            return (
                "a new `sql` needs a new `reading` written for it.",
                None,
                None,
            )
        updated_rows: list[dict[str, object]] | None = None
        run = None
        redraws = any(item is not None for item in (sql, chart, title, given))
        if redraws:
            # The widget is redrawn from rows: the view's own SQL when it is not
            # changed. An update of only the reading runs nothing.
            problem, run, updated_rows = await self._run_view_sql(
                sql or existing.sql,
                title or existing.title,
                window,
                sql_runs,
                reading_written=sql is not None,
                breakdown=_declared_breakdown(given, sql, existing.breakdown),
            )
            if problem is not None:
                return problem, None, None
        return (
            None,
            ViewChange(
                action="update",
                view_id=view_id,
                title=title,
                sql=sql,
                reading=reading,
                chart=chart,
                rows=updated_rows,
                breakdown=given.as_json() if given is not None else None,
            ),
            run,
        )

    async def _publish_report(
        self,
        submitted: dict[str, Any],
        receipts: list[str],
        sql_runs: list[dict[str, object]],
        trace: list[dict[str, object]],
    ) -> AnswerTurnResult:
        """Save the views on the report, then stream the message (no chart: the
        views are on the canvas)."""
        assert self._report_publisher is not None
        try:
            published = await self._report_publisher(
                submitted["period"],
                submitted["window"],
                submitted["views"],
                submitted.get("title"),
            )
        except ReportBuildRefused as exc:
            if self._report_operation_required:
                return await self._publish(
                    [*receipts, REPORT_BATCH_FAILED_MESSAGE],
                    sql_runs,
                    None,
                    [],
                    trace,
                    "incomplete",
                    "report_batch_failed",
                )
            return await self._publish(
                [*receipts, str(exc)],
                sql_runs,
                None,
                [],
                trace,
                "complete",
                "report_refused",
            )
        views = [(view.title, view.sql) for view in submitted["views"]]
        await self._emit(
            TypedSSEEvent(
                event=SSEEvent.DASHBOARD_OP_APPLIED,
                payload=DashboardOpApplied(
                    op="report_built",
                    operation_id=published.operation_id,
                    undoable=published.undoable,
                    summary=_with_population_note(
                        published.summary, views, dialect=self._dialect
                    ),
                ),
            )
        )
        return await self._publish(
            [
                *receipts,
                published.summary if self._report_source_ids else submitted["markdown"],
            ],
            sql_runs,
            None,
            [],
            trace,
            "complete",
            "submit_report",
            operation_ids=(
                [published.operation_id] if published.operation_id is not None else []
            ),
        )

    async def _publish_edit(
        self,
        submitted: dict[str, Any],
        receipts: list[str],
        sql_runs: list[dict[str, object]],
        trace: list[dict[str, object]],
    ) -> AnswerTurnResult:
        """Apply the edit to the report, then stream the message (no chart: the
        views are on the canvas)."""
        assert self._report_editor is not None
        try:
            published = await self._report_editor.apply(submitted["edit"])
        except ReportBuildRefused as exc:
            if self._report_operation_required:
                return await self._publish(
                    [*receipts, REPORT_BATCH_FAILED_MESSAGE],
                    sql_runs,
                    None,
                    [],
                    trace,
                    "incomplete",
                    "report_batch_failed",
                )
            return await self._publish(
                [*receipts, str(exc)],
                sql_runs,
                None,
                [],
                trace,
                "complete",
                "report_refused",
            )
        await self._emit(
            TypedSSEEvent(
                event=SSEEvent.DASHBOARD_OP_APPLIED,
                payload=DashboardOpApplied(
                    op="report_edited",
                    operation_id=published.operation_id,
                    undoable=published.undoable,
                    summary=_with_population_note(
                        published.summary,
                        _views_after_edit(
                            self._report_editor.views(), submitted["edit"]
                        ),
                        dialect=self._dialect,
                    ),
                ),
            )
        )
        return await self._publish(
            [
                *receipts,
                published.summary if self._report_source_ids else submitted["markdown"],
            ],
            sql_runs,
            None,
            [],
            trace,
            "complete",
            "edit_report",
            operation_ids=(
                [published.operation_id] if published.operation_id is not None else []
            ),
        )

    async def _publish_submitted(
        self,
        submitted: dict[str, Any],
        receipts: list[str],
        sql_runs: list[dict[str, object]],
        trace: list[dict[str, object]],
    ) -> AnswerTurnResult:
        if submitted.get("kind") == "report":
            return await self._publish_report(submitted, receipts, sql_runs, trace)
        if submitted.get("kind") == "edit":
            return await self._publish_edit(submitted, receipts, sql_runs, trace)
        visuals: list[dict[str, object]] = []
        widget: dict[str, object] | None = None
        for visual in submitted["visuals"]:
            run = visual["run"]
            rows = run.get("result_rows")
            spec = widget_from_result(
                rows if isinstance(rows, list) else [],
                visual["chart"],
                visual["title"],
            )
            visuals.append(
                {
                    "id": visual["id"],
                    "title": visual["title"],
                    "sql": visual["sql"],
                    "chart": visual["chart"],
                    "query_id": run.get("query_id"),
                    "widget_spec": spec,
                }
            )
            if visual["id"] == ANSWER_VISUAL_ID:
                widget = spec
        return await self._publish(
            [*receipts, submitted["markdown"]],
            sql_runs,
            widget,
            submitted["follow_ups"],
            trace,
            "complete",
            "submit_answer",
            visuals=visuals,
        )

    async def _publish_canvas(
        self,
        receipts: list[str],
        sql_runs: list[dict[str, object]],
        follow_ups: list[dict[str, object]],
        trace: list[dict[str, object]],
        *,
        operation_ids: list[uuid.UUID] | None = None,
    ) -> AnswerTurnResult:
        """A report tool ended the turn; its server-authored text is the content."""
        if follow_ups:
            await self._emit_follow_ups(follow_ups)
        return AnswerTurnResult(
            content="\n\n".join(receipts),
            sql_runs=sql_runs,
            widget_spec=None,
            follow_ups=follow_ups,
            thinking_trace=trace,
            state="complete",
            terminal_reason="canvas_tool",
            operation_ids=operation_ids or [],
        )

    async def _publish(
        self,
        parts: list[str],
        sql_runs: list[dict[str, object]],
        widget: dict[str, object] | None,
        follow_ups: list[dict[str, object]],
        trace: list[dict[str, object]],
        state: TurnState,
        reason: str,
        *,
        visuals: list[dict[str, object]] | None = None,
        operation_ids: list[uuid.UUID] | None = None,
    ) -> AnswerTurnResult:
        """Stream the Answer whole, then its visuals, then follow-ups.

        One `prose_chunk` carries the content exactly as it is stored, so the
        live card and a reloaded one read the same. Each visual follows as its
        own `widget` event carrying its id, in the model's order; `widget` (the
        answer visual's spec, or the one chart of a path without visuals) is
        streamed only when no visuals are.
        """
        content = "\n\n".join(parts)
        await self._emit(
            TypedSSEEvent(
                event=SSEEvent.PROSE_CHUNK, payload=ProseChunk(markdown=content)
            )
        )
        if visuals:
            for visual in visuals:
                spec = visual["widget_spec"]
                if isinstance(spec, dict):
                    await self._emit(
                        TypedSSEEvent(
                            event=SSEEvent.WIDGET,
                            payload=Widget(spec=spec, visual_id=str(visual["id"])),
                        )
                    )
        elif widget is not None:
            await self._emit(
                TypedSSEEvent(event=SSEEvent.WIDGET, payload=Widget(spec=widget))
            )
        if follow_ups:
            await self._emit_follow_ups(follow_ups)
        return AnswerTurnResult(
            content=content,
            sql_runs=sql_runs,
            widget_spec=widget,
            follow_ups=follow_ups,
            thinking_trace=trace,
            state=state,
            terminal_reason=reason,
            visuals=visuals or [],
            operation_ids=operation_ids or [],
        )

    async def _give_up(
        self,
        receipts: list[str],
        sql_runs: list[dict[str, object]],
        trace: list[dict[str, object]],
        reason: str,
        message: str = FAILED_TURN_MESSAGE,
    ) -> AnswerTurnResult:
        """End the turn `incomplete` with a plain message; the trace keeps the work."""
        batch_failure = self._report_operation_required
        return await self._publish(
            [*receipts, REPORT_BATCH_FAILED_MESSAGE if batch_failure else message],
            sql_runs,
            None,
            [],
            trace,
            "incomplete",
            "report_batch_failed" if batch_failure else reason,
        )

    async def _emit_follow_ups(self, follow_ups: list[dict[str, object]]) -> None:
        await self._emit(
            TypedSSEEvent(
                event=SSEEvent.FOLLOW_UPS,
                payload=FollowUps(
                    items=[FollowUpItem.model_validate(item) for item in follow_ups]
                ),
            )
        )

    async def _stamp_canvas_outcome(
        self, response: TurnResponse, call: ToolCall, outcome: CanvasToolOutcome
    ) -> None:
        if response.llm_call_id is None:
            return
        try:
            await stamp_tool_outcome(
                response.llm_call_id,
                call.tool_use_id,
                {
                    "status": outcome.result.get("status")
                    if isinstance(outcome.result, dict)
                    else None,
                    **(outcome.diagnostics or {}),
                },
            )
        except Exception:
            logger.exception("Failed to stamp tool outcome")

    # -- trace ---------------------------------------------------------------

    def _next_timeline_seq(self) -> int:
        sequence = self._timeline_seq
        self._timeline_seq += 1
        return sequence

    def _refuse(
        self, trace: list[dict[str, object]], call: ToolCall, error: str
    ) -> dict[str, Any]:
        """The error the model reads back, also kept in the turn's trace.

        The trace entry has no `text`, so the chat timeline skips it; View trace
        lists it with the arguments the model sent, so a rejected call can be
        diagnosed after the turn. Failing queries are kept in the runs instead.
        """
        arguments = json.dumps(call.input or {}, default=str, ensure_ascii=False)
        if len(arguments) > TOOL_ERROR_INPUT_LIMIT:
            arguments = arguments[:TOOL_ERROR_INPUT_LIMIT] + TOOL_ERROR_INPUT_CUT
        tool = _resolved_tool_name(call)
        trace.append(
            {
                "tool_error": {"tool": tool, "error": error, "input": arguments},
                "timeline_seq": self._next_timeline_seq(),
            }
        )
        logger.info(
            "Tool error returned to the model",
            extra={
                "conversation_id": str(self._conversation_id),
                "tool": tool,
                "error": error,
            },
        )
        return _tool_result(call.tool_use_id, {"error": error})

    async def _record_trace(self, trace: list[dict[str, object]], text: str) -> None:
        """One narration entry, recorded after the model's response completed."""
        seq = self._next_timeline_seq()
        self._last_trace_seq = seq
        trace.append({"text": text, "timeline_seq": seq})
        await self._emit(
            TypedSSEEvent(
                event=SSEEvent.THINKING_TRACE_ENTRY,
                payload=ThinkingTraceEntry(text=text),
            )
        )

    async def _emit(self, event: TypedSSEEvent) -> None:
        result = self._event_sink(event)
        if result is not None and hasattr(result, "__await__"):
            await result


# -- helpers -------------------------------------------------------------------


def _declared_breakdown(given: object, sql: str | None, existing: object) -> object:
    """The breakdown an edited view ends up with (the rule `reports.edit` stores).

    The change's own declaration when it gives one; none when its new SQL has no
    `{{breakdown}}` slot; otherwise the view's current declaration.
    """
    if given is not None:
        return given
    if sql is not None and not has_breakdown_slot(sql):
        return None
    return existing


@dataclass(frozen=True, slots=True)
class _SlotView:
    """A view's SQL as `run_view` reads it: its period comes in as a window."""

    sql: str
    statements: list[dict[str, object]] | None = None
    period_default: dict[str, object] | None = None


def _resolved_tool_name(call: ToolCall) -> str:
    """A tool's name; a gateway that drops it still identifies the tool by its input."""
    name = str(call.name or "").strip()
    if name:
        return name
    payload = call.input if isinstance(call.input, dict) else {}
    if isinstance(payload.get("markdown"), str):
        if isinstance(payload.get("views"), list):
            return "submit_report"
        if isinstance(payload.get("changes"), list):
            return "edit_report"
        return "submit_answer"
    if isinstance(payload.get("sql"), str) and payload["sql"].strip():
        return "run_sql"
    return ""


def _text(value: object) -> str | None:
    """A non-empty string, stripped, else `None`."""
    return value.strip() if isinstance(value, str) and value.strip() else None


def _source_correspondence_error(
    submitted: list[object], expected: Sequence[str]
) -> str | None:
    """Require exactly one ordered tool view for every explicit source visual."""
    if any(
        not isinstance(source_id, str) or not source_id.strip()
        for source_id in submitted
    ):
        return "Each requested source needs its `source_id`; no views were saved."
    ids = [str(source_id) for source_id in submitted]
    if len(ids) != len(set(ids)):
        return "A source `source_id` was repeated; no views were saved."
    if ids != list(expected):
        return (
            "The submitted source ids do not match the requested views in order; "
            "no views were saved."
        )
    return None


def _change_label(
    raw: object, number: int, total: int, views: Mapping[str, EditableView]
) -> str:
    """`Change 2 of 3 (update "Revenue by week")`: how a problem names its change."""
    prefix = f"Change {number} of {total}"
    if not isinstance(raw, dict):
        return prefix
    action = raw.get("action")
    if action not in {"add", "update", "remove"}:
        return prefix
    ref = _text(raw.get("title"))
    if ref is None:
        view_id = _text(raw.get("view_id"))
        known = views.get(view_id) if view_id is not None else None
        ref = known.title if known is not None else view_id
    return f'{prefix} ({action} "{ref}")' if ref else f"{prefix} ({action})"


def _clean_sql(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _parse_visuals(raw: object, problems: list[str]) -> list[dict[str, Any]]:
    """The well-formed `{id, title, sql, chart}` visuals; the rest are problems."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        problems.append("- `visuals` must be a list of visuals.")
        return []
    visuals: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for number, item in enumerate(raw, start=1):
        if not isinstance(item, dict):
            problems.append(f"- Visual {number}: a visual needs an `id` and `sql`.")
            continue
        visual_id = _text(item.get("id"))
        title = _text(item.get("title"))
        label = f'Visual "{visual_id}"' if visual_id else f"Visual {number}"
        if title and visual_id:
            label += f' ("{title}")'
        sql = _clean_sql(item.get("sql"))
        if visual_id is None:
            problems.append(f"- {label}: a visual needs an `id`.")
            continue
        if not sql:
            problems.append(f"- {label}: a visual needs `sql`.")
            continue
        if visual_id in seen_ids:
            problems.append(f"- {label}: {DUPLICATE_VISUAL_ID}")
            continue
        seen_ids.add(visual_id)
        chart = item.get("chart")
        visuals.append(
            {
                "id": visual_id,
                "title": title,
                "sql": sql,
                "chart": chart if isinstance(chart, dict) else None,
            }
        )
    return visuals


def _visual_label(visual: Mapping[str, Any]) -> str:
    label = f'Visual "{visual["id"]}"'
    return f'{label} ("{visual["title"]}")' if visual["title"] else label


def _chart_columns_missing(
    chart: Mapping[str, Any] | None, rows: Sequence[object]
) -> tuple[list[str], list[str]]:
    """The columns a chart request names that the result lacks, and the result's.

    A table shows the whole result, so it names no columns that must exist.
    """
    first = rows[0] if rows else None
    available = list(first) if isinstance(first, dict) else []
    if not isinstance(chart, Mapping) or chart.get("type") == "table":
        return [], available
    y = chart.get("y")
    compare = chart.get("compare")
    named = [chart.get("x"), chart.get("series"), chart.get("detail")]
    named.extend(compare if isinstance(compare, list) else [compare])
    named.extend(y if isinstance(y, list) else [y])
    wanted = [name.strip() for name in named if isinstance(name, str) and name.strip()]
    return [name for name in dict.fromkeys(wanted) if name not in available], available


def _earlier_successful_run(
    sql: str, sql_runs: list[dict[str, object]], *, dialect: Dialect
) -> dict[str, object] | None:
    """The latest run of the same SQL (whitespace-normalised) that succeeded."""
    wanted = dialect.adapter.comparison_key(sql)
    for run in reversed(sql_runs):
        if "tool_error" in run:
            continue
        if dialect.adapter.comparison_key(str(run.get("sql", ""))) == wanted:
            return run
    return None


#: A result's row split for the seen test: its labels (strings, dates, booleans,
#: None) and its numbers. Column names and order do not take part.
_RowParts = tuple[frozenset[object], tuple[float, ...]]

#: Beyond these sizes the row-by-row test is skipped for the exact comparison of
#: the whole result's values, which is what the check was before row coverage:
#: a result of this size is not worth scanning against a seen set of this size.
ROW_COVERAGE_MAX_RESULT_ROWS = 2_000
ROW_COVERAGE_MAX_SEEN_ROWS = 50_000
#: Two numbers read as the same only when equal, or within this on both the
#: relative and the absolute scale: enough for a Decimal/float round trip, far
#: below a rounding the reader would notice (0.668 against 0.6683).
SEEN_NUMBER_TOLERANCE = 1e-9


@dataclass(frozen=True)
class _ResultRows:
    """One result as the seen test needs it."""

    exact: str
    rows: tuple[_RowParts, ...]


def _row_parts(row: Mapping[str, object]) -> _RowParts:
    """A row's labels and numbers, after `_model_value`."""
    labels: set[object] = set()
    numbers: list[float] = []
    for raw in row.values():
        value = _model_value(raw)
        if isinstance(value, bool) or value is None:
            labels.add(value)
        elif isinstance(value, int | float | Decimal):
            try:
                number = float(value)
            except OverflowError:
                labels.add(str(value))
                continue
            if math.isnan(number):
                labels.add("NaN")  # never equal to itself: match as a label
            else:
                numbers.append(number)
        elif isinstance(value, str):
            labels.add(value.strip())
        else:
            labels.add(str(value))
    return frozenset(labels), tuple(numbers)


def _result_rows(run: dict[str, object]) -> _ResultRows:
    rows = run.get("result_rows")
    all_rows = rows if isinstance(rows, list) else []
    return _ResultRows(
        exact=_result_values(run),
        rows=tuple(_row_parts(row) for row in all_rows if isinstance(row, dict)),
    )


def _same_number(a: float, b: float) -> bool:
    return math.isclose(
        a, b, rel_tol=SEEN_NUMBER_TOLERANCE, abs_tol=SEEN_NUMBER_TOLERANCE
    )


def _derivations(a: float, b: float) -> Iterable[float]:
    """The numbers a change column beside `a` and `b` can show.

    A difference, a ratio, a relative change (`a / b - 1`, the same value as
    `(a - b) / b`) and the difference and relative change in points or percent.
    The ratios need `b != 0`; both orders are tried by the caller.
    """
    yield a - b
    yield (a - b) * 100
    if b != 0:
        yield a / b
        yield a / b - 1
        yield (a / b - 1) * 100


def _derived_from_covered(
    numbers: tuple[float, ...], index: int, covered: Sequence[bool]
) -> bool:
    """`numbers[index]` equals a derivation of two other numbers of the row that
    the seen row covers. One level only: a derived number derives nothing."""
    target = numbers[index]
    positions = [at for at, ok in enumerate(covered) if ok]
    return any(
        _same_number(target, derived)
        for first in positions
        for second in positions
        if first != second
        for derived in _derivations(numbers[first], numbers[second])
    )


def _row_covered_by(row: _RowParts, seen: _RowParts) -> bool:
    """Every label of `row` is among `seen`'s, every number matches one of them.

    A number that matches none still counts when it is a derivation of two
    numbers of the row that do (a change beside the values it compares).
    """
    labels, numbers = row
    seen_labels, seen_numbers = seen
    if not labels <= seen_labels:
        return False
    covered = [
        any(_same_number(number, other) for other in seen_numbers) for number in numbers
    ]
    if all(covered):
        return True
    return all(
        ok or _derived_from_covered(numbers, at, covered)
        for at, ok in enumerate(covered)
    )


def _relabelable(seen: _RowParts) -> bool:
    """A seen row whose numbers identify it well enough to stand for a row that
    only carries another label: two numbers or more, or one that is not small."""
    numbers = seen[1]
    return len(numbers) >= 2 or (len(numbers) == 1 and abs(numbers[0]) >= 1)


def _numbers_all_found(
    numbers: tuple[float, ...], seen_numbers: tuple[float, ...]
) -> bool:
    """Each of `numbers` matches a different one of `seen_numbers` (a multiset)."""
    free = list(seen_numbers)
    for number in numbers:
        for at, other in enumerate(free):
            if _same_number(number, other):
                del free[at]
                break
        else:
            return False
    return True


class _SeenRows:
    """The rows the model has read, and the test for a result against them.

    A result is seen when it has no rows or each of its rows is covered by one
    row the model read: the same labels (and perhaps more) next to the same
    numbers, where a number may also be a difference, ratio or change of two
    others of the row. Numbers or labels the model never read, and a number
    moved onto another row's label, are not covered. A row with a label no seen
    row carries is covered when its numbers are those of exactly one seen row
    (the same figures under a new name). Rows are indexed by label so a row
    with labels is only compared with the rows that carry one of them.
    """

    def __init__(self) -> None:
        self._exact: set[str] = set()
        self._rows: set[_RowParts] = set()
        self._by_label: dict[object, list[_RowParts]] = {}
        # Seen numbers in order, each with its row; rebuilt when rows are added.
        self._numbers: list[float] = []
        self._number_rows: list[_RowParts] = []
        self._index_current = True

    def add(self, result: _ResultRows) -> None:
        self._exact.add(result.exact)
        for row in result.rows:
            if row in self._rows:
                continue
            self._rows.add(row)
            self._index_current = False
            for label in row[0]:
                self._by_label.setdefault(label, []).append(row)

    def covers(self, result: _ResultRows) -> bool:
        if not result.rows:
            return True
        if (
            len(result.rows) > ROW_COVERAGE_MAX_RESULT_ROWS
            or len(self._rows) > ROW_COVERAGE_MAX_SEEN_ROWS
        ):
            # Too big to scan row by row: the whole result's values must match
            # a result the model read, as the check was before row coverage.
            return result.exact in self._exact
        return all(self._row_seen(row) for row in result.rows)

    def _row_seen(self, row: _RowParts) -> bool:
        if row in self._rows:
            return True
        labels = row[0]
        if not labels:
            candidates: Iterable[_RowParts] = self._rows
        else:
            lists = [self._by_label.get(label) for label in labels]
            found_lists = [found for found in lists if found is not None]
            if len(found_lists) < len(lists):
                # A label no seen row carries: the figures may be a seen row's
                # under a new name. (When every label is known, only a seen row
                # that carries them all can cover it.)
                return self._relabelled_seen(row)
            shortest = min(found_lists, key=len)
            candidates = shortest
        return any(_row_covered_by(row, seen) for seen in candidates)

    def _relabelled_seen(self, row: _RowParts) -> bool:
        """The row's numbers are all in exactly one seen row, whatever its labels."""
        numbers = row[1]
        if not numbers:
            return False
        if not self._index_current:
            pairs = sorted(
                ((number, seen) for seen in self._rows for number in seen[1]),
                key=lambda pair: pair[0],
            )
            self._numbers = [number for number, _seen in pairs]
            self._number_rows = [seen for _number, seen in pairs]
            self._index_current = True
        # Rows holding the first number (within the match tolerance), then the
        # rest of the numbers are checked on those.
        first = numbers[0]
        if not math.isfinite(first):
            return False
        reach = 2 * SEEN_NUMBER_TOLERANCE * max(abs(first), 1.0)
        low = bisect.bisect_left(self._numbers, first - reach)
        high = bisect.bisect_right(self._numbers, first + reach)
        matching: set[_RowParts] = set()
        for seen in self._number_rows[low:high]:
            if seen in matching or not _relabelable(seen):
                continue
            if _numbers_all_found(numbers, seen[1]):
                matching.add(seen)
                if len(matching) > 1:
                    return False  # the label could belong to either
        return len(matching) == 1


def _result_values(run: dict[str, object]) -> str:
    """A result's values in order, ignoring column names.

    The whole-result comparison the large-result fallback uses.
    """
    rows = run.get("result_rows")
    all_rows = rows if isinstance(rows, list) else []
    return json.dumps(
        [
            [_model_value(value) for value in row.values()]
            for row in all_rows
            if isinstance(row, dict)
        ],
        default=str,
    )


def _model_payload(
    run: dict[str, object], *, dialect: Dialect = Dialect.POSTGRESQL
) -> dict[str, object]:
    """What the model reads back from `run_sql`: the control arm's shape, plus
    the totals of the columns that add up when the result lists groups."""
    if "tool_error" in run:
        return {"error": run["tool_error"]}
    rows = run.get("result_rows")
    all_rows = rows if isinstance(rows, list) else []
    shown = all_rows[:MODEL_ROW_CAP]
    formats = run.get("formats")
    declared = formats if isinstance(formats, dict) and formats else None
    if declared:
        # The model declared what its columns are; EtchBI writes each display
        # form from the raw value, so the model quotes it instead of converting.
        shown = with_display(shown, declared)
    totals = run.get("column_totals")
    shares = run.get("share_columns")
    if isinstance(totals, dict) and totals and isinstance(shares, list) and shares:
        # A result that lists every group: each row carries its share of the total.
        shown = with_shares(shown, totals, shares)
    payload: dict[str, object] = {
        "row_count": len(all_rows),
        "truncated": len(all_rows) > MODEL_ROW_CAP,
        "rows": [_model_row(row) for row in shown],
    }
    if isinstance(totals, dict) and totals:
        # A result that lists groups carries the totals of its columns that add
        # up, over all rows: the model quotes them instead of adding rows. Rows
        # cut by LIMIT or HAVING are some of the groups, and their totals say so.
        key = (
            "totals_of_all_rows"
            if covers_every_group(dialect.inspection_sql(str(run.get("sql") or "")))
            else "totals_of_returned_rows_only"
        )
        payload[key] = totals_with_display(totals, declared) if declared else totals
    return payload


def _model_row(row: object) -> dict[str, object]:
    if not isinstance(row, dict):
        return {}
    return {key: _model_value(value) for key, value in row.items()}


def _model_value(value: object) -> object:
    if isinstance(value, Decimal):
        return plain_number(value)
    if hasattr(value, "isoformat"):
        return value.isoformat()  # type: ignore[no-any-return, attr-defined]
    return value


def _with_population_note(
    summary: str, views: list[tuple[str, str]], *, dialect: Dialect = Dialect.POSTGRESQL
) -> str:
    """The receipt, naming the views that count different rows (RB-11).

    `views` is `(title, sql)` for every view the report has after the change.
    For the user only: whether that was meant is not EtchBI's to judge.
    """
    indexed = [(str(index), sql) for index, (_title, sql) in enumerate(views)]
    differing = views_counting_different_rows(indexed, dialect=dialect)
    if not differing:
        return summary
    titles = ", ".join(f'"{views[int(index)][0]}"' for index in differing)
    return f"{summary} · Counts different rows from the other views: {titles}"


def _views_after_edit(
    views: Mapping[str, EditableView], edit: ReportEditToApply
) -> list[tuple[str, str]]:
    """`(title, sql)` of every view the report keeps after `edit`."""
    changes = {change.view_id: change for change in edit.changes if change.view_id}
    kept: list[tuple[str, str]] = []
    for view_id, view in views.items():
        change = changes.get(view_id)
        if change is not None and change.action == "remove":
            continue
        title = (change.title if change is not None else None) or view.title
        sql = (change.sql if change is not None else None) or view.sql
        kept.append((title, sql))
    kept.extend(
        (change.title or "", change.sql or "")
        for change in edit.changes
        if change.action == "add"
    )
    return kept


def _tool_result(tool_use_id: str, payload: object) -> dict[str, Any]:
    return {
        "toolResult": {
            "toolUseId": tool_use_id,
            "content": [{"json": json.loads(json.dumps(payload, default=str))}],
        }
    }


def _follow_ups(raw: object) -> list[dict[str, object]]:
    """Up to three follow-up chips from questions (or `{label, prefill}` pairs)."""
    if not isinstance(raw, list):
        return []
    items: list[dict[str, object]] = []
    for entry in raw:
        if isinstance(entry, str):
            label = prefill = entry.strip()
        elif isinstance(entry, dict):
            label = str(entry.get("label") or entry.get("prefill") or "").strip()
            prefill = str(entry.get("prefill") or label).strip()
        else:
            continue
        if label and prefill:
            items.append({"label": label, "prefill": prefill})
        if len(items) >= MAX_FOLLOW_UPS:
            break
    return items


def _model_failure(exc: Exception) -> tuple[str, str]:
    """The user copy and `terminal_reason` for an exception that ended the turn.

    Only a model-call failure whose cause is known gets its own copy; anything
    else keeps the generic message and the `error` reason.
    """
    if isinstance(exc, ModelRequestRejected):
        return MODEL_REJECTED_TURN_MESSAGE, "model_rejected"
    if isinstance(exc, ModelTransientError):
        return MODEL_UNAVAILABLE_TURN_MESSAGE, "model_unavailable"
    return FAILED_TURN_MESSAGE, "error"


def _is_retryable_model_timeout(exc: Exception) -> bool:
    return exc.__class__.__name__ in {
        "ConnectionClosedError",
        "ConnectTimeoutError",
        "EndpointConnectionError",
        "ReadTimeoutError",
    }
