"""Dashboard operation recording + undo — a deep module with a narrow interface.

Structured operation history is the source of truth for the authoring
timeline, undo, audit, and compact AI context (dashboard AI editing workspace
PRD; supersedes prose-only summaries). Each row records one structural edit —
AI or manual — as a **typed operation** (a Pydantic discriminated union over
``op_type``) plus **scoped** previous/next state snapshots: a retitle stores
the title before/after, a widget swap stores the ``widget_override``
before/after, a tile removal stores the removed layout entry — never a
whole-dashboard dump.

Public interface:

* ``DashboardOperation`` — the typed op union (plus ``parse_operation``).
* ``record_operation`` — persist one operation with a monotonic per-dashboard
  ``seq``. Status is derived from the op type (``noop``/``failed`` outcome
  records are persisted and listed, but never undoable).
* ``list_operations`` — newest-first compact timeline records with cursor
  pagination.
* ``get_operation`` — one full record (payload + state snapshots).
* ``undo_operation`` — transactionally restore ``previous_state`` onto the
  live dashboard (title / layout blob / controls blob / pin title) and mark
  the row undone. Refuses non-undoable rows with
  ``OperationNotUndoableError`` and drifted targets with
  ``OperationStateConflictError`` — both typed, nothing mutated on refusal.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

import sqlalchemy as sa
from pydantic import BaseModel, Field, TypeAdapter, ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.schema import (
    Dashboard,
    DashboardOperationRecordModel,
    dashboard_operations_table,
    dashboards_table,
    pins_table,
)
from backend.reports.titles import title_override
from backend.shared.db import metadata_session
from backend.shared.errors import (
    OperationNotFoundError,
    OperationNotUndoableError,
    OperationStateConflictError,
    WidgetSpecError,
)
from backend.shared.jsonable import json_safe
from backend.widgets.column_order import column_keys, reorder_widget_columns

__all__ = [
    "AddControlOp",
    "AddHeadingOp",
    "AddTileOp",
    "DashboardOperation",
    "EditControlOp",
    "FailedOp",
    "MoveResizeTileOp",
    "NoopOp",
    "OperationRecord",
    "OperationSource",
    "OperationStatus",
    "OperationTimelineItem",
    "RemoveControlOp",
    "RemoveHeadingOp",
    "RemoveTileOp",
    "ReadingUpdatedOp",
    "ReorderTileColumnsOp",
    "ReplaceTileOp",
    "ReportBuiltOp",
    "ReportEditedOp",
    "RestoreVersionOp",
    "RetitleDashboardOp",
    "RetitleTileOp",
    "SwapWidgetOp",
    "UNDOABLE_OP_TYPES",
    "draft_snapshot",
    "get_operation",
    "hand_renamed_tiles",
    "list_operations",
    "parse_operation",
    "record_operation",
    "record_operation_in_session",
    "undo_operation",
]

OperationStatus = Literal["applied", "undone", "failed", "noop"]
OperationSource = Literal["ai", "manual"]
ControlType = Literal["filter", "date_preset", "parameter"]


# ── Typed operations ─────────────────────────────────────────────────────────
# Each model carries exactly the data needed to (a) describe the edit and
# (b) derive its scoped previous/next state for undo.


class AddTileOp(BaseModel):
    """A tile (pin) was appended to the layout."""

    op_type: Literal["add_tile"] = "add_tile"
    tile_id: str
    tile_title: str | None = None
    widget_type: str | None = None
    layout_item: dict[str, Any]


class RemoveTileOp(BaseModel):
    """A tile was removed from the layout (pin itself is untouched)."""

    op_type: Literal["remove_tile"] = "remove_tile"
    tile_id: str
    tile_title: str | None = None
    layout_index: int
    layout_item: dict[str, Any]


class RetitleTileOp(BaseModel):
    """An individual Report heading or a direct edit of the Kept Answer.

    Older records changed the underlying pin and have no previous_title_source.
    """

    op_type: Literal["retitle_tile"] = "retitle_tile"
    tile_id: str
    previous_title: str
    new_title: str
    previous_title_source: Literal["inherited", "override"] | None = None

    @classmethod
    def for_report(
        cls, item: Mapping[str, object], inherited_title: str, new_title: str
    ) -> RetitleTileOp:
        previous = title_override(item)
        return cls(
            tile_id=str(item["i"]),
            previous_title=previous or inherited_title,
            new_title=new_title,
            previous_title_source="override" if previous else "inherited",
        )


class ReorderTileColumnsOp(BaseModel):
    """A table tile's displayed column order was permuted. SQL is unchanged."""

    op_type: Literal["reorder_tile_columns"] = "reorder_tile_columns"
    tile_id: str
    tile_title: str | None = None
    previous_column_order: list[str]
    new_column_order: list[str]


class RetitleDashboardOp(BaseModel):
    op_type: Literal["retitle_dashboard"] = "retitle_dashboard"
    previous_title: str
    new_title: str


class SwapWidgetOp(BaseModel):
    """A tile's rendered widget was swapped via ``widget_override``."""

    op_type: Literal["swap_widget"] = "swap_widget"
    tile_id: str
    tile_title: str | None = None
    previous_widget_override: dict[str, Any] | None = None
    new_widget_override: dict[str, Any]


