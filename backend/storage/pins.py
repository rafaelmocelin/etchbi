from __future__ import annotations

import uuid
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Literal, cast

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from backend.imports import FILE_REPORT_VERSION
from backend.models.schema import (
    Dashboard,
    Pin,
    ReportVersionRecord,
    dashboard_audit_table,
    dashboards_table,
    datasets_table,
    file_sources_table,
    kept_answer_group_items_table,
    kept_answer_versions_table,
    pins_table,
    report_version_results_table,
    report_versions_table,
)
from backend.shared.db import metadata_session
from backend.shared.errors import SampleDatasetRestriction
from backend.shared.jsonable import json_safe, json_safe_rows
from backend.shared.retention import RESTORE_WINDOW
from backend.storage.kept_answer_versions import (
    StoredKeptAnswerVersion,
    create_version_in_session,
    get_version,
    meaning_of_pin,
)
from backend.storage.report_visibility import report_visible

if TYPE_CHECKING:
    # Deferred to break a real import cycle: `backend.kept_answers` (package
    # `__init__.py`) transitively imports `backend.storage.pins` via
    # `pin_refresh.engine`, so importing `backend.kept_answers.recipe` at
    # module level here would try to re-enter this module before `StoredPin`
    # is even defined. `revise_pin_recipe` imports the runtime names locally.
    from backend.kept_answers.recipe import RecipeMeaning

RestoreResult = Literal["restored", "not_found", "expired"]
ArchiveResult = Literal["archived", "not_found", "in_use"]


def _report_view_filter() -> sa.ColumnElement[bool]:
    c = pins_table.c
    return sa.or_(c.origin == "generated", c.skill_version == FILE_REPORT_VERSION)


def standalone_pin_filter() -> sa.ColumnElement[bool]:
    """Only independently saved Answers belong in the Dataset library.

    Old file Reports predate the generated origin. Their server-side version
    stamp keeps those views private without a rewrite of saved recipes.
    """
    return sa.and_(pins_table.c.origin != "kept_answer_group", ~_report_view_filter())


def _same_live_report_dataset() -> sa.ColumnElement[bool]:
    p, d = pins_table.c, dashboards_table.c
    return sa.and_(
        d.workspace_id == p.workspace_id,
        d.dataset_id == p.dataset_id,
        d.soft_deleted_at.is_(None),
        d.archived_at.is_(None),
    )


def _pin_reference() -> sa.ColumnElement[object]:
    tile = sa.func.jsonb_build_object(
        sa.literal("i", sa.Text), sa.cast(pins_table.c.id, sa.Text)
    )
    return sa.func.jsonb_build_array(tile)


def _visible_report_links(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    pin_ids: Collection[uuid.UUID],
) -> sa.Subquery:
    """Readers see links on the published layout, editors on the current draft."""
    p, d, v = pins_table.c, dashboards_table.c, report_versions_table.c
    editor = report_visible(workspace_id, user_id, editor_only=True)
    layout = sa.case((editor, d.layout), else_=v.layout)
    title = sa.case((editor, d.title), else_=v.title)
    return (
        sa.select(
            p.id.label("pin_id"),
            d.id.label("report_id"),
            title.label("title"),
            d.created_at,
        )
        .select_from(
            pins_table.join(dashboards_table, _same_live_report_dataset()).outerjoin(
                report_versions_table,
                sa.and_(
                    v.workspace_id == workspace_id,
                    v.dashboard_id == d.id,
                    v.id == d.published_version_id,
                ),
            )
        )
        .where(
            p.workspace_id == workspace_id,
            p.id.in_(pin_ids),
            report_visible(workspace_id, user_id),
            layout.contains(_pin_reference()),
        )
        .subquery()
    )


async def visible_report_links(
    workspace_id: uuid.UUID, user_id: uuid.UUID, pin_id: uuid.UUID
) -> list[tuple[uuid.UUID, str]]:
    c = _visible_report_links(workspace_id, user_id, [pin_id]).c
    async with metadata_session() as session:
        rows = await session.execute(
            sa.select(c.report_id, c.title).order_by(
                c.created_at.desc(), c.report_id.desc()
            )
        )
        return [(report_id, title) for report_id, title in rows]


async def visible_report_counts(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID | None,
    pin_ids: Collection[uuid.UUID],
) -> dict[uuid.UUID, int]:
    """Count Reports using each saved Answer without loading private layouts."""
    if not pin_ids or user_id is None:
        return {}
    c = _visible_report_links(workspace_id, user_id, pin_ids).c
    rows = await session.execute(
        sa.select(c.pin_id, sa.func.count()).group_by(c.pin_id)
    )
    return {pin_id: count for pin_id, count in rows}


def refreshable_pin_filter() -> sa.ColumnElement[bool]:
    """A generated view refreshes only while on a live Report in its Dataset."""
    p = pins_table.c
    attached = sa.exists().where(
        _same_live_report_dataset(),
        dashboards_table.c.layout.contains(_pin_reference()),
    )
    return sa.and_(
        p.soft_deleted_at.is_(None),
        p.archived_at.is_(None),
        p.refresh_paused.is_(False),
        sa.or_(~_report_view_filter(), attached),
    )


