"""Plain conversation history, for the product and for the evaluation harness.

Every setup that runs a later turn gets the same history: each earlier user
question, then the earlier Answer as text - the answer markdown, the designated
SQL, and up to 50 rows of that SQL's result. Earlier tool calls and
intermediate query results are not carried over. This is a pure function of the
earlier turns so the direct-model setup and EtchBI render the same thing.

Chat reads its history from stored turns (`history_turns_from_stored`) and keeps
the last `HISTORY_TURN_LIMIT` exchanges within `HISTORY_CHAR_BUDGET` characters
(`select_history_turns`), dropping the oldest first.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from backend.query.additive_columns import covers_every_group
from backend.query.display_values import (
    totals_with_display,
    with_display,
    with_shares,
)

HISTORY_ROW_CAP = 50
#: The most recent exchanges chat carries, and the characters they may use.
HISTORY_TURN_LIMIT = 10
HISTORY_CHAR_BUDGET = 24_000


@dataclass(frozen=True)
class HistorySql:
    """One designated query with its re-run result (one view for a report)."""

    sql: str
    rows: Sequence[dict[str, Any]] = field(default_factory=list)
    row_count: int | None = None
    title: str | None = None
    reading: str | None = None
    error: str | None = None
    #: Totals of the additive columns over all rows (`query/additive_columns`),
    #: when the result lists groups. The harness's history carries none.
    totals: Mapping[str, float] | None = None
    #: The column formats the model declared for this result (`run_sql`
    #: `formats`): rows and totals print with their display strings. The
    #: harness's history declares none.
    formats: Mapping[str, str] | None = None
    #: The total columns whose rows carry a `(share of total)` string, decided
    #: over all rows when the query ran (`additive_columns.share_columns`).
    share_columns: Sequence[str] | None = None


@dataclass(frozen=True)
class HistoryTurn:
    """A finished earlier turn: the user's question and the model's Answer.

    `answer_markdown` is the question answer's text. For a report it is empty
    and each view carries its title, SQL, and reading.
    """

    question: str
    answer_markdown: str = ""
    queries: Sequence[HistorySql] = field(default_factory=list)


def totals_line(totals: Mapping[str, object], *, every_group: bool = True) -> str:
    """The totals as every surface prints them next to a result's rows.

    A query cut by `LIMIT`, `OFFSET` or `HAVING` returns some of the groups, so
    its totals are named as the returned rows' only: read as the total of
    everything, a top-5 sum becomes "all FTDs".
    """
    label = (
        "Totals of all rows: "
        if every_group
        else "Totals of the returned rows only (the query leaves other groups out): "
    )
    return label + json.dumps(totals, ensure_ascii=False)


def _rows_block(query: HistorySql, row_cap: int) -> str:
    if query.error:
        return f"Result: the query failed when re-run ({query.error})."
    total = query.row_count if query.row_count is not None else len(query.rows)
    shown = list(query.rows)[:row_cap]
    if not shown:
        return "Result: 0 rows."
    if total > len(shown):
        header = f"Result (first {len(shown)} of {total} rows):"
    else:
        noun = "row" if total == 1 else "rows"
        header = f"Result ({total} {noun}):"
    totals: Mapping[str, object] | None = query.totals
    if query.formats:
        # The store writes decimals as text, so numeric strings count here.
        shown = with_display(shown, query.formats, numeric_text=True)
        if totals:
            totals = totals_with_display(totals, query.formats, numeric_text=True)
    if query.totals and query.share_columns:
        shown = with_shares(shown, query.totals, query.share_columns, numeric_text=True)
    body = json.dumps(shown, ensure_ascii=False, default=str)
    block = f"{header}\n```json\n{body}\n```"
    if not totals:
        return block
    every_group = covers_every_group(query.sql)
    return f"{block}\n{totals_line(totals, every_group=every_group)}"


def _query_block(query: HistorySql, row_cap: int) -> str:
    return f"SQL:\n```sql\n{query.sql.strip()}\n```\n{_rows_block(query, row_cap)}"


def render_answer(turn: HistoryTurn, *, row_cap: int = HISTORY_ROW_CAP) -> str:
    """Render an earlier Answer as the text the next turn's model reads."""
    parts: list[str] = []
    if turn.answer_markdown.strip():
        parts.append(turn.answer_markdown.strip())
    for query in turn.queries:
        block = _query_block(query, row_cap)
        if query.title is not None:
            heading = [f"### {query.title}"]
            if query.reading:
                heading.append(query.reading.strip())
            block = "\n".join([*heading, block])
        parts.append(block)
    return "\n\n".join(parts)