class _ControlOpBase(BaseModel):
    """Control-bar edits snapshot the whole declared controls blob.

    The blob (``backend/storage/dashboard_controls.py``) is the unit the
    storage layer persists atomically, so before/after blobs *are* the scoped
    snapshot for a control edit. ``previous_controls`` is ``None`` when the
    bar had never been declared.
    """

    control_type: ControlType = "filter"
    column: str | None = None
    param_name: str | None = None
    preset: str | None = None
    previous_controls: dict[str, Any] | None = None
    new_controls: dict[str, Any]


class AddControlOp(_ControlOpBase):
    op_type: Literal["add_control"] = "add_control"


class EditControlOp(_ControlOpBase):
    op_type: Literal["edit_control"] = "edit_control"


class RemoveControlOp(_ControlOpBase):
    op_type: Literal["remove_control"] = "remove_control"


class AddHeadingOp(BaseModel):
    """A dataless ``section_heading`` decoration was added to the layout."""

    op_type: Literal["add_heading"] = "add_heading"
    heading_id: str
    text: str
    layout_item: dict[str, Any]


class RemoveHeadingOp(BaseModel):
    op_type: Literal["remove_heading"] = "remove_heading"
    heading_id: str
    text: str
    layout_index: int
    layout_item: dict[str, Any]


class MoveResizeTileOp(BaseModel):
    """A tile was dragged and/or resized. Geometry is ``{x, y, w, h}``."""

    op_type: Literal["move_resize_tile"] = "move_resize_tile"
    tile_id: str
    tile_title: str | None = None
    previous_geometry: dict[str, int]
    new_geometry: dict[str, int]


class ReplaceTileOp(BaseModel):
    """A tile's layout slot now points at a different pin (preview applied)."""

    op_type: Literal["replace_tile"] = "replace_tile"
    previous_tile_id: str
    new_tile_id: str
    previous_tile_title: str | None = None
    new_tile_title: str | None = None
    previous_layout_item: dict[str, Any]
    new_layout_item: dict[str, Any]


class ReportBuiltOp(BaseModel):
    """A report's views were built in one chat turn, replacing any earlier views.

    The old views are only taken off the layout (their pins are not deleted), so
    the scoped state is the layout and the Period control before and after: undo
    puts the earlier report back exactly. The Period control is the one key of
    ``controls`` this op touches, so filters added since stay.
    """

    op_type: Literal["report_built"] = "report_built"
    view_count: int
    replaced_view_count: int = 0
    tile_ids: list[str] = Field(default_factory=list)
    previous_layout: list[dict[str, Any]] = Field(default_factory=list)
    new_layout: list[dict[str, Any]] = Field(default_factory=list)
    previous_period: dict[str, Any] | None = None
    new_period: dict[str, Any] | None = None
    initiating_request_id: str | None = None
    submission_request_id: str | None = None
    source_ids: list[str] = Field(default_factory=list)


class ReportEditedOp(BaseModel):
    """One `edit_report` call: views added, updated and removed, maybe a rename
    or a new default period, recorded as a single operation.

    Like `ReportBuiltOp`, the scoped state is the layout and the Period control
    before and after (an update puts a new pin in the old slot, a removal only
    takes the item off the layout), so undo restores the earlier report. The
    report's title is part of the state only when the edit renamed it.
    ``changes`` entries are ``{action, view_id, new_view_id?, title}``.
    """

    op_type: Literal["report_edited"] = "report_edited"
    changes: list[dict[str, str]] = Field(default_factory=list)
    previous_layout: list[dict[str, Any]] = Field(default_factory=list)
    new_layout: list[dict[str, Any]] = Field(default_factory=list)
    previous_period: dict[str, Any] | None = None
    new_period: dict[str, Any] | None = None
    previous_title: str | None = None
    new_title: str | None = None
    initiating_request_id: str | None = None
    submission_request_id: str | None = None
    source_ids: list[str] = Field(default_factory=list)


class ReadingUpdatedOp(BaseModel):
    """A view's Reading and its label were rewritten for another selection. The
    pin is updated in place, so the scoped state is those texts; SQL is untouched.
    The title is kept (`previous_title == new_title`); the fields stay so
    operations stored while Update reading rewrote titles still undo."""

    op_type: Literal["reading_updated"] = "reading_updated"
    tile_id: str
    tile_title: str | None = None
    previous_title: str
    new_title: str
    previous_prose: str | None = None
    new_prose: str
    previous_label: dict[str, Any] | None = None
    new_label: dict[str, Any] | None = None


class RestoreVersionOp(BaseModel):
    """The mutable draft was replaced wholesale by a prior published Report
    Version (P9 "restore"). Unlike every other op, which scopes its snapshot
    to the one thing it touched, a restore can change the title, layout,
    controls, active Brief, and pending sections all at once — so the
    snapshot is the full draft shape before and after, not a per-field diff.
    """

    op_type: Literal["restore_version"] = "restore_version"
    report_version: int
    previous_draft: dict[str, Any]
    new_draft: dict[str, Any]


class NoopOp(BaseModel):
    """A request that could not be mapped to any change — persisted so
    ambiguous asks never disappear silently."""

    op_type: Literal["noop"] = "noop"
    request: str | None = None
    reason: str | None = None


class FailedOp(BaseModel):
    """An attempted change that failed — persisted with a plain-language
    reason so the timeline shows the system heard the request."""

    op_type: Literal["failed"] = "failed"
    attempted: str | None = None
    reason: str