async def _is_kept_answer_group_child(
    session: AsyncSession, workspace_id: uuid.UUID, pin_id: uuid.UUID
) -> bool:
    return bool(
        await session.scalar(
            sa.select(sa.literal(True))
            .select_from(kept_answer_group_items_table)
            .where(
                kept_answer_group_items_table.c.workspace_id == workspace_id,
                kept_answer_group_items_table.c.pin_id == pin_id,
            )
            .limit(1)
        )
    )


# Consecutive failed refreshes after which the scheduler stops re-running a Pin.
# A derived breaker, never persisted as `refresh_paused` — see
# `get_pins_due_for_refresh`.
CONSECUTIVE_FAILURE_LIMIT = 7


class _UnsetType:
    pass


_UNSET = _UnsetType()


@dataclass(frozen=True, slots=True)
class StoredPin:
    id: uuid.UUID
    workspace_id: uuid.UUID
    dataset_id: uuid.UUID
    conversation_id: uuid.UUID | None
    turn_id: uuid.UUID | None
    title: str
    original_question: str
    sql: str
    widget_spec: dict[str, object]
    prose: str | None
    widget_catalog_version: str
    skill_version: str
    time_reference_mode: str
    last_refreshed_at: datetime | None
    last_refresh_started_at: datetime | None
    last_result_rows: list[dict[str, object]] | None
    last_refresh_error: str | None
    consecutive_failures: int
    refresh_paused: bool
    soft_deleted_at: datetime | None
    created_at: datetime
    created_by: uuid.UUID | None
    dashboard_count: int
    origin: str = "manual"
    semantic_layer_version: str | None = None
    context_policy_version: str | None = None
    # The Pin's recipe. `None` means one statement — `sql` — which is every Pin
    # created before migration 0037. A comparison pill adds a second, named
    # statement, because its delta was computed from a second query.
    statements: list[dict[str, object]] | None = None
    # Set only when the pinned answer carried a comparison pill that no saved
    # query could recompute, so the Pin holds the number alone.
    comparison_unavailable_reason: str | None = None
    # Kept Answer versioning (P8). `current_version_id` is the recipe in
    # force; `create_pin` never leaves it unset. `last_result_version_id`
    # names which version's meaning produced `last_result_rows` — `None`
    # whenever there is no cached result to attribute.
    current_version_id: uuid.UUID | None = None
    last_result_version_id: uuid.UUID | None = None
    archived_at: datetime | None = None
    verification_status: str = "none"
    verified_version_id: uuid.UUID | None = None
    verified_at: datetime | None = None
    verified_by: uuid.UUID | None = None
    verified_semantic_layer_version: str | None = None
    accepted_paraphrases: list[str] = field(default_factory=list)
    # A report view's default period (a `PeriodSpec` as JSON) and what its
    # Reading was written for. Both `None` for a Kept Answer outside a report.
    period_default: dict[str, object] | None = None
    reading_label: dict[str, object] | None = None
    #: Which visual of the turn this Pin keeps; `None` reads as the answer visual.
    visual_id: str | None = None
    # Only populated by get_pin with the recipe, never saved in its meaning.
    file_revision: str | None = None
    #: The view's breakdown declaration (`backend.query.breakdown_slots`).
    breakdown: dict[str, object] | None = None

    @property
    def report_view(self) -> bool:
        return self.origin == "generated" or self.skill_version == FILE_REPORT_VERSION


@dataclass(frozen=True, slots=True)
class PinDraft:
    dataset_id: uuid.UUID
    conversation_id: uuid.UUID | None
    turn_id: uuid.UUID | None
    title: str
    original_question: str
    sql: str
    widget_spec: dict[str, object]
    prose: str | None
    widget_catalog_version: str
    skill_version: str
    created_by: uuid.UUID | None
    origin: str = "manual"
    # Kept for the stored column and for ops, but no longer a question anyone is
    # asked: pinning saves the answer as it stands. Rolling and fixed windows
    # were advertised for three phases without ever being implemented.
    time_reference_mode: str = "as_written"
    semantic_layer_version: str | None = None
    context_policy_version: str | None = None
    statements: list[dict[str, object]] | None = None
    comparison_unavailable_reason: str | None = None
    period_default: dict[str, object] | None = None
    reading_label: dict[str, object] | None = None
    #: Which visual of the turn this Pin keeps; `None` reads as the answer visual.
    visual_id: str | None = None
    #: The view's breakdown declaration (`backend.query.breakdown_slots`).
    breakdown: dict[str, object] | None = None


@dataclass(frozen=True, slots=True)
class StalePinSummary:
    id: uuid.UUID
    dataset_id: uuid.UUID
    dataset_name: str
    title: str
    skill_version: str


