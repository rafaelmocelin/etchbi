"""Update reading: rewrite a view's Reading for another selection (ADR 0024).

A Reading is text the model wrote for what the view showed at the time
(`reading_label`). When the selection moves (another period, a population
filter) the text no longer matches, and an editor can ask for a new one. That is
the one step after a report is built that calls the model again: one call with
the view's SQL as it ran and its rows, answering with `submit_reading`. Only the
Reading is rewritten. A view's title names what it measures and how it is cut,
never the period (the Period control and the Reading's label show that), so it
stays as it is.

Nothing here judges the rewritten text; only a missing `submit_reading` call
goes back to the model, once.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

import sqlalchemy as sa

from backend.agents.model_client import SupportsInsightInvoke, ToolCall
from backend.api.operation_summary import timeline_item
from backend.context.answer_context import AnswerContextRequest, compile_answer
from backend.context.history import totals_line
from backend.context.knowledge import AuthorizedDatasetKnowledge
from backend.models.schema import Dashboard, dashboards_table, pins_table
from backend.observability.purposes import UPDATE_READING
from backend.query.additive_columns import column_totals, covers_every_group
from backend.query.period_slots import PeriodWindow
from backend.shared.db import metadata_session
from backend.shared.errors import OperationStateConflictError, ReadingUpdateFailed
from backend.shared.jsonable import json_safe
from backend.shared.text import category_label
from backend.storage.dashboard_operations import (
    OperationRecord,
    ReadingUpdatedOp,
    record_operation_in_session,
)

__all__ = [
    "MAX_ROWS",
    "READING_INSTRUCTION",
    "SUBMIT_READING_TOOL",
    "SavedReading",
    "WrittenReading",
    "period_in_words",
    "reading_request",
    "save_reading",
    "selection_in_words",
    "window_in_words",
    "write_reading",
]

#: Rows of the view's result the model reads.
MAX_ROWS = 50
READING_INSTRUCTION = (
    "Write a new Reading for the selection above. Name its period and previous "
    "period, not the ones the current Reading names. The Reading is one or two "
    "sentences with the finding and its context, using only these rows. Quote "
    "the totals of all rows when they are given; do not add rows yourself."
)
READING_REMINDER = "Finish by calling submit_reading with the new Reading."

SUBMIT_READING_TOOL: dict[str, Any] = {
    "toolSpec": {
        "name": "submit_reading",
        "description": (
            "Submit the rewritten Reading of this report view: one or two "
            "sentences with the finding and its context."
        ),
        "inputSchema": {
            "json": {
                "type": "object",
                "properties": {"reading": {"type": "string"}},
                "required": ["reading"],
            }
        },
    }
}


@dataclass(frozen=True, slots=True)
class WrittenReading:
    reading: str


@dataclass(frozen=True, slots=True)
class SavedReading:
    title: str
    reading: str
    reading_label: dict[str, object]
    operation: OperationRecord


def period_in_words(start: date, end: date) -> str:
    """`[start, end)` as a reader names it: "July 2026", "June to August 2026",
    or "3 Jul 2026 to 9 Jul 2026" when it is not whole months."""
    if start.day == 1 and end.day == 1 and end > start:
        last = end - timedelta(days=1)
        if (start.year, start.month) == (last.year, last.month):
            return start.strftime("%B %Y")
        if start.year == last.year:
            return f"{start.strftime('%B')} to {last.strftime('%B %Y')}"
        return f"{start.strftime('%B %Y')} to {last.strftime('%B %Y')}"
    last = end - timedelta(days=1)
    first = f"{start.day} {start.strftime('%b %Y')}"
    return f"{first} to {last.day} {last.strftime('%b %Y')}"


def window_in_words(window: PeriodWindow) -> str:
    """The selected period against its previous period, in words."""
    return (
        f"{period_in_words(window.start, window.end)}, compared with "
        f"{period_in_words(window.previous_start, window.previous_end)}"
    )


def selection_in_words(
    window: PeriodWindow | None,
    filters: Sequence[tuple[str, Sequence[str | None]]],
) -> str:
    """The selection the view was run for, as text the model can read."""
    lines: list[str] = []
    if window is not None:
        lines.append(
            f"Period: {period_in_words(window.start, window.end)} "
            f"({window.start.isoformat()} to {window.end.isoformat()}, end exclusive)"
        )
        lines.append(
            "Previous period: "
            f"{period_in_words(window.previous_start, window.previous_end)} "
            f"({window.previous_start.isoformat()} to "
            f"{window.previous_end.isoformat()}, end exclusive)"
        )
    else:
        lines.append("Period: this view is not filtered by period")
    if filters:
        lines.append(
            "Filters: "
            + "; ".join(
                f"{column} = {', '.join(map(category_label, values))}"
                for column, values in filters
            )
        )
    else:
        lines.append("Filters: none")
    return "\n".join(lines)


def reading_request(
    *,
    title: str,
    reading: str | None,
    selection: str,
    sql: str,
    rows: Sequence[Mapping[str, object]],
    written_for: str | None = None,
) -> str:
    """The request: the selection and its rows first, then the text to replace.

    The current title and Reading come last. The Reading is said to be written
    for another selection, so the new text names the selected periods rather
    than repeating the old ones; the title is shown for context and stays.
    Totals of the additive columns over all rows (not only the rows shown) come
    with the rows, so the Reading quotes them instead of adding rows.
    """
    shown = list(rows)[:MAX_ROWS]
    columns = list(shown[0].keys()) if shown else []
    totals = column_totals(sql, rows)
    table = [" | ".join(columns)]
    table.extend(
        " | ".join("" if row.get(c) is None else str(row.get(c)) for c in columns)
        for row in shown
    )
    note = (
        f"\n({len(rows)} rows; the first {MAX_ROWS} are shown)"
        if len(rows) > MAX_ROWS
        else ""
    )
    totals_text = (
        f"\n{totals_line(totals, every_group=covers_every_group(sql))}"
        if totals
        else ""
    )
    written = (
        f"The current Reading was written for {written_for}; it describes that "
        "selection, not this one."
        if written_for
        else "The current Reading was written for another selection."
    )
    return (
        f"Selection to write for:\n{selection}\n\n"
        f"Rows for this selection:\n" + "\n".join(table) + note + totals_text + "\n\n"
        f"SQL as run:\n{sql}\n\n"
        f"{written}\n"
        f"View title (it stays as it is): {title}\n"
        f"Current Reading: {reading or '(none)'}\n\n"
        f"{READING_INSTRUCTION}"
    )


async def write_reading(
    *,
    client: SupportsInsightInvoke,
    workspace_id: uuid.UUID,
    dataset: AuthorizedDatasetKnowledge,
    request: str,
) -> WrittenReading:
    """One model call (a reminder if it forgot the tool): the new Reading.

    The context is the answer skill plus the Dataset capsule, with no history and
    no Working surface, so the stable prefix is cached as in chat.
    """
    compiled = compile_answer(
        AnswerContextRequest(
            workspace_id=str(workspace_id),
            dataset=dataset,
            current_request=request,
        )
    )
    setter = getattr(client, "set_tool_config", None)
    if callable(setter):
        setter({"tools": [SUBMIT_READING_TOOL]})
    manifest_setter = getattr(client, "set_context_manifest", None)
    if callable(manifest_setter):
        manifest_setter(
            compiled.manifest.model_dump(mode="json"), compiled.manifest.policy_version
        )
    messages = list(compiled.messages)
    for attempt in range(2):
        response = await client.invoke_turn(
            system=compiled.system, messages=messages, purpose=UPDATE_READING
        )
        written = _submitted(response.tool_calls)
        if written is not None:
            return written
        if attempt == 0:
            messages.append(
                {
                    "role": "assistant",
                    "content": [{"text": response.text.strip() or "(no response)"}],
                }
            )
            messages.append({"role": "user", "content": [{"text": READING_REMINDER}]})
    raise ReadingUpdateFailed(ReadingUpdateFailed.USER_MESSAGE)


def _submitted(tool_calls: Sequence[ToolCall]) -> WrittenReading | None:
    for call in tool_calls:
        if call.name != "submit_reading":
            continue
        payload = call.input if isinstance(call.input, dict) else {}
        reading = payload.get("reading")
        if isinstance(reading, str) and reading.strip():
            return WrittenReading(reading=reading.strip())
    return None


async def save_reading(
    workspace_id: uuid.UUID,
    *,
    dashboard_id: uuid.UUID,
    tile_id: uuid.UUID,
    written: WrittenReading,
    label: dict[str, object],
) -> SavedReading:
    """Write the new Reading and its label onto the pin, in one transaction.

    The pin is updated in place (only text changes, never SQL, so no Kept Answer
    version). The title is kept. One undoable `reading_updated` operation
    records the Reading and label before and after.
    """
    async with metadata_session() as session:
        # The dashboard row serializes operations on it (the `seq` of the
        # operation row is computed under this lock).
        dashboard = (
            await session.execute(
                sa.select(Dashboard)
                .where(
                    dashboards_table.c.workspace_id == workspace_id,
                    dashboards_table.c.id == dashboard_id,
                    dashboards_table.c.soft_deleted_at.is_(None),
                )
                .with_for_update()
            )
        ).scalar_one()
        row = (
            await session.execute(
                sa.select(
                    pins_table.c.title,
                    pins_table.c.prose,
                    pins_table.c.reading_label,
                )
                .where(
                    pins_table.c.workspace_id == workspace_id,
                    pins_table.c.id == tile_id,
                    pins_table.c.soft_deleted_at.is_(None),
                )
                .with_for_update()
            )
        ).one_or_none()
        if row is None:
            raise OperationStateConflictError("This view is no longer available.")
        title = row.title
        await session.execute(
            sa.update(pins_table)
            .where(
                pins_table.c.workspace_id == workspace_id,
                pins_table.c.id == tile_id,
            )
            .values(
                prose=written.reading,
                reading_label=json_safe(label),
            )
        )
        operation = ReadingUpdatedOp(
            tile_id=str(tile_id),
            tile_title=title,
            previous_title=row.title,
            new_title=title,
            previous_prose=row.prose,
            new_prose=written.reading,
            previous_label=row.reading_label,
            new_label=label,
        )
        record = await record_operation_in_session(
            session,
            workspace_id,
            dashboard_id,
            operation,
            summary=timeline_item(operation),
            source="ai",
            conversation_id=dashboard.authoring_conversation_id,
            turn_id=None,
        )
        await session.commit()
    return SavedReading(
        title=title,
        reading=written.reading,
        reading_label=label,
        operation=record,
    )