DashboardOperation = Annotated[
    AddTileOp
    | RemoveTileOp
    | RetitleTileOp
    | ReorderTileColumnsOp
    | RetitleDashboardOp
    | SwapWidgetOp
    | AddControlOp
    | EditControlOp
    | RemoveControlOp
    | AddHeadingOp
    | RemoveHeadingOp
    | MoveResizeTileOp
    | ReplaceTileOp
    | ReportBuiltOp
    | ReportEditedOp
    | ReadingUpdatedOp
    | RestoreVersionOp
    | NoopOp
    | FailedOp,
    Field(discriminator="op_type"),
]

_OPERATION_ADAPTER: TypeAdapter[DashboardOperation] = TypeAdapter(DashboardOperation)

UNDOABLE_OP_TYPES = frozenset(
    {
        "add_tile",
        "remove_tile",
        "retitle_tile",
        "reorder_tile_columns",
        "retitle_dashboard",
        "swap_widget",
        "add_control",
        "edit_control",
        "remove_control",
        "add_heading",
        "remove_heading",
        "move_resize_tile",
        "replace_tile",
        "report_built",
        "report_edited",
        "reading_updated",
        "restore_version",
    }
)


def parse_operation(payload: Mapping[str, Any]) -> DashboardOperation:
    """Reconstruct a typed operation from a persisted ``payload`` blob."""
    return _OPERATION_ADAPTER.validate_python(dict(payload))


# ── Records ──────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class OperationRecord:
    id: uuid.UUID
    workspace_id: uuid.UUID
    dashboard_id: uuid.UUID
    conversation_id: uuid.UUID | None
    turn_id: uuid.UUID | None
    seq: int
    op_type: str
    status: OperationStatus
    source: OperationSource
    payload: dict[str, object]
    previous_state: dict[str, object] | None
    next_state: dict[str, object] | None
    summary: str
    created_at: datetime
    undone_at: datetime | None

    @property
    def undoable(self) -> bool:
        return self.status == "applied" and self.op_type in UNDOABLE_OP_TYPES


@dataclass(frozen=True, slots=True)
class OperationTimelineItem:
    """Compact timeline entry — what the authoring panel renders per event."""

    id: uuid.UUID
    seq: int
    op_type: str
    status: OperationStatus
    summary: str
    created_at: datetime
    undoable: bool


