"""Apply an accepted `edit_report` call to the conversation's report atomically.

The answer loop has already run every added or changed view for the edit's
window (that is its mechanical acceptance), so each change arrives with the
rows it needs. This module only saves and places them, mirroring
`reports.build.build_report`:

- an **add** becomes a new Pin at the end of the report, below the lowest item,
  sized for its widget; no existing item moves;
- an **update** becomes a new Pin that takes over the old item's slot (`i`
  replaced, `x/y/w/h` and `user_placed` kept); fields it does not give are
  copied from the old Pin, and a title a person renamed by hand is kept;
- a **remove** takes the item off the layout (its Pin is not deleted);
- `title` renames the report and `period` sets the Period control;
- one `report_edited` Dashboard operation records the layout, period and title
  before and after, so undo restores the earlier report.

Views the edit does not name are not touched. No model call, no judgment of
the views.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import sqlalchemy as sa

from backend.api.operation_summary import timeline_item
from backend.api.plan_layout import compute_plan_layout, layout_family
from backend.models.schema import (
    Dashboard,
    Pin,
    dashboard_operations_table,
    dashboards_table,
    pins_table,
)
from backend.query.breakdown_slots import has_breakdown_slot
from backend.reports.persist import default_pin_skill_version, persist_pin_in_session
from backend.reports.reading_result import with_reading_result
from backend.reports.titles import title_overrides
from backend.reports.view_run import ReportEditToApply, ViewChange
from backend.shared.db import metadata_session
from backend.shared.errors import ReportBuildRefused
from backend.storage.dashboard_operations import (
    OperationRecord,
    ReportEditedOp,
    get_operation,
    hand_renamed_tiles,
    record_operation_in_session,
)
from backend.storage.dashboards import StoredDashboard, to_stored_dashboard
from backend.storage.pins import PinDraft, StoredPin, to_stored_pin
from backend.widgets.from_result import widget_from_result
from backend.widgets.registry import CATALOG_VERSION

__all__ = [
    "EditedReport",
    "apply_report_edit",
    "chart_suggestion_from_spec",
]

_TITLE_CAP = 200


@dataclass(frozen=True, slots=True)
class EditedReport:
    dashboard: StoredDashboard
    pins: list[StoredPin]
    operation: OperationRecord


_REQUEST_FORMATS = frozenset({"number", "currency", "percent", "points"})


def _keep_format(chart: dict[str, object], key: str, fmt: object) -> None:
    """Carry a stored format the request vocabulary can say (not `compact`)."""
    if isinstance(fmt, str) and fmt in _REQUEST_FORMATS:
        chart[key] = fmt


def _keep_labels(chart: dict[str, object], names: list[object]) -> None:
    """Carry the names a stored widget shows, aligned with its measures.

    ``""`` stands for a measure with no stored name; when none has one there is
    nothing to carry.
    """
    kept = [name.strip() if isinstance(name, str) else "" for name in names]
    if any(kept):
        chart["labels"] = kept


def _series_names(spec: dict[str, object]) -> list[object]:
    items = spec.get("items")
    first = items[0] if isinstance(items, list) and items else None
    entries = (first or {}).get("series", []) if isinstance(first, dict) else []
    return [
        entry.get("name")
        for entry in entries
        if isinstance(entry, dict) and isinstance(entry.get("value_key"), str)
    ]


def chart_suggestion_from_spec(spec: object) -> dict[str, object] | None:
    """The chart suggestion that redraws `spec`'s kind of widget over new rows.

    An update that re-runs a view without naming a chart keeps how the view was
    drawn: the suggestion is read back from the stored widget's binding keys,
    and the model's `note` is carried as written. `widget_from_result` falls
    back to the shape of the result when a named column is gone.
    """
    chart = _chart_suggestion(spec)
    if chart is None:
        return None
    assert isinstance(spec, dict)
    note = spec.get("note")
    if isinstance(note, str) and note.strip():
        chart["note"] = note.strip()
    return chart


def _chart_suggestion(spec: object) -> dict[str, object] | None:
    if not isinstance(spec, dict):
        return None
    widget = spec.get("widget")
    if widget == "single_number":
        value_key = spec.get("value_key")
        if not isinstance(value_key, str):
            return None
        cards = [
            card
            for card in spec.get("cards") or []
            if isinstance(card, dict) and isinstance(card.get("value_key"), str)
        ]
        chart: dict[str, object] = {
            "type": "number",
            "y": [value_key, *(card["value_key"] for card in cards)],
        }
        # One comparison column per card, aligned with `y` ("" for a card with
        # none). A lone headline comparison stays the plain column it always was.
        compares: list[str] = []
        labels: list[str] = []
        card_comparisons = [card.get("comparison") for card in cards]
        for comparison in (spec.get("comparison"), *card_comparisons):
            if isinstance(comparison, dict) and isinstance(
                comparison.get("baseline_key"), str
            ):
                compares.append(comparison["baseline_key"])
                label = comparison.get("label")
                # The stored label is what the card says it compares with; older
                # cards said "vs previous", which names nothing and is not carried.
                if isinstance(label, str) and label.strip().lower() != "vs previous":
                    labels.append(label.strip())
            else:
                compares.append("")
        if any(compares):
            chart["compare"] = compares if any(compares[1:]) else compares[0]
            if labels:
                chart["compare_label"] = labels[0]
        _keep_format(chart, "y_format", spec.get("format"))
        # The names the cards carry, so a redraw keeps them. A lone card is
        # named by the view's title, which is not a measure name.
        if cards:
            _keep_labels(
                chart, [spec.get("label"), *(card.get("label") for card in cards)]
            )
        return chart
    if widget == "time_trend":
        x_key = spec.get("x_key")
        pivot = spec.get("pivot")
        if (
            isinstance(pivot, dict)
            and isinstance(x_key, str)
            and isinstance(pivot.get("group_key"), str)
            and isinstance(pivot.get("value_key"), str)
        ):
            # One line per group value: the request names the group column, so a
            # redraw over new rows re-derives the lines from them.
            pivoted: dict[str, object] = {
                "type": "line",
                "x": x_key,
                "y": [pivot["value_key"]],
                "series": pivot["group_key"],
            }
            _keep_format(pivoted, "y_format", spec.get("y_format"))
            return pivoted
        series = spec.get("series")
        series_list = series if isinstance(series, list) else [series]
        keys = [
            item["value_key"]
            for item in series_list
            if isinstance(item, dict) and isinstance(item.get("value_key"), str)
        ]
        if not isinstance(x_key, str) or not keys:
            return None
        line: dict[str, object] = {"type": "line", "x": x_key, "y": keys}
        _keep_format(line, "y_format", spec.get("y_format"))
        _keep_labels(
            line,
            [
                item.get("name")
                for item in series_list
                if isinstance(item, dict) and isinstance(item.get("value_key"), str)
            ],
        )
        return line
    if widget == "ranked_breakdown":
        label_key = spec.get("label_key")
        keys = []
        if isinstance(spec.get("value_key"), str):
            keys = [spec["value_key"]]
        else:
            items = spec.get("items")
            first = items[0] if isinstance(items, list) and items else None
            for entry in (
                (first or {}).get("series", []) if isinstance(first, dict) else []
            ):
                if isinstance(entry, dict) and isinstance(entry.get("value_key"), str):
                    keys.append(entry["value_key"])
        if not isinstance(label_key, str) or not keys:
            return None
        bar: dict[str, object] = {"type": "bar", "x": label_key, "y": keys}
        if len(keys) == 1:
            comparison = spec.get("comparison")
            if isinstance(comparison, dict) and isinstance(
                comparison.get("baseline_key"), str
            ):
                bar["compare"] = comparison["baseline_key"]
                name = comparison.get("name")
                if isinstance(name, str) and name.strip():
                    bar["compare_label"] = name.strip()
            if isinstance(spec.get("detail_key"), str):
                bar["detail"] = spec["detail_key"]
                _keep_format(bar, "detail_format", spec.get("detail_format"))
                if spec.get("detail_signed") is True:
                    bar["detail_sign"] = True
        _keep_format(bar, "y_format", spec.get("value_format"))
        _keep_labels(
            bar,
            [spec.get("x_label")] if len(keys) == 1 else _series_names(spec),
        )
        return bar
    if widget in {"tabular", "pivot_table"}:
        return {"type": "table"}
    return None


async def apply_report_edit(
    workspace_id: uuid.UUID,
    *,
    user_id: uuid.UUID | None,
    conversation_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    dataset_id: uuid.UUID,
    question: str,
    edit: ReportEditToApply,
    semantic_layer_version: str | None = None,
    written_at: datetime | None = None,
    initiating_request_id: uuid.UUID | None = None,
    submission_request_id: uuid.UUID | None = None,
    source_ids: tuple[str, ...] = (),
    expected_version: int | None = None,
) -> EditedReport:
    """Write the edit onto the report. See the module docstring."""
    stamp = (written_at or datetime.now(UTC)).astimezone(UTC)
    label: dict[str, object] = {
        "written_at": stamp.isoformat(),
        **edit.window.as_dict(),
        "filters": [],
    }
    existing_ids = [
        change.view_id
        for change in edit.changes
        if change.action in {"update", "remove"} and change.view_id
    ]

    async with metadata_session() as session:
        row = await session.execute(
            sa.select(Dashboard)
            .where(
                dashboards_table.c.workspace_id == workspace_id,
                dashboards_table.c.id == dashboard_id,
                dashboards_table.c.soft_deleted_at.is_(None),
            )
            .with_for_update()
        )
        model = row.scalar_one()
        idempotency_id = submission_request_id or initiating_request_id
        if idempotency_id is not None:
            prior_rows = await session.execute(
                sa.select(
                    dashboard_operations_table.c.id,
                    dashboard_operations_table.c.payload,
                )
                .where(
                    dashboard_operations_table.c.workspace_id == workspace_id,
                    dashboard_operations_table.c.dashboard_id == dashboard_id,
                    dashboard_operations_table.c.op_type.in_(
                        ("report_built", "report_edited")
                    ),
                )
                .order_by(dashboard_operations_table.c.seq.desc())
            )
            prior_id = next(
                (
                    candidate.id
                    for candidate in prior_rows
                    if isinstance(candidate.payload, dict)
                    and (
                        candidate.payload.get("submission_request_id")
                        or candidate.payload.get("initiating_request_id")
                    )
                    == str(idempotency_id)
                ),
                None,
            )
            if prior_id is not None:
                stored_dashboard = to_stored_dashboard(model)
                await session.rollback()
                prior_operation = await get_operation(workspace_id, prior_id)
                if prior_operation is not None:
                    return EditedReport(
                        dashboard=stored_dashboard,
                        pins=[],
                        operation=prior_operation,
                    )
        if expected_version is not None and int(model.version) != expected_version:
            raise ReportBuildRefused(
                "The report changed while this answer was being added. Ask again "
                "to apply it to the current report."
            )
        previous_layout = [dict(item) for item in (model.layout or [])]
        previous_controls = dict(model.controls) if model.controls else None
        previous_period = (
            previous_controls.get("period") if previous_controls is not None else None
        )
        previous_period = previous_period if isinstance(previous_period, dict) else None
        previous_title = model.title

        on_layout = {str(item.get("i")) for item in previous_layout}
        for view_id in existing_ids:
            if view_id not in on_layout:
                raise ReportBuildRefused(
                    f"View {view_id} was removed from the report while you were "
                    "editing; ask again."
                )
        old_pins: dict[str, Pin] = {}
        if existing_ids:
            pin_rows = await session.execute(
                sa.select(Pin).where(
                    pins_table.c.workspace_id == workspace_id,
                    pins_table.c.id.in_(
                        [uuid.UUID(view_id) for view_id in existing_ids]
                    ),
                    pins_table.c.soft_deleted_at.is_(None),
                )
            )
            old_pins = {str(pin.id): pin for pin in pin_rows.scalars()}
            missing = [view_id for view_id in existing_ids if view_id not in old_pins]
            if missing:
                raise ReportBuildRefused(
                    f"View {missing[0]} is no longer available; ask again."
                )
        renamed = await hand_renamed_tiles(
            session,
            workspace_id,
            dashboard_id,
            [
                change.view_id
                for change in edit.changes
                if change.action == "update" and change.view_id
            ],
        )

        period_json = (
            edit.period.model_dump(mode="json")
            if edit.period is not None
            else previous_period
        )

        layout = [dict(item) for item in previous_layout]
        titles = title_overrides(layout)
        new_pins: list[Pin] = []
        adds: list[tuple[Pin, str]] = []
        recorded: list[dict[str, str]] = []
        for change in edit.changes:
            if change.action == "remove":
                assert change.view_id is not None
                layout = [
                    item for item in layout if str(item.get("i")) != change.view_id
                ]
                recorded.append(
                    {
                        "action": "remove",
                        "view_id": change.view_id,
                        "title": titles.get(
                            change.view_id, old_pins[change.view_id].title
                        ),
                    }
                )
            elif change.action == "update":
                assert change.view_id is not None
                old = old_pins[change.view_id]
                pin = await _update_pin(
                    session,
                    workspace_id,
                    dashboard_id,
                    user_id=user_id,
                    conversation_id=conversation_id,
                    dataset_id=dataset_id,
                    old=old,
                    change=change,
                    keep_title=change.view_id in renamed,
                    period_json=period_json,
                    label=label,
                    stamp=stamp,
                    semantic_layer_version=semantic_layer_version,
                )
                new_pins.append(pin)
                layout = [
                    _replaced_item(item, pin, change)
                    if str(item.get("i")) == change.view_id
                    else item
                    for item in layout
                ]
                recorded.append(
                    {
                        "action": "update",
                        "view_id": change.view_id,
                        "new_view_id": str(pin.id),
                        "title": titles.get(change.view_id, pin.title),
                    }
                )
            else:
                pin = await _add_pin(
                    session,
                    workspace_id,
                    dashboard_id,
                    user_id=user_id,
                    conversation_id=conversation_id,
                    dataset_id=dataset_id,
                    question=question,
                    change=change,
                    period_json=period_json,
                    label=label,
                    stamp=stamp,
                    semantic_layer_version=semantic_layer_version,
                )
                new_pins.append(pin)
                adds.append(
                    (
                        pin,
                        layout_family(
                            str(pin.widget_spec.get("widget", "")), pin.widget_spec
                        ),
                    )
                )
                recorded.append(
                    {"action": "add", "view_id": str(pin.id), "title": pin.title}
                )

        if adds:
            slots = compute_plan_layout(
                [SimpleNamespace(widget_type=family) for _pin, family in adds], layout
            )
            for (pin, _family), slot in zip(adds, slots, strict=True):
                layout.append(
                    {
                        "i": str(pin.id),
                        "x": slot["x"],
                        "y": slot["y"],
                        "w": slot["w"],
                        "h": slot["h"],
                        "user_placed": False,
                    }
                )

        controls: dict[str, Any] = (
            dict(previous_controls) if previous_controls else {"version": 1}
        )
        if edit.period is not None:
            controls["period"] = period_json
        new_title: str | None = None
        if edit.title:
            new_title = edit.title.strip()[:_TITLE_CAP] or None
        if new_title is not None:
            model.title = new_title
        model.layout = layout
        model.controls = controls
        model.version = int(model.version) + 1

        operation = ReportEditedOp(
            changes=recorded,
            previous_layout=previous_layout,
            new_layout=[dict(item) for item in layout],
            previous_period=previous_period,
            new_period=period_json if isinstance(period_json, dict) else None,
            previous_title=previous_title if new_title is not None else None,
            new_title=new_title,
            initiating_request_id=(
                str(initiating_request_id)
                if initiating_request_id is not None
                else None
            ),
            submission_request_id=(
                str(submission_request_id)
                if submission_request_id is not None
                else None
            ),
            source_ids=list(source_ids),
        )
        record = await record_operation_in_session(
            session,
            workspace_id,
            dashboard_id,
            operation,
            summary=timeline_item(operation),
            source="ai",
            conversation_id=conversation_id,
            turn_id=initiating_request_id,
        )
        await session.commit()
        for pin in new_pins:
            await session.refresh(pin)
        await session.refresh(model)
        stored_pins = [to_stored_pin(pin) for pin in new_pins]
        stored_dashboard = to_stored_dashboard(model)

    return EditedReport(dashboard=stored_dashboard, pins=stored_pins, operation=record)


async def _add_pin(
    session: Any,
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    *,
    user_id: uuid.UUID | None,
    conversation_id: uuid.UUID,
    dataset_id: uuid.UUID,
    question: str,
    change: ViewChange,
    period_json: dict[str, Any] | None,
    label: dict[str, object],
    stamp: datetime,
    semantic_layer_version: str | None,
) -> Pin:
    title = (change.title or "").strip()
    rows = list(change.rows or [])
    spec = widget_from_result(rows, change.chart, title)
    if spec is None:
        raise ReportBuildRefused(f"View {title!r} has no rows to draw.")
    pin = await persist_pin_in_session(
        session,
        workspace_id,
        dashboard_id,
        PinDraft(
            dataset_id=dataset_id,
            conversation_id=conversation_id,
            turn_id=None,
            title=title,
            original_question=question,
            sql=change.sql or "",
            widget_spec=spec,
            prose=change.reading or "",
            widget_catalog_version=CATALOG_VERSION,
            skill_version=default_pin_skill_version(),
            created_by=user_id,
            origin="generated",
            semantic_layer_version=semantic_layer_version,
            period_default=period_json,
            reading_label=with_reading_result(
                _label_with_breakdown(label, change.breakdown), rows
            ),
            breakdown=change.breakdown,
        ),
        result_rows=[dict(row) for row in rows],
        layout_hint=None,
        place=False,
    )
    pin.last_refreshed_at = stamp
    return pin


async def _update_pin(
    session: Any,
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    *,
    user_id: uuid.UUID | None,
    conversation_id: uuid.UUID,
    dataset_id: uuid.UUID,
    old: Pin,
    change: ViewChange,
    keep_title: bool,
    period_json: dict[str, Any] | None,
    label: dict[str, object],
    stamp: datetime,
    semantic_layer_version: str | None,
) -> Pin:
    """The new Pin that replaces `old`: the change's fields, the rest copied."""
    title = old.title if keep_title else (change.title or "").strip() or old.title
    sql_changed = change.sql is not None and change.sql != old.sql
    sql = change.sql if change.sql is not None else old.sql
    reading = change.reading if change.reading is not None else old.prose
    # The declaration: the change's; else none when its new SQL drops the
    # `{{breakdown}}` slot; else the view's own.
    if change.breakdown is not None:
        breakdown = change.breakdown
    elif change.sql is not None and not has_breakdown_slot(change.sql):
        breakdown = None
    else:
        breakdown = old.breakdown
    if change.rows is not None:
        chart = change.chart or chart_suggestion_from_spec(old.widget_spec)
        spec = widget_from_result(change.rows, chart, title)
        if spec is None:
            raise ReportBuildRefused(f"View {title!r} has no rows to draw.")
        result_rows: list[dict[str, object]] | None = [dict(row) for row in change.rows]
        refreshed_at: datetime | None = stamp
    else:
        spec = dict(old.widget_spec)
        result_rows = (
            list(old.last_result_rows) if old.last_result_rows is not None else None
        )
        refreshed_at = old.last_refreshed_at

    pin = await persist_pin_in_session(
        session,
        workspace_id,
        dashboard_id,
        PinDraft(
            dataset_id=dataset_id,
            conversation_id=conversation_id,
            turn_id=None,
            title=title,
            original_question=old.original_question,
            sql=sql,
            widget_spec=spec,
            prose=reading,
            widget_catalog_version=CATALOG_VERSION,
            skill_version=default_pin_skill_version(),
            created_by=user_id,
            origin="generated",
            semantic_layer_version=semantic_layer_version,
            # A text edit can accompany a change of Report period. Copied
            # rows still belong to the period that produced the old widget.
            period_default=period_json
            if change.rows is not None
            else old.period_default,
            reading_label=(
                with_reading_result(
                    _label_with_breakdown(label, breakdown), result_rows
                )
                if change.reading is not None
                else old.reading_label
            ),
            statements=None if sql_changed else old.statements,
            breakdown=breakdown,
        ),
        result_rows=result_rows,
        layout_hint=None,
        place=False,
    )
    pin.last_refreshed_at = refreshed_at
    return pin


def _label_with_breakdown(
    label: dict[str, object], breakdown: dict[str, object] | None
) -> dict[str, object]:
    """The Reading label, naming the default column a breakdown view was read by."""
    if breakdown is None:
        return label
    return {**label, "breakdown": breakdown["default"]}


def _replaced_item(
    item: dict[str, Any], pin: Pin, change: ViewChange
) -> dict[str, Any]:
    """The layout item with the new Pin's id, geometry and other keys kept."""
    replaced = {**item, "i": str(pin.id)}
    if change.chart is not None:
        replaced.pop("widget_override", None)
    return replaced