async def list_refreshable_pin_ids(
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    *,
    dataset_id: uuid.UUID | None = None,
    dataset_ids: set[uuid.UUID] | None = None,
) -> list[uuid.UUID]:
    """Live pins reachable through one connection, for a bulk refresh.

    ``refresh_paused`` pins are excluded: a human paused them, and "refresh
    everything on this connection" is not a reason to override that. Scoping
    to a single ``dataset_id`` backs the per-row refresh on the same path, so
    the two actions can't drift apart.
    """
    if dataset_ids is not None and not dataset_ids:
        return []

    async with metadata_session() as session:
        stmt = (
            sa.select(pins_table.c.id)
            .join(datasets_table, pins_table.c.dataset_id == datasets_table.c.id)
            .where(
                pins_table.c.workspace_id == workspace_id,
                refreshable_pin_filter(),
                datasets_table.c.connection_id == connection_id,
                datasets_table.c.soft_deleted_at.is_(None),
            )
            .order_by(pins_table.c.created_at)
        )
        if dataset_id is not None:
            stmt = stmt.where(pins_table.c.dataset_id == dataset_id)
        if dataset_ids is not None:
            stmt = stmt.where(pins_table.c.dataset_id.in_(dataset_ids))
        rows = await session.execute(stmt)
        return list(rows.scalars().all())


async def list_stale_pins(
    workspace_id: uuid.UUID,
    current_skill_version: str,
) -> list[StalePinSummary]:
    async with metadata_session() as session:
        result = await session.execute(
            sa.select(
                pins_table.c.id,
                pins_table.c.dataset_id,
                datasets_table.c.table_name,
                pins_table.c.title,
                pins_table.c.skill_version,
            )
            .join(datasets_table, pins_table.c.dataset_id == datasets_table.c.id)
            .where(
                pins_table.c.workspace_id == workspace_id,
                pins_table.c.soft_deleted_at.is_(None),
                pins_table.c.skill_version != current_skill_version,
                datasets_table.c.admin_only.is_(False),
            )
            .order_by(pins_table.c.title)
        )
        rows = result.mappings().all()

    return [
        StalePinSummary(
            id=row["id"],
            dataset_id=row["dataset_id"],
            dataset_name=row["table_name"],
            title=row["title"],
            skill_version=row["skill_version"],
        )
        for row in rows
    ]