def render_history_messages(
    turns: Sequence[HistoryTurn],
    *,
    row_cap: int = HISTORY_ROW_CAP,
) -> list[dict[str, Any]]:
    """Plain user/assistant messages for the earlier turns, oldest first."""
    messages: list[dict[str, Any]] = []
    for turn in turns:
        messages.append({"role": "user", "content": [{"text": turn.question}]})
        messages.append(
            {
                "role": "assistant",
                "content": [{"text": render_answer(turn, row_cap=row_cap)}],
            }
        )
    return messages


def select_history_turns(
    turns: Sequence[HistoryTurn],
    *,
    limit: int = HISTORY_TURN_LIMIT,
    char_budget: int = HISTORY_CHAR_BUDGET,
    row_cap: int = HISTORY_ROW_CAP,
) -> tuple[list[HistoryTurn], int]:
    """The newest exchanges that fit, oldest dropped first, plus how many dropped.

    The newest exchange is always kept: a follow-up ("same period", "that
    region") is meaningless without it, and its rows are already capped.
    """
    kept: list[HistoryTurn] = []
    used = 0
    for turn in reversed(turns):
        if len(kept) >= max(1, limit):
            break
        size = len(turn.question) + len(render_answer(turn, row_cap=row_cap))
        if kept and used + size > char_budget:
            break
        kept.append(turn)
        used += size
    kept.reverse()
    return kept, len(turns) - len(kept)


class StoredTurn(Protocol):
    """The part of a stored conversation turn the history renderer reads."""

    @property
    def role(self) -> str: ...

    @property
    def content(self) -> str | None: ...

    @property
    def sql_runs(self) -> list[dict[str, object]]: ...


def history_turns_from_stored(turns: Sequence[StoredTurn]) -> list[HistoryTurn]:
    """Pair each stored user question with the Answer that followed it.

    A question with no answer after it is skipped so the messages keep
    alternating user/assistant, and an answer with neither text nor a query has
    nothing to carry.
    """
    exchanges: list[HistoryTurn] = []
    pending_question: str | None = None
    for turn in turns:
        if turn.role == "user":
            pending_question = turn.content or ""
            continue
        if pending_question is None:
            continue
        sql = _answer_sql(turn.sql_runs)
        answer = (turn.content or "").strip()
        if answer or sql is not None:
            exchanges.append(
                HistoryTurn(
                    question=pending_question,
                    answer_markdown=answer,
                    queries=[sql] if sql is not None else [],
                )
            )
        pending_question = None
    return exchanges


def _answer_sql(sql_runs: Sequence[dict[str, object]]) -> HistorySql | None:
    """The query an earlier Answer stood behind, with its stored rows.

    The run marked `designated`; for turns stored before that mark existed, the
    last run that returned rows, else the last that did not fail.
    """
    run = next((item for item in sql_runs if item.get("designated") is True), None)
    if run is None:
        succeeded = [item for item in sql_runs if not _failed(item)]
        run = next(
            (item for item in reversed(succeeded) if _row_count(item) > 0),
            succeeded[-1] if succeeded else None,
        )
    if run is None or not str(run.get("sql") or "").strip():
        return None
    sample = run.get("result_sample")
    rows = (
        [dict(row) for row in sample if isinstance(row, dict)]
        if isinstance(sample, list)
        else []
    )
    row_count = run.get("row_count")
    totals = run.get("column_totals")
    formats = run.get("formats")
    shares = run.get("share_columns")
    return HistorySql(
        sql=str(run["sql"]),
        rows=rows,
        row_count=row_count if isinstance(row_count, int) else None,
        totals=totals if isinstance(totals, dict) and totals else None,
        formats=formats if isinstance(formats, dict) and formats else None,
        share_columns=shares if isinstance(shares, list) and shares else None,
    )


def _failed(run: dict[str, object]) -> bool:
    return bool(run.get("tool_error") or run.get("error_code") or run.get("error"))


def _row_count(run: dict[str, object]) -> int:
    value = run.get("row_count")
    return value if isinstance(value, int) else 0