def _scoped_states(
    operation: DashboardOperation,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Derive the (previous_state, next_state) snapshots for an operation.

    Snapshots are scoped to exactly the state the op touched; undo verifies
    the live dashboard still matches ``next_state`` before restoring
    ``previous_state``.
    """
    if isinstance(operation, AddTileOp | AddHeadingOp):
        return None, {"layout_item": operation.layout_item}
    if isinstance(operation, RemoveTileOp | RemoveHeadingOp):
        return (
            {
                "layout_item": operation.layout_item,
                "layout_index": operation.layout_index,
            },
            None,
        )
    if isinstance(operation, RetitleTileOp | RetitleDashboardOp):
        return (
            {"title": operation.previous_title},
            {"title": operation.new_title},
        )
    if isinstance(operation, ReorderTileColumnsOp):
        return (
            {"column_order": operation.previous_column_order},
            {"column_order": operation.new_column_order},
        )
    if isinstance(operation, SwapWidgetOp):
        return (
            {"widget_override": operation.previous_widget_override},
            {"widget_override": operation.new_widget_override},
        )
    if isinstance(operation, AddControlOp | EditControlOp | RemoveControlOp):
        return (
            {"controls": operation.previous_controls},
            {"controls": operation.new_controls},
        )
    if isinstance(operation, MoveResizeTileOp):
        return (
            {"geometry": operation.previous_geometry},
            {"geometry": operation.new_geometry},
        )
    if isinstance(operation, ReplaceTileOp):
        return (
            {"layout_item": operation.previous_layout_item},
            {"layout_item": operation.new_layout_item},
        )
    if isinstance(operation, ReportBuiltOp):
        return (
            {
                "layout": operation.previous_layout,
                "period": operation.previous_period,
            },
            {"layout": operation.new_layout, "period": operation.new_period},
        )
    if isinstance(operation, ReportEditedOp):
        previous: dict[str, Any] = {
            "layout": operation.previous_layout,
            "period": operation.previous_period,
        }
        new: dict[str, Any] = {
            "layout": operation.new_layout,
            "period": operation.new_period,
        }
        if operation.new_title is not None:
            previous["title"] = operation.previous_title
            new["title"] = operation.new_title
        return previous, new
    if isinstance(operation, ReadingUpdatedOp):
        return (
            {
                "title": operation.previous_title,
                "prose": operation.previous_prose,
                "reading_label": operation.previous_label,
            },
            {
                "title": operation.new_title,
                "prose": operation.new_prose,
                "reading_label": operation.new_label,
            },
        )
    if isinstance(operation, RestoreVersionOp):
        return operation.previous_draft, operation.new_draft
    # Noop / failed outcome records carry no reversible state.
    return None, None


def _derive_status(operation: DashboardOperation) -> OperationStatus:
    if isinstance(operation, NoopOp):
        return "noop"
    if isinstance(operation, FailedOp):
        return "failed"
    return "applied"


# ── Recording + retrieval ────────────────────────────────────────────────────


async def record_operation_in_session(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    operation: DashboardOperation,
    *,
    summary: str,
    source: OperationSource = "ai",
    conversation_id: uuid.UUID | None = None,
    turn_id: uuid.UUID | None = None,
) -> OperationRecord:
    """Insert one operation row on the caller's own session, uncommitted.

    Callers that already hold their own transaction — typically because they
    hold a `with_for_update()` lock on the dashboard row, which serializes
    concurrent structural edits and so also serializes this insert's `seq`
    computation — use this to make the operation row part of that same
    atomic transaction instead of a separate one. `restore_report_version`
    is the motivating caller: Undo must restore the draft exactly, which
    requires the operation row to either commit with the restore or not
    exist at all, never a best-effort write bolted on afterward. Does not
    commit or retry on a seq collision; the caller's own commit (and, if it
    wants one, retry loop) covers it. Standalone callers should use
    `record_operation` instead.
    """
    previous_state, next_state = _scoped_states(operation)
    payload = operation.model_dump(mode="json")
    status = _derive_status(operation)
    seq_subquery = (
        sa.select(
            sa.func.coalesce(sa.func.max(dashboard_operations_table.c.seq), 0) + 1
        )
        .where(dashboard_operations_table.c.dashboard_id == dashboard_id)
        .scalar_subquery()
    )
    result = await session.execute(
        sa.insert(dashboard_operations_table)
        .values(
            id=uuid.uuid4(),
            workspace_id=workspace_id,
            dashboard_id=dashboard_id,
            conversation_id=conversation_id,
            turn_id=turn_id,
            seq=seq_subquery,
            op_type=operation.op_type,
            status=status,
            source=source,
            payload=payload,
            previous_state=previous_state,
            next_state=next_state,
            summary=summary,
        )
        .returning(dashboard_operations_table)
    )
    row = result.one()
    return _record_from_row(row)


async def record_operation(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    operation: DashboardOperation,
    *,
    summary: str,
    source: OperationSource = "ai",
    conversation_id: uuid.UUID | None = None,
    turn_id: uuid.UUID | None = None,
) -> OperationRecord:
    """Persist one typed operation with a monotonic per-dashboard ``seq``.

    ``summary`` is the compact user-facing timeline copy (generate it with
    ``backend.api.operation_summary.timeline_item``). Status is derived from
    the operation type: ``NoopOp`` → ``noop``, ``FailedOp`` → ``failed``,
    everything else → ``applied``.
    """
    last_error: IntegrityError | None = None
    for _ in range(3):
        try:
            async with metadata_session() as session:
                record = await record_operation_in_session(
                    session,
                    workspace_id,
                    dashboard_id,
                    operation,
                    summary=summary,
                    source=source,
                    conversation_id=conversation_id,
                    turn_id=turn_id,
                )
                await session.commit()
                return record
        except IntegrityError as exc:
            # Two concurrent writers picked the same seq; the unique index on
            # (dashboard_id, seq) is the integrity backstop — retry.
            last_error = exc
    raise last_error if last_error is not None else AssertionError("unreachable")


async def get_operation(
    workspace_id: uuid.UUID,
    operation_id: uuid.UUID,
) -> OperationRecord | None:
    async with metadata_session() as session:
        result = await session.execute(
            sa.select(dashboard_operations_table).where(
                dashboard_operations_table.c.workspace_id == workspace_id,
                dashboard_operations_table.c.id == operation_id,
            )
        )
        row = result.one_or_none()
    if row is None:
        return None
    return _record_from_row(row)


async def list_operations(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    *,
    limit: int = 50,
    cursor: str | None = None,
) -> tuple[list[OperationTimelineItem], str | None]:
    """Newest-first compact timeline records with cursor pagination.

    ``cursor`` is the opaque string returned from the previous page (``None``
    for the first page). Returns ``(items, next_cursor)`` where
    ``next_cursor`` is ``None`` on the last page. Failed and no-op rows are
    included (they are visible timeline events) but flagged not undoable.
    """
    stmt = (
        sa.select(
            dashboard_operations_table.c.id,
            dashboard_operations_table.c.seq,
            dashboard_operations_table.c.op_type,
            dashboard_operations_table.c.status,
            dashboard_operations_table.c.summary,
            dashboard_operations_table.c.created_at,
        )
        .where(
            dashboard_operations_table.c.workspace_id == workspace_id,
            dashboard_operations_table.c.dashboard_id == dashboard_id,
        )
        .order_by(dashboard_operations_table.c.seq.desc())
        .limit(limit + 1)
    )
    if cursor is not None:
        try:
            cursor_seq = int(cursor)
        except ValueError as exc:
            raise ValueError(f"Invalid operations cursor: {cursor!r}") from exc
        stmt = stmt.where(dashboard_operations_table.c.seq < cursor_seq)

    async with metadata_session() as session:
        result = await session.execute(stmt)
        rows = result.all()

    page = rows[:limit]
    items = [
        OperationTimelineItem(
            id=row.id,
            seq=int(row.seq),
            op_type=row.op_type,
            status=row.status,
            summary=row.summary,
            created_at=row.created_at,
            undoable=(row.status == "applied" and row.op_type in UNDOABLE_OP_TYPES),
        )
        for row in page
    ]
    next_cursor = str(page[-1].seq) if len(rows) > limit else None
    return items, next_cursor


# ── Undo ─────────────────────────────────────────────────────────────────────


async def undo_operation(
    session: AsyncSession,
    operation_id: uuid.UUID,
    *,
    workspace_id: uuid.UUID,
) -> OperationRecord:
    """Restore an operation's ``previous_state`` and mark the row undone.

    Everything happens in one transaction on the caller-provided ``session``
    (open it with ``metadata_session()``): the operation row and its target
    (dashboard or pin) are locked ``FOR UPDATE``, the target is verified to
    still match the recorded ``next_state``, ``previous_state`` is applied to
    the same state the forward edit touched (dashboard title, layout blob,
    controls blob, or pin title — bumping the dashboard version exactly like
    the forward paths do), and the row is flipped to ``undone``. Commits on
    success; raises a typed error with nothing committed otherwise.

    Raises
    ------
    OperationNotFoundError
        No such operation in this workspace.
    OperationNotUndoableError
        The row is a ``failed``/``noop`` outcome record, was already undone,
        or its payload cannot be interpreted as a reversible operation.
    OperationStateConflictError
        The target no longer matches the recorded ``next_state`` (the
        dashboard drifted since the edit) — undo refuses rather than clobber.
    """
    result = await session.execute(
        sa.select(DashboardOperationRecordModel)
        .where(
            dashboard_operations_table.c.workspace_id == workspace_id,
            dashboard_operations_table.c.id == operation_id,
        )
        .with_for_update()
    )
    model = result.scalar_one_or_none()
    if model is None:
        raise OperationNotFoundError(f"Dashboard operation {operation_id} not found.")

    if model.status == "undone":
        raise OperationNotUndoableError("This operation has already been undone.")
    if model.status != "applied" or model.op_type not in UNDOABLE_OP_TYPES:
        raise OperationNotUndoableError(
            f"Operations of type '{model.op_type}' with status "
            f"'{model.status}' cannot be undone."
        )

    try:
        operation = parse_operation(model.payload)
    except ValidationError as exc:
        raise OperationNotUndoableError(
            "The recorded operation payload could not be interpreted."
        ) from exc

    if isinstance(operation, RetitleTileOp) and operation.previous_title_source is None:
        await _undo_retitle_tile(session, workspace_id, operation)
    elif isinstance(operation, ReorderTileColumnsOp):
        await _undo_reorder_tile_columns(session, workspace_id, operation)
    elif isinstance(operation, ReadingUpdatedOp):
        await _undo_reading_updated(session, workspace_id, operation)
    else:
        await _undo_on_dashboard(
            session,
            workspace_id=workspace_id,
            dashboard_id=model.dashboard_id,
            operation=operation,
        )

    model.status = "undone"
    model.undone_at = datetime.now(UTC)
    await session.commit()
    return _record_from_model(model)


async def _undo_retitle_tile(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    operation: RetitleTileOp,
) -> None:
    try:
        pin_id = uuid.UUID(operation.tile_id)
    except ValueError as exc:
        raise OperationStateConflictError(
            f"Tile id {operation.tile_id!r} is not a valid pin reference."
        ) from exc

    result = await session.execute(
        sa.select(pins_table.c.title)
        .where(
            pins_table.c.workspace_id == workspace_id,
            pins_table.c.id == pin_id,
            pins_table.c.soft_deleted_at.is_(None),
        )
        .with_for_update()
    )
    current_title = result.scalar_one_or_none()
    if current_title is None:
        raise OperationStateConflictError(
            "The tile this rename targeted no longer exists."
        )
    if current_title != operation.new_title:
        raise OperationStateConflictError(
            "The tile title changed since this rename was recorded."
        )
    await session.execute(
        sa.update(pins_table)
        .where(
            pins_table.c.workspace_id == workspace_id,
            pins_table.c.id == pin_id,
        )
        .values(title=operation.previous_title)
    )


async def _undo_reading_updated(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    operation: ReadingUpdatedOp,
) -> None:
    try:
        pin_id = uuid.UUID(operation.tile_id)
    except ValueError as exc:
        raise OperationStateConflictError(
            f"Tile id {operation.tile_id!r} is not a valid pin reference."
        ) from exc

    result = await session.execute(
        sa.select(pins_table.c.title, pins_table.c.prose)
        .where(
            pins_table.c.workspace_id == workspace_id,
            pins_table.c.id == pin_id,
            pins_table.c.soft_deleted_at.is_(None),
        )
        .with_for_update()
    )
    current = result.one_or_none()
    if current is None:
        raise OperationStateConflictError(
            "The view whose reading was updated no longer exists."
        )
    if current.prose != operation.new_prose:
        raise OperationStateConflictError("The reading changed since it was updated.")
    values: dict[str, Any] = {
        "prose": operation.previous_prose,
        "reading_label": (
            json_safe(operation.previous_label)
            if operation.previous_label is not None
            else None
        ),
    }
    # A title renamed since is the user's; only the one this op wrote is undone.
    if current.title == operation.new_title:
        values["title"] = operation.previous_title
    await session.execute(
        sa.update(pins_table)
        .where(
            pins_table.c.workspace_id == workspace_id,
            pins_table.c.id == pin_id,
        )
        .values(**values)
    )


async def _undo_reorder_tile_columns(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    operation: ReorderTileColumnsOp,
) -> None:
    try:
        pin_id = uuid.UUID(operation.tile_id)
    except ValueError as exc:
        raise OperationStateConflictError(
            f"Tile id {operation.tile_id!r} is not a valid pin reference."
        ) from exc

    result = await session.execute(
        sa.select(pins_table.c.widget_spec)
        .where(
            pins_table.c.workspace_id == workspace_id,
            pins_table.c.id == pin_id,
            pins_table.c.soft_deleted_at.is_(None),
        )
        .with_for_update()
    )
    current_spec = result.scalar_one_or_none()
    if not isinstance(current_spec, dict):
        raise OperationStateConflictError(
            "The tile this column order targeted no longer exists."
        )
    try:
        current_keys = column_keys(current_spec)
    except WidgetSpecError as exc:
        raise OperationStateConflictError(
            "The tile is no longer a table whose columns can be reordered."
        ) from exc
    if current_keys != operation.new_column_order:
        raise OperationStateConflictError(
            "The column order changed since this reorder was recorded."
        )
    restored = reorder_widget_columns(current_spec, operation.previous_column_order)
    await session.execute(
        sa.update(pins_table)
        .where(
            pins_table.c.workspace_id == workspace_id,
            pins_table.c.id == pin_id,
        )
        .values(widget_spec=json_safe(restored))
    )


async def _undo_on_dashboard(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    operation: DashboardOperation,
) -> None:
    result = await session.execute(
        sa.select(Dashboard)
        .where(
            dashboards_table.c.workspace_id == workspace_id,
            dashboards_table.c.id == dashboard_id,
            dashboards_table.c.soft_deleted_at.is_(None),
        )
        .with_for_update()
    )
    dashboard = result.scalar_one_or_none()
    if dashboard is None:
        raise OperationStateConflictError(
            "The dashboard this operation targeted no longer exists."
        )

    if isinstance(operation, RetitleDashboardOp):
        if dashboard.title != operation.new_title:
            raise OperationStateConflictError(
                "The dashboard title changed since this rename was recorded."
            )
        dashboard.title = operation.previous_title

    elif isinstance(operation, RetitleTileOp):
        layout = _layout_of(dashboard)
        index = _find_layout_index(layout, operation.tile_id)
        if index is None or title_override(layout[index]) != operation.new_title:
            raise OperationStateConflictError(
                "The view title changed since this rename was recorded."
            )
        if operation.previous_title_source == "override":
            layout[index]["pin_title_override"] = operation.previous_title
        else:
            layout[index].pop("pin_title_override", None)
        dashboard.layout = layout

    elif isinstance(operation, AddTileOp | AddHeadingOp):
        item_id = (
            operation.tile_id
            if isinstance(operation, AddTileOp)
            else operation.heading_id
        )
        layout = _layout_of(dashboard)
        index = _find_layout_index(layout, item_id)
        if index is None:
            raise OperationStateConflictError(
                "The added item is no longer on the dashboard."
            )
        if not _matches_recorded(layout[index], operation.layout_item):
            raise OperationStateConflictError(
                "The added item changed since it was recorded."
            )
        dashboard.layout = layout[:index] + layout[index + 1 :]

    elif isinstance(operation, RemoveTileOp | RemoveHeadingOp):
        item_id = (
            operation.tile_id
            if isinstance(operation, RemoveTileOp)
            else operation.heading_id
        )
        layout = _layout_of(dashboard)
        if _find_layout_index(layout, item_id) is not None:
            raise OperationStateConflictError(
                "The removed item was already put back on the dashboard."
            )
        # Deliberate: restore-with-clamp rather than a drift conflict. The
        # removed item no longer exists in the layout, so there is no target
        # state to subset-match the way other branches do; if earlier items
        # were removed since, the recorded index may point at a shifted
        # position. Refusing the undo would strand the user's tile over a
        # cosmetic placement concern — restoring it (worst case one slot
        # off, trivially draggable) is strictly better than a 409.
        insert_at = min(max(operation.layout_index, 0), len(layout))
        dashboard.layout = (
            layout[:insert_at] + [dict(operation.layout_item)] + layout[insert_at:]
        )

    elif isinstance(operation, SwapWidgetOp):
        layout = _layout_of(dashboard)
        index = _find_layout_index(layout, operation.tile_id)
        if index is None:
            raise OperationStateConflictError(
                "The swapped tile is no longer on the dashboard."
            )
        current_override = layout[index].get("widget_override")
        if current_override != operation.new_widget_override:
            raise OperationStateConflictError(
                "The tile's widget changed since this swap was recorded."
            )
        restored = dict(layout[index])
        if operation.previous_widget_override is None:
            restored.pop("widget_override", None)
        else:
            restored["widget_override"] = operation.previous_widget_override
        dashboard.layout = layout[:index] + [restored] + layout[index + 1 :]

    elif isinstance(operation, AddControlOp | EditControlOp | RemoveControlOp):
        current_controls = (
            dict(dashboard.controls) if dashboard.controls is not None else None
        )
        if current_controls != operation.new_controls:
            raise OperationStateConflictError(
                "The control bar changed since this edit was recorded."
            )
        dashboard.controls = operation.previous_controls

    elif isinstance(operation, MoveResizeTileOp):
        layout = _layout_of(dashboard)
        index = _find_layout_index(layout, operation.tile_id)
        if index is None:
            raise OperationStateConflictError(
                "The moved tile is no longer on the dashboard."
            )
        item = layout[index]
        if any(item.get(key) != value for key, value in operation.new_geometry.items()):
            raise OperationStateConflictError(
                "The tile was moved again since this change was recorded."
            )
        restored = {**item, **operation.previous_geometry}
        dashboard.layout = layout[:index] + [restored] + layout[index + 1 :]

    elif isinstance(operation, ReplaceTileOp):
        layout = _layout_of(dashboard)
        index = _find_layout_index(layout, operation.new_tile_id)
        if index is None:
            raise OperationStateConflictError(
                "The replacement tile is no longer on the dashboard."
            )
        if not _matches_recorded(layout[index], operation.new_layout_item):
            raise OperationStateConflictError(
                "The replacement tile changed since it was recorded."
            )
        dashboard.layout = (
            layout[:index]
            + [dict(operation.previous_layout_item)]
            + layout[index + 1 :]
        )

    elif isinstance(operation, ReportBuiltOp):
        layout = _layout_of(dashboard)
        controls = dict(dashboard.controls) if dashboard.controls is not None else {}
        if operation.source_ids and operation.tile_ids:
            # Add-to-report on a conversation's first Report owns only these
            # tiles. Keep later views and edits, while refusing Undo if one of
            # the owned tiles was removed or changed.
            owned_ids = set(operation.tile_ids)
            current = {
                str(item.get("i")): item
                for item in layout
                if str(item.get("i")) in owned_ids
            }
            recorded = {
                str(item.get("i")): item
                for item in operation.new_layout
                if str(item.get("i")) in owned_ids
            }
            if set(current) != owned_ids or set(recorded) != owned_ids:
                raise OperationStateConflictError(
                    "A view added by this batch is no longer on the dashboard."
                )
            if any(current[tile_id] != recorded[tile_id] for tile_id in owned_ids):
                raise OperationStateConflictError(
                    "A view added by this batch changed since it was recorded."
                )
            dashboard.layout = [
                dict(item) for item in layout if str(item.get("i")) not in owned_ids
            ]
            if controls.get("period") == operation.new_period:
                if operation.previous_period is None:
                    controls.pop("period", None)
                else:
                    controls["period"] = dict(operation.previous_period)
            dashboard.controls = controls or None
        else:
            # The views themselves must still be the ones this build placed;
            # geometry the user changed since is theirs to lose (the earlier layout
            # is restored whole), but a view added or removed since is drift.
            if sorted(str(item.get("i")) for item in layout) != sorted(
                str(item.get("i")) for item in operation.new_layout
            ):
                raise OperationStateConflictError(
                    "The report's views changed since this build was recorded."
                )
            if controls.get("period") != operation.new_period:
                raise OperationStateConflictError(
                    "The report's period changed since this build was recorded."
                )
            dashboard.layout = [dict(item) for item in operation.previous_layout]
            if operation.previous_period is None:
                controls.pop("period", None)
            else:
                controls["period"] = dict(operation.previous_period)
            dashboard.controls = controls or None

    elif isinstance(operation, ReportEditedOp):
        layout = _layout_of(dashboard)
        controls = dict(dashboard.controls) if dashboard.controls is not None else {}
        batch_add_ids = {
            view_id
            for change in operation.changes
            if change.get("action") == "add" and (view_id := change.get("view_id"))
        }
        additive_batch = bool(operation.source_ids and batch_add_ids) and all(
            change.get("action") == "add" for change in operation.changes
        )
        if additive_batch:
            recorded = {
                str(item.get("i")): item
                for item in operation.new_layout
                if str(item.get("i")) in batch_add_ids
            }
            current = {
                str(item.get("i")): item
                for item in layout
                if str(item.get("i")) in batch_add_ids
            }
            if set(current) != batch_add_ids:
                raise OperationStateConflictError(
                    "A view added by this batch is no longer on the dashboard."
                )
            if any(
                current[tile_id] != recorded.get(tile_id) for tile_id in batch_add_ids
            ):
                raise OperationStateConflictError(
                    "A view added by this batch changed since it was recorded."
                )
            dashboard.layout = [
                dict(item) for item in layout if str(item.get("i")) not in batch_add_ids
            ]
            if controls.get("period") == operation.new_period:
                if operation.previous_period is None:
                    controls.pop("period", None)
                else:
                    controls["period"] = dict(operation.previous_period)
            dashboard.controls = controls or None
            if (
                operation.new_title is not None
                and operation.previous_title is not None
                and dashboard.title == operation.new_title
            ):
                dashboard.title = operation.previous_title
        else:
            # As for `ReportBuiltOp`: geometry changed since is the user's to lose,
            # but a view added or removed since is drift.
            if sorted(str(item.get("i")) for item in layout) != sorted(
                str(item.get("i")) for item in operation.new_layout
            ):
                raise OperationStateConflictError(
                    "The report's views changed since this edit was recorded."
                )
            if controls.get("period") != operation.new_period:
                raise OperationStateConflictError(
                    "The report's period changed since this edit was recorded."
                )
            if (
                operation.new_title is not None
                and dashboard.title != operation.new_title
            ):
                raise OperationStateConflictError(
                    "The report's title changed since this edit was recorded."
                )
            dashboard.layout = [dict(item) for item in operation.previous_layout]
            if operation.previous_period is None:
                controls.pop("period", None)
            else:
                controls["period"] = dict(operation.previous_period)
            dashboard.controls = controls or None
            if operation.new_title is not None and operation.previous_title is not None:
                dashboard.title = operation.previous_title

    elif isinstance(operation, RestoreVersionOp):
        current = _draft_snapshot(dashboard)
        if current != operation.new_draft:
            raise OperationStateConflictError(
                "The dashboard changed since this restore was recorded."
            )
        restored = operation.previous_draft
        dashboard.title = str(restored["title"])
        dashboard.layout = [dict(item) for item in restored["layout"]]
        dashboard.controls = (
            dict(restored["controls"]) if restored.get("controls") is not None else None
        )
        dashboard.pending_sections = [  # type: ignore[attr-defined]
            dict(item) for item in restored.get("pending_sections") or []
        ]
        raw_accepted_title = restored.get("accepted_title")
        dashboard.accepted_title = (
            str(raw_accepted_title) if isinstance(raw_accepted_title, str) else None
        )

    else:  # pragma: no cover — guarded by UNDOABLE_OP_TYPES above.
        raise OperationNotUndoableError(
            f"Operations of type '{operation.op_type}' cannot be undone."
        )

    # Undo is a user-visible edit exactly like the forward path — bump the
    # optimistic-concurrency version the same way update_dashboard does.
    dashboard.version = int(dashboard.version) + 1


async def hand_renamed_tiles(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    tile_ids: Iterable[str],
) -> set[str]:
    """The tiles whose title a person set by hand, among `tile_ids`.

    A tile counts when an applied (not undone) manual ``retitle_tile``
    operation names it on this dashboard. An `edit_report` update puts a new
    pin in the old slot, so the lineage recorded by applied ``report_edited``
    operations (`view_id` -> `new_view_id`) is followed back: a rename survives
    the pin being replaced.
    """
    wanted = {str(tile_id) for tile_id in tile_ids}
    if not wanted:
        return set()
    renamed_rows = await session.execute(
        sa.select(dashboard_operations_table.c.payload["tile_id"].as_string()).where(
            dashboard_operations_table.c.workspace_id == workspace_id,
            dashboard_operations_table.c.dashboard_id == dashboard_id,
            dashboard_operations_table.c.op_type == "retitle_tile",
            dashboard_operations_table.c.source == "manual",
            dashboard_operations_table.c.status == "applied",
        )
    )
    renamed = {str(tile_id) for (tile_id,) in renamed_rows.all() if tile_id}
    if not renamed:
        return set()
    edit_rows = await session.execute(
        sa.select(dashboard_operations_table.c.payload).where(
            dashboard_operations_table.c.workspace_id == workspace_id,
            dashboard_operations_table.c.dashboard_id == dashboard_id,
            dashboard_operations_table.c.op_type == "report_edited",
            dashboard_operations_table.c.status == "applied",
        )
    )
    replaced_from: dict[str, str] = {}
    for (payload,) in edit_rows.all():
        for change in (payload or {}).get("changes") or []:
            if isinstance(change, dict) and change.get("new_view_id"):
                replaced_from[str(change["new_view_id"])] = str(change["view_id"])
    result: set[str] = set()
    for tile_id in wanted:
        current: str | None = tile_id
        seen: set[str] = set()
        while current is not None and current not in seen:
            if current in renamed:
                result.add(tile_id)
                break
            seen.add(current)
            current = replaced_from.get(current)
    return result


def _layout_of(dashboard: Dashboard) -> list[dict[str, Any]]:
    return (
        [dict(item) for item in dashboard.layout]
        if dashboard.layout is not None
        else []
    )


def draft_snapshot(dashboard: Dashboard) -> dict[str, Any]:
    """The full draft shape a `RestoreVersionOp` snapshots before/after.

    Public so `restore_report_version` can build `previous_draft`/
    `new_draft` from the same definition undo later compares against —
    keeping "what a restore touched" defined in exactly one place.
    """
    return _draft_snapshot(dashboard)


def _draft_snapshot(dashboard: Dashboard) -> dict[str, Any]:
    pending = dashboard.pending_sections  # type: ignore[attr-defined]
    return {
        "title": dashboard.title,
        "layout": _layout_of(dashboard),
        "controls": (
            dict(dashboard.controls) if dashboard.controls is not None else None
        ),
        "pending_sections": [dict(item) for item in pending] if pending else [],
        # Captured so a restore's undo puts back the exact prior acceptance
        # state, not just the prior title text (REP-012 / UX 8.1).
        "accepted_title": dashboard.accepted_title,
    }


def _find_layout_index(layout: list[dict[str, Any]], item_id: str) -> int | None:
    for index, item in enumerate(layout):
        if str(item.get("i")) == item_id:
            return index
    return None


def _matches_recorded(current: Mapping[str, Any], recorded: Mapping[str, Any]) -> bool:
    """True when every recorded key/value still holds on the live item.

    A subset match: extra keys added by the grid (or a later writer) are
    tolerated, but any recorded key that changed — geometry, override, pin
    reference — is drift.
    """
    return all(current.get(key) == value for key, value in recorded.items())


# ── Row mapping ──────────────────────────────────────────────────────────────


def _record_from_row(row: Any) -> OperationRecord:
    return OperationRecord(
        id=row.id,
        workspace_id=row.workspace_id,
        dashboard_id=row.dashboard_id,
        conversation_id=row.conversation_id,
        turn_id=row.turn_id,
        seq=int(row.seq),
        op_type=row.op_type,
        status=row.status,
        source=row.source,
        payload=dict(row.payload),
        previous_state=(
            dict(row.previous_state) if row.previous_state is not None else None
        ),
        next_state=dict(row.next_state) if row.next_state is not None else None,
        summary=row.summary,
        created_at=row.created_at,
        undone_at=row.undone_at,
    )


def _record_from_model(model: DashboardOperationRecordModel) -> OperationRecord:
    return _record_from_row(model)