async def create_pin(workspace_id: uuid.UUID, draft: PinDraft) -> StoredPin:
    pin_id = uuid.uuid4()
    async with metadata_session() as session:
        dataset_is_sample = await session.scalar(
            sa.select(datasets_table.c.is_sample).where(
                datasets_table.c.workspace_id == workspace_id,
                datasets_table.c.id == draft.dataset_id,
            )
        )
        if dataset_is_sample is None:
            raise ValueError("Dataset not found for workspace.")
        if dataset_is_sample:
            raise SampleDatasetRestriction("The sample dataset does not support pins.")

        model = Pin(
            id=pin_id,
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
            statements=(
                json_safe(draft.statements) if draft.statements is not None else None
            ),
            comparison_unavailable_reason=draft.comparison_unavailable_reason,
            period_default=(
                json_safe(draft.period_default)
                if draft.period_default is not None
                else None
            ),
            reading_label=(
                json_safe(draft.reading_label)
                if draft.reading_label is not None
                else None
            ),
            breakdown=(
                json_safe(draft.breakdown) if draft.breakdown is not None else None
            ),
            created_by=draft.created_by,
        )
        session.add(model)
        await session.flush()

        # A Pin reachable without a current version is a bug — write both in
        # the same transaction rather than a version that follows on later.
        version_id = await create_version_in_session(
            session,
            workspace_id=workspace_id,
            pin_id=pin_id,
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
        model.current_version_id = version_id

        await session.commit()
        await session.refresh(model)

    return to_stored_pin(model)


# Earlier file snapshots have an import time but no opaque revision.
_FILE_REVISION = sa.func.coalesce(
    file_sources_table.c.source["revision"].astext,
    file_sources_table.c.source["imported_at"].astext,
)


async def get_pin(
    workspace_id: uuid.UUID,
    pin_id: uuid.UUID,
    *,
    include_deleted: bool = False,
) -> StoredPin | None:
    async with metadata_session() as session:
        p, f = pins_table.c, file_sources_table.c
        stmt = (
            sa.select(Pin, _FILE_REVISION)
            .outerjoin(
                file_sources_table,
                sa.and_(f.workspace_id == p.workspace_id, f.dataset_id == p.dataset_id),
            )
            .where(p.workspace_id == workspace_id, p.id == pin_id)
        )
        if not include_deleted:
            stmt = stmt.where(pins_table.c.soft_deleted_at.is_(None))

        row = (await session.execute(stmt)).one_or_none()

    if row is None:
        return None
    model, revision = row
    return to_stored_pin(model, file_revision=revision)


async def list_pins_for_dataset(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    *,
    user_id: uuid.UUID | None = None,
    include_deleted: bool = False,
    include_archived: bool = False,
) -> list[StoredPin]:
    async with metadata_session() as session:
        stmt = sa.select(Pin).where(
            pins_table.c.workspace_id == workspace_id,
            pins_table.c.dataset_id == dataset_id,
            standalone_pin_filter(),
        )
        if not include_deleted:
            stmt = stmt.where(pins_table.c.soft_deleted_at.is_(None))
        if not include_archived:
            stmt = stmt.where(pins_table.c.archived_at.is_(None))

        rows = await session.execute(
            stmt.order_by(
                pins_table.c.created_at.desc(),
                pins_table.c.id.desc(),
            )
        )
        models = rows.scalars().all()

        counts = await visible_report_counts(
            session, workspace_id, user_id, [model.id for model in models]
        )
    return [to_stored_pin(m, dashboard_count=counts.get(m.id, 0)) for m in models]


async def soft_delete_pin(
    workspace_id: uuid.UUID,
    pin_id: uuid.UUID,
    *,
    deleted_at: datetime | None = None,
) -> bool:
    async with metadata_session() as session:
        if await _is_kept_answer_group_child(session, workspace_id, pin_id):
            return False
        result = await session.execute(
            sa.update(pins_table)
            .where(
                pins_table.c.workspace_id == workspace_id,
                pins_table.c.id == pin_id,
                pins_table.c.soft_deleted_at.is_(None),
            )
            .values(soft_deleted_at=deleted_at or datetime.now(UTC))
            .returning(pins_table.c.id)
        )
        deleted_id = result.scalar_one_or_none()
        await session.commit()

    return deleted_id is not None


async def restore_pin(
    workspace_id: uuid.UUID,
    pin_id: uuid.UUID,
    *,
    now: datetime | None = None,
    restore_window: timedelta = RESTORE_WINDOW,
) -> RestoreResult:
    resolved_now = now or datetime.now(UTC)

    async with metadata_session() as session:
        row = await session.execute(
            sa.select(pins_table.c.soft_deleted_at).where(
                pins_table.c.workspace_id == workspace_id,
                pins_table.c.id == pin_id,
            )
        )
        soft_deleted_at = row.scalar_one_or_none()

        if soft_deleted_at is None:
            active_exists = await session.scalar(
                sa.select(sa.literal(True)).where(
                    pins_table.c.workspace_id == workspace_id,
                    pins_table.c.id == pin_id,
                    pins_table.c.soft_deleted_at.is_(None),
                )
            )
            return "not_found" if active_exists is None else "restored"

        if soft_deleted_at < resolved_now - restore_window:
            return "expired"

        await session.execute(
            sa.update(pins_table)
            .where(
                pins_table.c.workspace_id == workspace_id,
                pins_table.c.id == pin_id,
            )
            .values(soft_deleted_at=None)
        )
        await session.commit()

    return "restored"


async def archive_pin(
    workspace_id: uuid.UUID,
    pin_id: uuid.UUID,
    *,
    archived_at: datetime | None = None,
) -> StoredPin | None:
    """Compatibility wrapper around the dependency-safe archive transition."""
    status, pin, _dependency_count = await archive_pin_if_unreferenced(
        workspace_id,
        pin_id,
        archived_at=archived_at,
    )
    return pin if status == "archived" else None


async def archive_pin_if_unreferenced(
    workspace_id: uuid.UUID,
    pin_id: uuid.UUID,
    *,
    archived_at: datetime | None = None,
) -> tuple[ArchiveResult, StoredPin | None, int]:
    """Archive only when no active report references the Pin, atomically.

    Application and this transition share the lock order Pin -> dashboards,
    so a concurrent use either attaches first and makes archival refuse, or
    archival wins and makes use refuse. No successful archive can acquire a
    dependency after its check.
    """
    async with metadata_session() as session:
        if await _is_kept_answer_group_child(session, workspace_id, pin_id):
            return "not_found", None, 0
        pin_row = await session.execute(
            sa.select(Pin)
            .where(
                pins_table.c.workspace_id == workspace_id,
                pins_table.c.id == pin_id,
                pins_table.c.soft_deleted_at.is_(None),
            )
            .with_for_update()
        )
        model = pin_row.scalar_one_or_none()
        if model is None:
            return "not_found", None, 0

        d = dashboards_table.c
        # Lock in a stable order inside the subquery. The outer count returns
        # only the number of references, including any hidden from the caller.
        locked_reports = (
            sa.select(d.id)
            .where(
                d.workspace_id == workspace_id,
                d.dataset_id == model.dataset_id,
                d.soft_deleted_at.is_(None),
                d.layout.contains([{"i": str(pin_id)}]),
            )
            .order_by(d.id)
            .with_for_update()
            .subquery()
        )
        dependency_count = await session.scalar(
            sa.select(sa.func.count()).select_from(locked_reports)
        )
        if dependency_count:
            return "in_use", to_stored_pin(model), dependency_count

        model.archived_at = archived_at or datetime.now(UTC)
        await session.commit()
        await session.refresh(model)
        return "archived", to_stored_pin(model), 0


async def unarchive_pin(
    workspace_id: uuid.UUID,
    pin_id: uuid.UUID,
) -> StoredPin | None:
    """The inverse of `archive_pin`. No dependency rule to enforce here --
    putting a Kept Answer back into circulation is never unsafe."""
    async with metadata_session() as session:
        result = await session.execute(
            sa.update(pins_table)
            .where(
                pins_table.c.workspace_id == workspace_id,
                pins_table.c.id == pin_id,
                pins_table.c.soft_deleted_at.is_(None),
            )
            .values(archived_at=None)
            .returning(pins_table.c.id)
        )
        updated_id = result.scalar_one_or_none()
        await session.commit()

    if updated_id is None:
        return None
    return await get_pin(workspace_id, pin_id)


PermanentEraseResult = Literal[
    "erased", "not_found", "not_deleted", "kept_answer_member"
]


#: A tombstoned report-version tile snapshot — everything identifying or
#: displaying the erased artifact (title, prose, SQL, values) is gone. Kept
#: as a bare marker rather than removing the key so a version's tile ids stay
#: enumerable from `tile_snapshots` the same way a live one's would be.
ERASED_TILE_SNAPSHOT: dict[str, object] = {"item_type": "erased"}


async def permanently_erase_pin(
    workspace_id: uuid.UUID,
    pin_id: uuid.UUID,
    *,
    erased_by: uuid.UUID | None = None,
) -> PermanentEraseResult:
    """Atomically remove a trashed Kept Answer and tombstone every report copy.

    Permanent erase is Trash's second confirmation, never a shortcut around
    soft deletion. UX 10.2 draws a hard line ordinary deletion does not:
    "Ordinary deletion of a Kept Answer does not break frozen report-owned
    versions [but] permanent erasure shows dependencies — affected
    publications become unavailable until the artifact is replaced or
    removed and the report is republished." So a published version is never
    silently rewritten to hide the erasure — it is either left as history
    (a past version that is no longer current) or, when it IS the current
    publication, un-published outright:

    - every report_version whose `tile_snapshots` mentions this pin loses
      that tile's cached `report_version_results` row and gets its snapshot
      replaced with a bare tombstone (`ERASED_TILE_SNAPSHOT`) — no title,
      prose, SQL, or value survives the erasure. The version's own `layout`
      is left untouched: history stays truthful about what the version once
      contained, and `restore_report_version` is the one place that later
      drops a tombstoned tile rather than resurrecting a dangling reference.
    - for every Dashboard whose CURRENT `published_version_id` names one of
      those affected versions, the pointer is cleared in this same
      transaction and a `dashboard_audit` row records why — viewers get the
      ordinary pre-first-publish denial until an editor republishes, instead
      of an "immutable" publication that quietly lost a tile.
    - the mutable DRAFT layout is also rewritten, exactly as before: a draft
      may reference the pin too and must not keep a dangling tile.

    All in the same transaction as the hard delete, so a failure cannot
    leave a dangling reference or a partially erased dependency graph.
    Kept-answer version rows cascade from the Pin.
    """
    async with metadata_session() as session:
        if await _is_kept_answer_group_child(session, workspace_id, pin_id):
            return "kept_answer_member"
        result = await session.execute(
            sa.select(pins_table.c.soft_deleted_at)
            .where(
                pins_table.c.workspace_id == workspace_id,
                pins_table.c.id == pin_id,
            )
            .with_for_update()
        )
        row = result.mappings().one_or_none()
        if row is None:
            return "not_found"
        if row["soft_deleted_at"] is None:
            return "not_deleted"

        pin_id_text = str(pin_id)

        # Report versions before Dashboards, matching the existing Pin ->
        # Dashboard lock order: this only locks report_versions rows, which
        # sit "below" Dashboard in that order, not Dashboard itself.
        report_rows = await session.execute(
            sa.select(ReportVersionRecord)
            .where(
                report_versions_table.c.workspace_id == workspace_id,
                report_versions_table.c.tile_snapshots.has_key(pin_id_text),
            )
            .order_by(report_versions_table.c.id.asc())
            .with_for_update()
        )
        affected_report_ids: list[uuid.UUID] = []
        for report in report_rows.scalars().all():
            report.tile_snapshots = {
                **dict(report.tile_snapshots or {}),
                pin_id_text: dict(ERASED_TILE_SNAPSHOT),
            }
            affected_report_ids.append(report.id)
        if affected_report_ids:
            await session.execute(
                sa.delete(report_version_results_table).where(
                    report_version_results_table.c.report_version_id.in_(
                        affected_report_ids
                    ),
                    report_version_results_table.c.tile_id == pin_id_text,
                )
            )
        affected_report_id_set = set(affected_report_ids)

        dashboard_rows = await session.execute(
            sa.select(Dashboard)
            .where(
                dashboards_table.c.workspace_id == workspace_id,
            )
            .with_for_update()
        )
        for dashboard in dashboard_rows.scalars().all():
            current_layout = list(dashboard.layout or [])
            next_layout = [
                item for item in current_layout if str(item.get("i")) != pin_id_text
            ]
            if len(next_layout) != len(current_layout):
                dashboard.layout = next_layout
                dashboard.version = int(dashboard.version) + 1

            if dashboard.published_version_id in affected_report_id_set:
                dashboard.published_version_id = None
                await session.execute(
                    sa.insert(dashboard_audit_table).values(
                        workspace_id=workspace_id,
                        dashboard_id=dashboard.id,
                        event="dashboard.publication_revoked",
                        payload={
                            "pin_id": pin_id_text,
                            "reason": "kept_answer_permanently_erased",
                        },
                        created_by=erased_by,
                    )
                )

        await session.execute(
            sa.delete(pins_table).where(
                pins_table.c.workspace_id == workspace_id,
                pins_table.c.id == pin_id,
            )
        )
        await session.commit()

    return "erased"


async def update_pin(
    workspace_id: uuid.UUID,
    pin_id: uuid.UUID,
    *,
    title: str | None = None,
    prose: str | None | _UnsetType = _UNSET,
    sql: str | None = None,
    widget_spec: dict[str, object] | None = None,
    skill_version: str | None = None,
    widget_catalog_version: str | None = None,
    time_reference_mode: str | None = None,
    last_refreshed_at: datetime | None | _UnsetType = _UNSET,
    last_refresh_started_at: datetime | None | _UnsetType = _UNSET,
    last_result_rows: list[dict[str, object]] | None | _UnsetType = _UNSET,
    last_refresh_error: str | None | _UnsetType = _UNSET,
    consecutive_failures: int | None = None,
    refresh_paused: bool | None = None,
    comparison_unavailable_reason: str | None | _UnsetType = _UNSET,
    expected_current_version_id: uuid.UUID | None | _UnsetType = _UNSET,
    expected_file_revision: str | None = None,
) -> StoredPin | None:
    values: dict[str, object | None] = {}
    if title is not None:
        values["title"] = title
    if not isinstance(prose, _UnsetType):
        values["prose"] = prose
    if sql is not None:
        values["sql"] = sql
    if widget_spec is not None:
        values["widget_spec"] = json_safe(widget_spec)
    if skill_version is not None:
        values["skill_version"] = skill_version
    if widget_catalog_version is not None:
        values["widget_catalog_version"] = widget_catalog_version
    if time_reference_mode is not None:
        values["time_reference_mode"] = time_reference_mode
    if not isinstance(last_refreshed_at, _UnsetType):
        values["last_refreshed_at"] = last_refreshed_at
    if not isinstance(last_refresh_started_at, _UnsetType):
        values["last_refresh_started_at"] = last_refresh_started_at
    if not isinstance(last_result_rows, _UnsetType):
        values["last_result_rows"] = (
            json_safe_rows(last_result_rows) if last_result_rows is not None else None
        )
        # Whatever result lands here was produced under the recipe in force
        # right now — stamp it in the same statement so the two columns can
        # never observably disagree about which version they describe.
        values["last_result_version_id"] = pins_table.c.current_version_id
    if not isinstance(last_refresh_error, _UnsetType):
        values["last_refresh_error"] = last_refresh_error
    if consecutive_failures is not None:
        values["consecutive_failures"] = consecutive_failures
    if refresh_paused is not None:
        values["refresh_paused"] = refresh_paused
    if not isinstance(comparison_unavailable_reason, _UnsetType):
        values["comparison_unavailable_reason"] = comparison_unavailable_reason

    if not values:
        return await get_pin(workspace_id, pin_id)

    async with metadata_session() as session:
        predicates = [
            pins_table.c.workspace_id == workspace_id,
            pins_table.c.id == pin_id,
            pins_table.c.soft_deleted_at.is_(None),
        ]
        if expected_file_revision is not None:
            # Take the same lock order as file replacement (source, then Pin).
            # After waiting for a concurrent replacement PostgreSQL rechecks
            # the revision before granting the shared lock.
            f = file_sources_table.c
            current = await session.scalar(
                sa.select(f.dataset_id)
                .where(
                    f.workspace_id == workspace_id,
                    f.dataset_id
                    == sa.select(pins_table.c.dataset_id)
                    .where(*predicates)
                    .scalar_subquery(),
                    _FILE_REVISION == expected_file_revision,
                )
                .with_for_update(read=True)
            )
            if current is None:
                return None
            predicates.append(pins_table.c.dataset_id == current)
        if not isinstance(expected_current_version_id, _UnsetType):
            predicates.append(pins_table.c.archived_at.is_(None))
            predicates.append(
                pins_table.c.current_version_id.is_(None)
                if expected_current_version_id is None
                else pins_table.c.current_version_id == expected_current_version_id
            )
        result = await session.execute(
            sa.update(pins_table)
            .where(*predicates)
            .values(**values)
            .returning(pins_table.c.id)
        )
        updated_id = result.scalar_one_or_none()
        await session.commit()

    if updated_id is None:
        return None
    return await get_pin(workspace_id, pin_id)


class KeptAnswerArchived(Exception):
    """The Kept Answer is archived; its recipe cannot change."""


async def revise_pin_recipe_in_session(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    pin_id: uuid.UUID,
    *,
    change_reason: str,
    changed_by: uuid.UUID | None,
    sql: str | None = None,
    statements: list[dict[str, object]] | None | _UnsetType = _UNSET,
    widget_spec: dict[str, object] | None = None,
    semantic_layer_version: str | None | _UnsetType = _UNSET,
    widget_catalog_version: str | None = None,
    skill_version: str | None = None,
    prose: str | None | _UnsetType = _UNSET,
    title: str | None = None,
) -> tuple[Pin, uuid.UUID | None] | None:
    """Apply the one recipe-revision algorithm inside a caller transaction.

    Every supplied field is written to the row regardless of whether the
    meaning changed — an edit that only retitles or reprojects the widget is
    a legitimate call here too. Whether a new immutable version gets minted
    depends solely on `meaning_changes`: unsupplied fields resolve to the
    pin's current value, so a caller that passes nothing meaning-bearing
    reliably produces no version.

    A meaning change clears the cached result. A result computed under the
    old meaning must never be displayed as if it answers the new one — the
    next refresh (or a manual one) fills it back in under the version that
    now applies.
    """
    # Deferred: see the module-level `TYPE_CHECKING` note on `RecipeMeaning`.
    from backend.kept_answers.recipe import meaning_changes, meaning_from_fields

    result = await session.execute(
        sa.select(Pin)
        .where(
            pins_table.c.workspace_id == workspace_id,
            pins_table.c.id == pin_id,
            pins_table.c.soft_deleted_at.is_(None),
        )
        .with_for_update()
    )
    model = result.scalar_one_or_none()
    if model is None:
        return None
    if await _is_kept_answer_group_child(session, workspace_id, pin_id):
        raise ValueError("A group-owned Pin cannot be edited independently.")
    if model.archived_at is not None:
        raise KeptAnswerArchived(
            "This Kept Answer is archived; its recipe cannot change."
        )

    pin_before = to_stored_pin(model)
    meaning_before = meaning_of_pin(pin_before)

    resolved_sql = sql if sql is not None else pin_before.sql
    resolved_statements = (
        pin_before.statements if isinstance(statements, _UnsetType) else statements
    )
    resolved_widget_spec = (
        widget_spec if widget_spec is not None else pin_before.widget_spec
    )
    resolved_semantic_layer_version = (
        pin_before.semantic_layer_version
        if isinstance(semantic_layer_version, _UnsetType)
        else semantic_layer_version
    )
    resolved_widget_catalog_version = (
        widget_catalog_version
        if widget_catalog_version is not None
        else pin_before.widget_catalog_version
    )
    resolved_skill_version = (
        skill_version if skill_version is not None else pin_before.skill_version
    )

    meaning_after: RecipeMeaning = meaning_from_fields(
        sql=resolved_sql,
        statements=resolved_statements,
        semantic_layer_version=resolved_semantic_layer_version,
    )
    changed_fields = meaning_changes(meaning_before, meaning_after)

    if title is not None:
        model.title = title
    if not isinstance(prose, _UnsetType):
        model.prose = prose
    model.sql = resolved_sql
    model.statements = (
        cast("list[dict[str, object]]", json_safe(resolved_statements))
        if resolved_statements is not None
        else None
    )
    model.widget_spec = cast("dict[str, object]", json_safe(resolved_widget_spec))
    model.semantic_layer_version = resolved_semantic_layer_version
    model.widget_catalog_version = resolved_widget_catalog_version
    model.skill_version = resolved_skill_version

    version_id: uuid.UUID | None = None
    if changed_fields:
        next_version = await session.scalar(
            sa.select(
                sa.func.coalesce(sa.func.max(kept_answer_versions_table.c.version), 0)
                + 1
            ).where(kept_answer_versions_table.c.pin_id == pin_id)
        )
        version_id = await create_version_in_session(
            session,
            workspace_id=workspace_id,
            pin_id=pin_id,
            version=int(next_version or 1),
            change_reason=change_reason,
            changed_fields=changed_fields,
            created_by=changed_by,
            sql=resolved_sql,
            statements=resolved_statements,
            widget_spec=resolved_widget_spec,
            semantic_layer_version=resolved_semantic_layer_version,
            widget_catalog_version=resolved_widget_catalog_version,
            skill_version=resolved_skill_version,
            time_reference_mode=model.time_reference_mode,
        )
        model.current_version_id = version_id
        # A result computed under the old meaning must never be displayed
        # as the new meaning's answer.
        model.last_result_rows = None
        model.last_result_version_id = None
        model.last_refreshed_at = None
        model.last_refresh_error = None
        model.consecutive_failures = 0
        if model.verification_status == "verified":
            model.verification_status = "needs_reverification"

    await session.flush()
    return model, version_id


async def revise_pin_recipe(
    workspace_id: uuid.UUID,
    pin_id: uuid.UUID,
    *,
    change_reason: str,
    changed_by: uuid.UUID | None,
    sql: str | None = None,
    statements: list[dict[str, object]] | None | _UnsetType = _UNSET,
    widget_spec: dict[str, object] | None = None,
    semantic_layer_version: str | None | _UnsetType = _UNSET,
    widget_catalog_version: str | None = None,
    skill_version: str | None = None,
    prose: str | None | _UnsetType = _UNSET,
    title: str | None = None,
) -> tuple[StoredPin, StoredKeptAnswerVersion | None] | None:
    """The only public writer allowed to change a Kept Answer's meaning."""
    async with metadata_session() as session:
        revised = await revise_pin_recipe_in_session(
            session,
            workspace_id,
            pin_id,
            change_reason=change_reason,
            changed_by=changed_by,
            sql=sql,
            statements=statements,
            widget_spec=widget_spec,
            semantic_layer_version=semantic_layer_version,
            widget_catalog_version=widget_catalog_version,
            skill_version=skill_version,
            prose=prose,
            title=title,
        )
        if revised is None:
            return None
        model, version_id = revised
        await session.commit()
        await session.refresh(model)

    pin = to_stored_pin(model)
    version = await get_version(workspace_id, version_id) if version_id else None
    return pin, version


async def get_pins_due_for_refresh(
    *,
    refresh_before: datetime,
    limit: int | None = 50,
) -> list[StoredPin]:
    """Pins the *scheduler* should re-run: not paused, not broken, not fresh.

    The failure circuit-breaker is applied here rather than stored, so that
    ``refresh_paused`` carries exactly one meaning — a person paused this Pin.
    Writing the breaker into the same column made a single successful manual
    refresh silently un-pause a Pin its owner had deliberately stopped. A human
    asking to refresh (``list_refreshable_pin_ids``) is still allowed to retry a
    pin past the threshold: that is the recovery path, not the hammering one.
    """
    async with metadata_session() as session:
        stmt = (
            sa.select(Pin)
            .where(
                refreshable_pin_filter(),
                pins_table.c.consecutive_failures < CONSECUTIVE_FAILURE_LIMIT,
                sa.or_(
                    pins_table.c.last_refreshed_at.is_(None),
                    pins_table.c.last_refreshed_at < refresh_before,
                ),
            )
            .order_by(pins_table.c.last_refreshed_at.asc().nulls_first())
        )
        if limit is not None:
            stmt = stmt.limit(limit)
        rows = await session.execute(stmt)
        models = rows.scalars().all()

    return [to_stored_pin(m) for m in models]


def to_stored_pin(
    model: Pin, *, dashboard_count: int = 0, file_revision: str | None = None
) -> StoredPin:
    return StoredPin(
        id=model.id,
        workspace_id=model.workspace_id,
        dataset_id=model.dataset_id,
        conversation_id=model.conversation_id,
        turn_id=model.turn_id,
        visual_id=model.visual_id,
        title=model.title,
        original_question=model.original_question,
        sql=model.sql,
        widget_spec=dict(model.widget_spec),
        prose=model.prose,
        widget_catalog_version=model.widget_catalog_version,
        skill_version=model.skill_version,
        time_reference_mode=model.time_reference_mode,
        statements=(
            [dict(statement) for statement in model.statements]
            if model.statements is not None
            else None
        ),
        comparison_unavailable_reason=model.comparison_unavailable_reason,
        last_refreshed_at=model.last_refreshed_at,
        last_refresh_started_at=model.last_refresh_started_at,
        last_result_rows=(
            list(model.last_result_rows) if model.last_result_rows is not None else None
        ),
        last_refresh_error=model.last_refresh_error,
        consecutive_failures=int(model.consecutive_failures),
        refresh_paused=bool(model.refresh_paused),
        soft_deleted_at=model.soft_deleted_at,
        created_at=model.created_at,
        created_by=model.created_by,
        dashboard_count=dashboard_count,
        origin=model.origin,
        semantic_layer_version=model.semantic_layer_version,
        context_policy_version=model.context_policy_version,
        current_version_id=model.current_version_id,
        last_result_version_id=model.last_result_version_id,
        archived_at=model.archived_at,
        verification_status=model.verification_status,
        verified_version_id=model.verified_version_id,
        verified_at=model.verified_at,
        verified_by=model.verified_by,
        verified_semantic_layer_version=model.verified_semantic_layer_version,
        accepted_paraphrases=list(model.accepted_paraphrases),
        period_default=(
            dict(model.period_default) if model.period_default is not None else None
        ),
        reading_label=(
            dict(model.reading_label) if model.reading_label is not None else None
        ),
        file_revision=file_revision,
        breakdown=(dict(model.breakdown) if model.breakdown is not None else None),
    )
