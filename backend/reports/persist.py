"""Write a view (or a kept answer) as a Pin on a dashboard, in the caller's transaction.

Moved here from the retired dashboard-creation module (RB-4). `persist_pin_in_session`
creates the Pin, its version 1 and (unless `place=False`) its layout slot without
committing, so the artifact, its placement and whatever else publishes it (a
Dashboard operation, the report's controls) land together or not at all.
`persist_pin_to_dashboard` is the committing wrapper Keep uses.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa

from backend.api.plan_layout import place_kept_tile
from backend.models.schema import Dashboard, Pin, dashboards_table, datasets_table
from backend.models.skill_loader import LATEST_SKILL_VERSIONS
from backend.shared.db import metadata_session
from backend.shared.errors import SampleDatasetRestriction
from backend.shared.jsonable import json_safe, json_safe_rows
from backend.storage.dashboards import (
    next_open_layout_slot,
    next_open_layout_slot_from_hint,
)
from backend.storage.pins import PinDraft, StoredPin, to_stored_pin

__all__ = [
    "LayoutHint",
    "PinPersistError",
    "default_pin_skill_version",
    "persist_pin_in_session",
    "persist_pin_to_dashboard",
]

_WIDGET_DEFAULT_SIZES: dict[str, tuple[int, int]] = {
    "section_heading": (12, 2),
    "single_number": (6, 6),
    "prose": (6, 8),
    "time_trend": (12, 10),
    "ranked_breakdown": (6, 10),
    "tabular": (12, 14),
    "pivot_table": (12, 14),
}


class PinPersistError(Exception):
    """The pin could not be written (missing dashboard or dataset, stale version)."""


@dataclass(frozen=True, slots=True)
class LayoutHint:
    w: int
    h: int
    x: int | None = None
    y: int | None = None


def _default_layout_hint(widget_spec: dict[str, object]) -> LayoutHint:
    widget = widget_spec.get("widget")
    if isinstance(widget, str) and widget in _WIDGET_DEFAULT_SIZES:
        w, h = _WIDGET_DEFAULT_SIZES[widget]
        return LayoutHint(w=w, h=h)
    return LayoutHint(w=4, h=4)


def default_pin_skill_version() -> str:
    return f"answer/v{LATEST_SKILL_VERSIONS['answer']}"


async def persist_pin_in_session(
    session: Any,
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID | None,
    draft: PinDraft,
    *,
    result_rows: list[dict[str, object]] | None,
    layout_hint: LayoutHint | None,
    expected_version: int | None = None,
    place: bool = True,
    semantic_placement: bool = False,
) -> Pin:
    """Create the pin, and by default place it, inside the caller's transaction.

    Does not commit. The caller owns the transaction precisely so that the
    artifact, its placement and whatever else publishes it land together or
    not at all: `build_report` writes every view, the layout, the Period control
    and the undoable operation in one. `persist_pin_to_dashboard` is the
    committing wrapper around this core.

    ``dashboard_id=None`` creates a Pin that belongs to no dashboard (Keep saves
    an Answer on its own); it is never placed.
    """
    dataset_is_sample = await session.scalar(
        sa.select(datasets_table.c.is_sample).where(
            datasets_table.c.workspace_id == workspace_id,
            datasets_table.c.id == draft.dataset_id,
        )
    )
    if dataset_is_sample is None:
        raise PinPersistError("Dataset not found for workspace")
    if dataset_is_sample:
        raise SampleDatasetRestriction("The sample dataset does not support pins")

    dashboard: Dashboard | None = None
    if dashboard_id is not None:
        row = await session.execute(
            sa.select(Dashboard)
            .where(
                dashboards_table.c.workspace_id == workspace_id,
                dashboards_table.c.id == dashboard_id,
                dashboards_table.c.soft_deleted_at.is_(None),
            )
            .with_for_update()
        )
        dashboard = row.scalar_one_or_none()
        if dashboard is None:
            raise PinPersistError("Dashboard not found for workspace")
        if dashboard.dataset_id != draft.dataset_id:
            raise PinPersistError("Pin does not belong to the dashboard dataset")
        if expected_version is not None and int(dashboard.version) != expected_version:
            raise PinPersistError("Dashboard version conflict")

    pin = Pin(
        workspace_id=workspace_id,
        dataset_id=draft.dataset_id,
        conversation_id=draft.conversation_id,
        turn_id=draft.turn_id,
        visual_id=draft.visual_id,
        origin=draft.origin,
        title=draft.title,
        original_question=draft.original_question,
        sql=draft.sql,
        widget_spec=json_safe(draft.widget_spec),
        prose=draft.prose,
        semantic_layer_version=draft.semantic_layer_version,
        context_policy_version=draft.context_policy_version,
        widget_catalog_version=draft.widget_catalog_version,
        skill_version=draft.skill_version,
        time_reference_mode=draft.time_reference_mode,
        period_default=(
            json_safe(draft.period_default)
            if draft.period_default is not None
            else None
        ),
        reading_label=(
            json_safe(draft.reading_label) if draft.reading_label is not None else None
        ),
        breakdown=(
            json_safe(draft.breakdown) if draft.breakdown is not None else None
        ),
        # Inert on every current caller — nothing that reaches this function
        # builds a draft with a second statement — but carried so the Pin and
        # the version row written just below can never describe different
        # recipes. `storage.pins.create_pin` has always carried both.
        statements=(
            json_safe(draft.statements) if draft.statements is not None else None
        ),
        comparison_unavailable_reason=draft.comparison_unavailable_reason,
        last_result_rows=(
            json_safe_rows(result_rows) if result_rows is not None else None
        ),
        created_by=draft.created_by,
    )
    session.add(pin)
    await session.flush()

    # Every built view is a Kept Answer, and a Kept Answer without a version 1
    # has no record of what it originally meant — so the version is written
    # here, in the same transaction as the artifact and its placement, exactly
    # as `storage.pins.create_pin` does for the paths that go through it. This
    # function builds its `Pin` directly rather than calling `create_pin`
    # (it has to join the caller's transaction), so it owes the same write.
    from backend.storage.kept_answer_versions import create_version_in_session

    version_id = await create_version_in_session(
        session,
        workspace_id=workspace_id,
        pin_id=pin.id,
        version=1,
        change_reason="created",
        changed_fields=(),
        created_by=draft.created_by,
        sql=draft.sql,
        statements=draft.statements,
        widget_spec=draft.widget_spec,
        semantic_layer_version=draft.semantic_layer_version,
        widget_catalog_version=draft.widget_catalog_version,
        skill_version=draft.skill_version,
        time_reference_mode=draft.time_reference_mode,
    )
    pin.current_version_id = version_id
    if result_rows is not None:
        pin.last_result_version_id = version_id
    await session.flush()

    if not place or dashboard is None:
        return pin

    current_layout = list(dashboard.layout) if dashboard.layout is not None else []
    if semantic_placement:
        slot, patches = place_kept_tile(
            current_layout,
            widget_type=str(draft.widget_spec.get("widget", "tabular")),
            widget_spec=draft.widget_spec,
        )
        patch_by_id = {str(patch.get("i")): patch for patch in patches}
        placed_layout: list[dict[str, object]] = []
        for item in current_layout:
            entry = dict(item)
            patch = patch_by_id.get(str(entry.get("i")))
            if patch is not None:
                for key in ("x", "y", "w", "h"):
                    if key in patch:
                        entry[key] = patch[key]
            placed_layout.append(entry)
        placed_layout.append(
            {
                "i": str(pin.id),
                "x": slot["x"],
                "y": slot["y"],
                "w": slot["w"],
                "h": slot["h"],
                "user_placed": False,
            }
        )
        dashboard.layout = placed_layout
    else:
        size = layout_hint or _default_layout_hint(draft.widget_spec)
        if size.x is None or size.y is None:
            x, y = next_open_layout_slot(current_layout, w=size.w, h=size.h)
        else:
            x, y = next_open_layout_slot_from_hint(
                current_layout,
                x=size.x,
                y=size.y,
                w=size.w,
                h=size.h,
            )
        dashboard.layout = [
            *current_layout,
            {"i": str(pin.id), "x": x, "y": y, "w": size.w, "h": size.h},
        ]
    dashboard.version = int(dashboard.version) + 1
    return pin


async def persist_pin_to_dashboard(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID | None,
    draft: PinDraft,
    *,
    result_rows: list[dict[str, object]] | None,
    layout_hint: LayoutHint | None,
    expected_version: int | None = None,
    place: bool = True,
    semantic_placement: bool = False,
) -> StoredPin:
    """Create a pin for this dashboard, and by default place it on the canvas.

    ``place=False`` builds the pin without touching the layout. A conversational
    ``edit_tile`` needs the real replacement *before* the user confirms it — the
    preview is the built tile, not a sentence about it — and an unplaced pin is
    exactly that: durable, inspectable, and invisible until a slot points at it.
    """
    async with metadata_session() as session:
        pin = await persist_pin_in_session(
            session,
            workspace_id,
            dashboard_id,
            draft,
            result_rows=result_rows,
            layout_hint=layout_hint,
            expected_version=expected_version,
            place=place,
            semantic_placement=semantic_placement,
        )
        await session.commit()
        await session.refresh(pin)

    return to_stored_pin(pin)
