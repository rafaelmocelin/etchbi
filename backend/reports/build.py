"""Publish a `submit_report` call as the conversation's report, in one transaction.

The answer loop has already run every view for the default period (that is its
mechanical acceptance), so by the time `build_report` is called each view carries
its slot SQL as written, its Reading, an optional chart suggestion and the rows
of the default-period run. This module only saves and places them:

- each view becomes a Pin on the conversation's report (`period_default` and a
  Reading label recorded, the widget drawn from the rows by `widget_from_result`);
- the layout puts numbers in a row, then charts, then tables, in submitted order;
- the report's Period control is set to the default period;
- one `report_built` Dashboard operation records the layout and period before
  and after, so undo restores the earlier report.

A report that already has views is replaced: the old views come off the layout
(their Pins are not deleted). No model call, no judgment of the views.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import sqlalchemy as sa

from backend.api.operation_summary import timeline_item
from backend.api.plan_layout import compute_plan_layout, layout_family
from backend.models.schema import (
    Dashboard,
    dashboard_operations_table,
    dashboards_table,
)
from backend.query.period_slots import FixedPeriod, PeriodWindow, PresetPeriod
from backend.reports.persist import default_pin_skill_version, persist_pin_in_session
from backend.reports.reading_result import with_reading_result
from backend.reports.view_run import ViewToPublish
from backend.shared.db import metadata_session
from backend.shared.errors import ReportBuildRefused
from backend.storage.dashboard_operations import (
    OperationRecord,
    ReportBuiltOp,
    get_operation,
    record_operation_in_session,
)
from backend.storage.dashboards import StoredDashboard, to_stored_dashboard
from backend.storage.pins import PinDraft, StoredPin, to_stored_pin
from backend.widgets.from_result import widget_from_result
from backend.widgets.registry import CATALOG_VERSION

__all__ = [
    "BuiltReport",
    "ViewToPublish",
    "build_report",
    "layout_order",
]

_NUMBER_WIDGETS = frozenset({"single_number"})
_CHART_WIDGETS = frozenset({"time_trend", "ranked_breakdown"})
_TABLE_WIDGETS = frozenset({"tabular", "pivot_table"})


@dataclass(frozen=True, slots=True)
class BuiltReport:
    dashboard: StoredDashboard
    pins: list[StoredPin]
    operation: OperationRecord
    replaced_view_count: int


def layout_order(families: Sequence[str]) -> list[int]:
    """Indices in placement order: numbers, then charts, then tables, then the rest.

    Stable inside each group, so views stay in the order they were submitted.
    """

    def rank(family: str) -> int:
        if family in _NUMBER_WIDGETS:
            return 0
        if family in _CHART_WIDGETS:
            return 1
        if family in _TABLE_WIDGETS:
            return 2
        return 3

    return sorted(
        range(len(families)), key=lambda index: (rank(families[index]), index)
    )


async def build_report(
    workspace_id: uuid.UUID,
    *,
    user_id: uuid.UUID | None,
    conversation_id: uuid.UUID,
    dataset_id: uuid.UUID,
    question: str,
    period: FixedPeriod | PresetPeriod,
    window: PeriodWindow,
    views: Sequence[ViewToPublish],
    semantic_layer_version: str | None = None,
    written_at: datetime | None = None,
    title: str | None = None,
    initiating_request_id: uuid.UUID | None = None,
    submission_request_id: uuid.UUID | None = None,
    source_ids: Sequence[str] = (),
) -> BuiltReport:
    """Write the views onto the conversation's report. See the module docstring."""
    from backend.kept_answers.keep import (
        UNTITLED_REPORT_TITLE,
        KeepRefused,
        ensure_conversation_report,
    )

    if not views:
        raise ReportBuildRefused("A report needs at least one view.")
    try:
        dashboard, _created = await ensure_conversation_report(
            workspace_id,
            conversation_id=conversation_id,
            dataset_id=dataset_id,
            created_by=user_id,
        )
    except KeepRefused as exc:
        raise ReportBuildRefused(exc.message) from exc

    stamp = (written_at or datetime.now(UTC)).astimezone(UTC)
    period_json = period.model_dump(mode="json")
    label: dict[str, object] = {
        "written_at": stamp.isoformat(),
        **window.as_dict(),
        "filters": [],
    }
    specs = [
        widget_from_result(list(view.rows), view.chart, view.title) for view in views
    ]
    for view, spec in zip(views, specs, strict=True):
        if spec is None:
            raise ReportBuildRefused(f"View {view.title!r} has no rows to draw.")

    async with metadata_session() as session:
        row = await session.execute(
            sa.select(Dashboard)
            .where(
                dashboards_table.c.workspace_id == workspace_id,
                dashboards_table.c.id == dashboard.id,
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
                    dashboard_operations_table.c.dashboard_id == dashboard.id,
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
                    return BuiltReport(
                        dashboard=stored_dashboard,
                        pins=[],
                        operation=prior_operation,
                        replaced_view_count=0,
                    )
        # A source-tagged build is the first Add-to-report batch. Another
        # distinct submission can reserve the same newly-created dashboard
        # before either build takes this row lock. Once it has written its
        # views, do not replace them with the later batch: surface a conflict
        # so the caller can retry against the now-existing report.
        if source_ids and model.layout:
            raise ReportBuildRefused(
                "The report was created by another request while this batch was "
                "running. Ask again to add these views to the current report."
            )
        previous_layout = [dict(item) for item in (model.layout or [])]
        previous_controls = dict(model.controls) if model.controls else None
        previous_period = (
            previous_controls.get("period") if previous_controls is not None else None
        )
        replaced = sum(
            1 for item in previous_layout if item.get("item_type") != "decoration"
        )

        pins = []
        for view, spec in zip(views, specs, strict=True):
            assert spec is not None
            view_label = with_reading_result(label, view.rows)
            if view.breakdown is not None:
                view_label["breakdown"] = view.breakdown["default"]
            pin = await persist_pin_in_session(
                session,
                workspace_id,
                dashboard.id,
                PinDraft(
                    dataset_id=dataset_id,
                    conversation_id=conversation_id,
                    turn_id=None,
                    title=view.title,
                    original_question=question,
                    sql=view.sql,
                    widget_spec=spec,
                    prose=view.reading,
                    widget_catalog_version=CATALOG_VERSION,
                    skill_version=default_pin_skill_version(),
                    created_by=user_id,
                    origin="generated",
                    semantic_layer_version=semantic_layer_version,
                    period_default=period_json,
                    reading_label=view_label,
                    breakdown=view.breakdown,
                ),
                result_rows=[dict(r) for r in view.rows],
                layout_hint=None,
                place=False,
            )
            pin.last_refreshed_at = stamp
            pins.append(pin)

        families = [str(spec.get("widget", "")) for spec in specs if spec is not None]
        order = list(range(len(families))) if source_ids else layout_order(families)
        slots = compute_plan_layout(
            [
                SimpleNamespace(
                    widget_type=layout_family(families[index], specs[index])
                )
                for index in order
            ],
            [],
        )
        new_layout: list[dict[str, object]] = []
        for index, slot in zip(order, slots, strict=True):
            new_layout.append(
                {
                    "i": str(pins[index].id),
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
        controls["period"] = period_json
        if title and (not model.title or model.title == UNTITLED_REPORT_TITLE):
            # The model names a report it built; a title anyone set is kept.
            model.title = title[:200]
        model.layout = new_layout
        model.controls = controls
        model.version = int(model.version) + 1

        operation = ReportBuiltOp(
            view_count=len(pins),
            replaced_view_count=replaced,
            tile_ids=[str(pin.id) for pin in pins],
            previous_layout=previous_layout,
            new_layout=[dict(item) for item in new_layout],
            previous_period=previous_period
            if isinstance(previous_period, dict)
            else None,
            new_period=period_json,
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
            dashboard.id,
            operation,
            summary=timeline_item(operation),
            source="ai",
            conversation_id=conversation_id,
            turn_id=initiating_request_id,
        )
        await session.commit()
        for pin in pins:
            await session.refresh(pin)
        await session.refresh(model)
        stored_pins = [to_stored_pin(pin) for pin in pins]
        stored_dashboard = to_stored_dashboard(model)

    return BuiltReport(
        dashboard=stored_dashboard,
        pins=stored_pins,
        operation=record,
        replaced_view_count=replaced,
    )
