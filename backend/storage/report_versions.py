"""Immutable report publications and their version-bound result caches."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from typing import Literal

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from backend.kept_answers.keep import UNTITLED_REPORT_TITLE
from backend.models.schema import (
    Dashboard,
    Dataset,
    KeptAnswerVersion,
    Pin,
    ReportVersionRecord,
    dashboard_audit_table,
    dashboard_share_links_table,
    dashboards_table,
    datasets_table,
    pins_table,
    report_version_results_table,
    report_versions_table,
)
from backend.observability.purposes import REPORT_REFRESH
from backend.pin_refresh.engine import RecipeExecutionResult, execute_pin_recipe
from backend.query.dialect import Dialect
from backend.query.period_slots import period_slots_in
from backend.query.population import (
    population_conditions,
    views_counting_different_rows,
)
from backend.reports.titles import (
    FALLBACK_REPORT_TITLE,
    title_override,
    title_overrides,
)
from backend.shared.config import get_settings
from backend.shared.db import metadata_session
from backend.shared.jsonable import json_safe
from backend.storage.dashboard_operations import (
    RestoreVersionOp,
    draft_snapshot,
    record_operation_in_session,
)
from backend.storage.kept_answer_versions import get_version
from backend.storage.pins import StoredPin, get_pin

# Titles no editor ever typed on purpose — the system default a Kept-Answer
# Keep assigns (`UNTITLED_REPORT_TITLE`) and the title cleaner's fallback
# (`FALLBACK_REPORT_TITLE`). Reused here (rather than redefined) so the
# publish-readiness title check can never drift from the one place each
# constant is actually assigned.
_PLACEHOLDER_TITLES = (UNTITLED_REPORT_TITLE, FALLBACK_REPORT_TITLE)
_PLACEHOLDER_TITLE_FOLDS = frozenset(title.casefold() for title in _PLACEHOLDER_TITLES)

# REP-012 / UX 8.1: publishing requires a nonempty title the editor has
# explicitly accepted — not merely a system default or an agent suggestion
# nobody looked at. Two distinct messages so the frontend (which gets no
# separate reason code, only `code: "title_required"`) can tell which of the
# two title problems is in play and render the right inline prompt.
TITLE_EMPTY_OR_PLACEHOLDER_MESSAGE = "Name this report before publishing."
TITLE_NOT_ACCEPTED_MESSAGE = "Confirm the report title before publishing."

PublishRefusalCode = Literal[
    "not_found",
    "version_conflict",
    "title_required",
    "unacknowledged_gaps",
    "invalid_artifact",
    "result_not_current",
    "source_outage_ack_required",
    "cached_result_too_old",
]
RestoreResult = Literal["not_found", "version_conflict"]
RefreshStatus = Literal["refreshed", "failed", "superseded", "not_found"]

# A refresh's `refresh_started_at` marker is cleared on every exit path (see
# `refresh_published_report`), but a marker written by a process that was
# killed outright (no Python exception to unwind, nothing to run a `finally`)
# can still be left set. Any caller that *reads* the marker to decide whether
# a refresh is already in flight (the daily scheduler, the open-time
# background refresh) must treat one older than this bound as abandoned
# rather than as a live refresh blocking all future ones. Mirrors
# `backend.jobs.worker.DEFAULT_LEASE_SECONDS` (15 minutes) — not imported
# directly to avoid a cycle (`worker` -> `jobs.handlers` -> this module).
REPORT_REFRESH_ABANDONED_AFTER_SECONDS = 15 * 60

INTERRUPTED_REFRESH_ERROR = "Refresh was interrupted before it could finish."

# REP-019 privacy: the raw refresh failure (customer DB host/port, internal
# tile/pin ids — whatever the driver put in the exception text) is fine for
# an editor to see and act on, but a read-only Report viewer gets only this:
# honest that the refresh failed and the tile is showing stale-but-good data,
# with nothing about *why* that could identify internal infrastructure. Kept
# non-null (never swapped for `None`) so the viewer surface still renders the
# failed/stale state instead of looking like a clean refresh.
PUBLIC_REFRESH_ERROR_MESSAGE = (
    "The latest refresh couldn't reach the data source. "
    "Showing the last successful results."
)


def refresh_in_progress(
    refresh_started_at: datetime | None, *, now: datetime | None = None
) -> bool:
    """True when ``refresh_started_at`` marks a live, non-abandoned refresh."""
    if refresh_started_at is None:
        return False
    return (now or datetime.now(UTC)) - refresh_started_at < timedelta(
        seconds=REPORT_REFRESH_ABANDONED_AFTER_SECONDS
    )


class ReportPublishRefused(Exception):
    def __init__(
        self,
        code: PublishRefusalCode,
        message: str,
        *,
        tile_id: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        # Set when the refusal is about one specific tile, so the API layer
        # can put it in the 422 detail alongside `code`/`message`.
        self.tile_id = tile_id


PublishBlockerCode = Literal[
    "title_required", "invalid_artifact", "result_not_current", "cached_result_too_old"
]


@dataclass(frozen=True, slots=True)
class PublishBlocker:
    """One reason publishing is refused outright — never fixed by an
    acknowledgement (contrast an unacknowledged gap or source outage, which
    a caller can accept and proceed past)."""

    code: PublishBlockerCode
    tile_id: str | None
    tile_title: str | None
    message: str


@dataclass(frozen=True, slots=True)
class PublishGap:
    """One intentional pending section — publishable once acknowledged."""

    key: str
    title: str | None
    message: str


@dataclass(frozen=True, slots=True)
class SourceOutageInfo:
    required: bool
    tile_ids: tuple[str, ...]
    oldest_cached_at: datetime | None
    max_age_seconds: int


@dataclass(frozen=True, slots=True)
class RecipeChange:
    tile_id: str
    tile_title: str | None
    reason: Literal["recipe_revised", "added", "removed"]


@dataclass(frozen=True, slots=True)
class DraftChanges:
    has_unpublished_changes: bool
    draft_changes: tuple[str, ...]
    recipe_changes: tuple[RecipeChange, ...]


@dataclass(frozen=True, slots=True)
class PublishReadiness:
    dashboard_version: int
    can_publish: bool
    blockers: tuple[PublishBlocker, ...]
    gaps: tuple[PublishGap, ...]
    source_outage: SourceOutageInfo
    published_version: int | None
    has_unpublished_changes: bool
    draft_changes: tuple[str, ...]
    recipe_changes: tuple[RecipeChange, ...]
    # The draft's current (stripped) title, and whether an editor has
    # explicitly accepted it (REP-012 / UX 8.1) — so the Publish dialog can
    # prompt for acceptance inline without a separate round trip.
    title: str
    title_accepted: bool
    title_status: Literal["accepted", "needs_confirmation", "needs_name"]


@dataclass(frozen=True, slots=True)
class StoredReportVersionResult:
    tile_id: str
    kept_answer_version_id: uuid.UUID | None
    result_rows: list[dict[str, object]] | None
    widget_spec: dict[str, object] | None
    refreshed_at: datetime | None
    refresh_error: str | None


@dataclass(frozen=True, slots=True)
class StoredReportVersion:
    id: uuid.UUID
    workspace_id: uuid.UUID
    dashboard_id: uuid.UUID
    version: int
    source_dashboard_version: int
    title: str
    layout: list[dict[str, object]]
    controls: dict[str, object] | None
    tile_snapshots: dict[str, dict[str, object]]
    acknowledged_gaps: list[dict[str, object]]
    last_refreshed_at: datetime | None
    last_refresh_error: str | None
    refresh_started_at: datetime | None
    published_at: datetime
    published_by: uuid.UUID | None
    results: dict[str, StoredReportVersionResult]


@dataclass(frozen=True, slots=True)
class ReportRefreshResult:
    status: RefreshStatus
    report: StoredReportVersion | None
    error: str | None
    # What *this* refresh executed, by tile, whether or not it could be saved
    # (a failure later in the loop or a newer refresh discards the swap). These
    # values came from the stored SQL just now; ``report`` holds older caches.
    executions: dict[str, RecipeExecutionResult] = field(default_factory=dict)
    #: The tile whose execution failed, when ``status`` is ``failed``.
    failed_tile_id: str | None = None


def _gap_key(gap: dict[str, object]) -> str:
    placement = gap.get("section_placement")
    if isinstance(placement, str) and placement.strip():
        return placement.strip()
    index = gap.get("index")
    if isinstance(index, int):
        return str(index)
    return ""


def _gap_item(gap: dict[str, object]) -> PublishGap:
    raw_title = gap.get("title")
    title = raw_title if isinstance(raw_title, str) else None
    message = (
        f"'{title}' did not build and will publish without it."
        if title
        else "A requested section did not build and will publish without it."
    )
    return PublishGap(key=_gap_key(gap), title=title, message=message)


def _layout_pin_ids(layout: list[dict[str, object]]) -> tuple[uuid.UUID, ...]:
    """Every parseable pin id referenced by ``layout``, skipping the rest.

    Permissive on purpose: a malformed/missing ``i`` is a per-tile
    `PublishBlocker` (`invalid_artifact`) surfaced by
    `_evaluate_tile_readiness`, not a reason to abort gathering the ids that
    ARE valid — the readiness endpoint must still report every other tile's
    state, and `publish_report` must still be able to lock every pin it can.
    """
    ids: set[uuid.UUID] = set()
    for item in layout:
        if item.get("item_type") == "decoration":
            continue
        raw = item.get("i")
        if not isinstance(raw, str):
            continue
        try:
            ids.add(uuid.UUID(raw))
        except ValueError:
            continue
    return tuple(sorted(ids, key=str))


@dataclass(frozen=True, slots=True)
class _TileReadiness:
    tile_id: str
    pin: Pin | None
    version: KeptAnswerVersion | None
    blocker: PublishBlocker | None
    outage: bool


async def _evaluate_tile_readiness(
    session: AsyncSession,
    dashboard: Dashboard,
    item: dict[str, object],
    pins_by_id: dict[uuid.UUID, Pin],
    *,
    now: datetime,
    max_publish_age: timedelta,
) -> _TileReadiness:
    """Evaluate one non-decoration layout item against every publish rule.

    The single place both `publish_report` (raise on the first blocker,
    under its locks) and the readiness endpoint (collect every blocker,
    read-only) get their per-tile verdict from — so the two can never
    disagree about whether a given tile blocks publishing.
    """
    raw = item.get("i")
    tile_id = raw if isinstance(raw, str) else str(raw)
    if not isinstance(raw, str):
        return _TileReadiness(
            tile_id,
            None,
            None,
            PublishBlocker(
                code="invalid_artifact",
                tile_id=tile_id or None,
                tile_title=None,
                message="A report tile has no valid answer identity.",
            ),
            False,
        )
    try:
        pin_id = uuid.UUID(raw)
    except ValueError:
        return _TileReadiness(
            tile_id,
            None,
            None,
            PublishBlocker(
                code="invalid_artifact",
                tile_id=tile_id,
                tile_title=None,
                message="A report tile has no valid answer identity.",
            ),
            False,
        )

    pin = pins_by_id.get(pin_id)
    if (
        pin is None
        or pin.dataset_id != dashboard.dataset_id
        or pin.soft_deleted_at is not None
        or pin.archived_at is not None
        or pin.current_version_id is None
    ):
        return _TileReadiness(
            tile_id,
            pin,
            None,
            PublishBlocker(
                code="invalid_artifact",
                tile_id=tile_id,
                tile_title=pin.title if pin is not None else None,
                message=f"Tile {tile_id} does not reference an active Kept Answer.",
            ),
            False,
        )
    if (
        pin.last_result_rows is None
        or pin.last_result_version_id != pin.current_version_id
    ):
        return _TileReadiness(
            tile_id,
            pin,
            None,
            PublishBlocker(
                code="result_not_current",
                tile_id=tile_id,
                tile_title=pin.title,
                message=f"Tile {tile_id} must refresh successfully before publishing.",
            ),
            False,
        )

    outage = bool(pin.last_refresh_error)
    # A Kept Answer's initial cached rows were computed immediately before
    # creation. Older paths did not stamp last_refreshed_at until a later
    # refresh, so created_at is the conservative age of that first result.
    result_timestamp = pin.last_refreshed_at or pin.created_at
    if outage and now - result_timestamp > max_publish_age:
        return _TileReadiness(
            tile_id,
            pin,
            None,
            PublishBlocker(
                code="cached_result_too_old",
                tile_id=tile_id,
                tile_title=pin.title,
                message=(
                    "The cached result is older than the "
                    "administrator-defined publish limit."
                ),
            ),
            outage,
        )

    version = await session.get(KeptAnswerVersion, pin.current_version_id)
    if version is None or version.pin_id != pin.id:
        return _TileReadiness(
            tile_id,
            pin,
            None,
            PublishBlocker(
                code="invalid_artifact",
                tile_id=tile_id,
                tile_title=pin.title,
                message=f"Tile {tile_id} has no immutable recipe version.",
            ),
            outage,
        )

    return _TileReadiness(tile_id, pin, version, None, outage)


async def _evaluate_publish_readiness_core(
    session: AsyncSession,
    dashboard: Dashboard,
    layout: list[dict[str, object]],
    pins_by_id: dict[uuid.UUID, Pin],
) -> tuple[list[PublishBlocker], list[PublishGap], list[str], list[_TileReadiness]]:
    """Blockers + gaps + outage tile ids + per-tile detail, in one pass.

    Read-only and lock-agnostic: callers decide their own locking (or none).
    Returns EVERY blocker found, not just the first — `publish_report`
    picks the first to raise with; the readiness endpoint returns them all.
    """
    now = datetime.now(UTC)
    max_publish_age = timedelta(
        seconds=get_settings().etchbi_report_max_publish_age_seconds
    )
    blockers: list[PublishBlocker] = []

    title = dashboard.title.strip()
    accepted_title: str | None = dashboard.accepted_title  # type: ignore[attr-defined]
    if not title or title.casefold() in _PLACEHOLDER_TITLE_FOLDS:
        blockers.append(
            PublishBlocker(
                code="title_required",
                tile_id=None,
                tile_title=None,
                message=TITLE_EMPTY_OR_PLACEHOLDER_MESSAGE,
            )
        )
    elif accepted_title != title:
        blockers.append(
            PublishBlocker(
                code="title_required",
                tile_id=None,
                tile_title=None,
                message=TITLE_NOT_ACCEPTED_MESSAGE,
            )
        )

    tile_results: list[_TileReadiness] = []
    outage_tile_ids: list[str] = []
    for item in layout:
        if item.get("item_type") == "decoration":
            continue
        readiness = await _evaluate_tile_readiness(
            session,
            dashboard,
            item,
            pins_by_id,
            now=now,
            max_publish_age=max_publish_age,
        )
        tile_results.append(readiness)
        if readiness.outage:
            outage_tile_ids.append(readiness.tile_id)
        if readiness.blocker is not None:
            blockers.append(readiness.blocker)

    raw_pending = list(dashboard.pending_sections or [])  # type: ignore[attr-defined]
    gaps = [_gap_item(dict(gap)) for gap in raw_pending]
    return blockers, gaps, outage_tile_ids, tile_results


async def publish_report(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    *,
    expected_dashboard_version: int,
    published_by: uuid.UUID,
    acknowledged_gap_keys: frozenset[str] = frozenset(),
    acknowledge_source_outage: bool = False,
) -> StoredReportVersion:
    """Publish one exact draft revision in a single transaction.

    Pin rows are locked before the Dashboard row, matching governed reuse's
    Pin→report order. The dashboard version check then proves the pre-read
    layout used to choose those locks is still the layout being published.
    """
    async with metadata_session() as session:
        preview = await session.execute(
            sa.select(
                dashboards_table.c.layout,
                dashboards_table.c.version,
                Dataset.engine.label("engine"),
            ).where(
                datasets_table.c.workspace_id == workspace_id,
                datasets_table.c.id == dashboards_table.c.dataset_id,
                dashboards_table.c.workspace_id == workspace_id,
                dashboards_table.c.id == dashboard_id,
                dashboards_table.c.soft_deleted_at.is_(None),
            )
        )
        preview_row = preview.one_or_none()
        if preview_row is None:
            raise ReportPublishRefused("not_found", "Report not found.")
        dialect = Dialect.of(preview_row)
        if int(preview_row.version) != expected_dashboard_version:
            raise ReportPublishRefused(
                "version_conflict", "The draft changed before it could be published."
            )
        preview_layout = [dict(item) for item in list(preview_row.layout or [])]
        pin_ids = _layout_pin_ids(preview_layout)

        pins_by_id: dict[uuid.UUID, Pin] = {}
        if pin_ids:
            pin_rows = await session.execute(
                sa.select(Pin)
                .where(
                    pins_table.c.workspace_id == workspace_id,
                    pins_table.c.id.in_(pin_ids),
                )
                .order_by(pins_table.c.id.asc())
                .with_for_update()
            )
            pins_by_id = {pin.id: pin for pin in pin_rows.scalars().all()}

        dashboard_row = await session.execute(
            sa.select(Dashboard)
            .where(
                dashboards_table.c.workspace_id == workspace_id,
                dashboards_table.c.id == dashboard_id,
                dashboards_table.c.soft_deleted_at.is_(None),
            )
            .with_for_update()
        )
        dashboard = dashboard_row.scalar_one_or_none()
        if dashboard is None:
            raise ReportPublishRefused("not_found", "Report not found.")
        if int(dashboard.version) != expected_dashboard_version:
            raise ReportPublishRefused(
                "version_conflict", "The draft changed before it could be published."
            )
        layout = [dict(item) for item in list(dashboard.layout or [])]
        if layout != preview_layout:
            raise ReportPublishRefused(
                "version_conflict", "The draft changed before it could be published."
            )

        title = dashboard.title.strip()

        (
            blockers,
            gaps,
            outage_tile_ids,
            tile_results,
        ) = await _evaluate_publish_readiness_core(
            session, dashboard, layout, pins_by_id
        )
        if blockers:
            first = blockers[0]
            raise ReportPublishRefused(first.code, first.message, tile_id=first.tile_id)

        missing_gap_keys = {
            gap.key for gap in gaps if gap.key not in acknowledged_gap_keys
        }
        if missing_gap_keys:
            raise ReportPublishRefused(
                "unacknowledged_gaps",
                "Acknowledge every intentional report gap before publishing.",
            )
        if outage_tile_ids and not acknowledge_source_outage:
            raise ReportPublishRefused(
                "source_outage_ack_required",
                "Acknowledge the source outage before publishing cached results.",
            )

        raw_pending = list(dashboard.pending_sections or [])  # type: ignore[attr-defined]
        tile_snapshots: dict[str, dict[str, object]] = {}
        result_values: list[dict[str, object | None]] = []
        report_view_sql: list[tuple[str, str]] = []
        for item in layout:
            if item.get("item_type") != "decoration":
                continue
            tile_id = str(item.get("i", ""))
            tile_snapshots[tile_id] = {
                "item_type": "decoration",
                "widget_spec": json_safe(item.get("widget_spec")),
            }
        titles = title_overrides(layout)
        for readiness in tile_results:
            # Every blocker was cleared above, so a pin/version pair was
            # resolved for every non-decoration tile.
            pin = readiness.pin
            version = readiness.version
            assert pin is not None and version is not None
            tile_id = readiness.tile_id
            tile_snapshots[tile_id] = {
                "item_type": "pin",
                "pin_id": str(pin.id),
                "kept_answer_version_id": str(version.id),
                "pin_title": titles.get(tile_id, pin.title),
                "pin_original_question": pin.original_question,
                "prose": pin.prose,
                # What the Reading was written for, and the view's default
                # period, frozen with it so a viewer sees the publication's own
                # label rather than whatever the draft's view says later.
                "period_default": json_safe(pin.period_default),
                # The breakdown declaration is frozen with the publication too,
                # so its readers can switch the same columns the publisher had.
                "breakdown": json_safe(pin.breakdown),
                "reading_label": json_safe(pin.reading_label),
                "period_applies": (
                    any(period_slots_in(sql) for sql in _version_sql(version))
                    if pin.period_default is not None
                    else None
                ),
                "period_compares": (
                    any(
                        period_slots_in(sql) & {"previous_start", "previous_end"}
                        for sql in _version_sql(version)
                    )
                    if pin.period_default is not None
                    else None
                ),
                "population": (
                    population_conditions(version.sql, dialect=dialect)
                    if pin.period_default is not None
                    else None
                ),
                "origin": pin.origin,
                "source_turn_id": str(pin.turn_id) if pin.turn_id else None,
                "source_conversation_id": (
                    str(pin.conversation_id) if pin.conversation_id else None
                ),
            }
            result_values.append(
                {
                    "tile_id": tile_id,
                    "kept_answer_version_id": version.id,
                    "result_rows": json_safe(pin.last_result_rows),
                    "widget_spec": json_safe(pin.widget_spec),
                    "refreshed_at": pin.last_refreshed_at or pin.created_at,
                    "refresh_error": pin.last_refresh_error,
                }
            )
            if pin.period_default is not None:
                report_view_sql.append((tile_id, version.sql))
        # RB-11: a view counting different rows from the others says so to the
        # publication's readers too.
        differing = set(views_counting_different_rows(report_view_sql, dialect=dialect))
        for tile_id, tile_snapshot in tile_snapshots.items():
            if tile_snapshot.get("population") is not None:
                tile_snapshot["population_differs"] = tile_id in differing

        next_version = (
            int(
                await session.scalar(
                    sa.select(
                        sa.func.coalesce(
                            sa.func.max(report_versions_table.c.version), 0
                        )
                    ).where(report_versions_table.c.dashboard_id == dashboard_id)
                )
                or 0
            )
            + 1
        )
        report_version = ReportVersionRecord(
            id=uuid.uuid4(),
            workspace_id=workspace_id,
            dashboard_id=dashboard_id,
            version=next_version,
            source_dashboard_version=int(dashboard.version),
            title=title,
            layout=json_safe(layout),
            controls=json_safe(dashboard.controls)
            if dashboard.controls is not None
            else None,
            tile_snapshots=json_safe(tile_snapshots),
            acknowledged_gaps=json_safe(raw_pending),
            # A report is only as fresh as its stalest data-bearing tile.
            last_refreshed_at=min(
                (
                    value["refreshed_at"]
                    for value in result_values
                    if isinstance(value["refreshed_at"], datetime)
                ),
                default=None,
            ),
            last_refresh_error=None,
            refresh_started_at=None,
            published_by=published_by,
        )
        session.add(report_version)
        await session.flush()
        if result_values:
            await session.execute(
                sa.insert(report_version_results_table),
                [
                    {"report_version_id": report_version.id, **value}
                    for value in result_values
                ],
            )
        # Older versions let an editor issue a link for an unpublished
        # draft. First publication must not silently activate those links.
        if dashboard.published_version_id is None:
            retired = await session.scalars(
                sa.update(dashboard_share_links_table)
                .where(
                    dashboard_share_links_table.c.workspace_id == workspace_id,
                    dashboard_share_links_table.c.dashboard_id == dashboard_id,
                    dashboard_share_links_table.c.revoked_at.is_(None),
                )
                .values(revoked_at=sa.func.now())
                .returning(dashboard_share_links_table.c.id)
            )
            if link_ids := retired.all():
                await session.execute(
                    sa.insert(dashboard_audit_table),
                    [
                        {
                            "workspace_id": workspace_id,
                            "dashboard_id": dashboard_id,
                            "event": "dashboard.share_link_revoked",
                            "payload": {"link_id": str(link_id)},
                            "created_by": published_by,
                        }
                        for link_id in link_ids
                    ],
                )
        dashboard.published_version_id = report_version.id
        dashboard.version = int(dashboard.version) + 1
        await session.execute(
            sa.insert(dashboard_audit_table).values(
                workspace_id=workspace_id,
                dashboard_id=dashboard_id,
                event="dashboard.published",
                payload={
                    "report_version_id": str(report_version.id),
                    "report_version": next_version,
                    "source_dashboard_version": expected_dashboard_version,
                    "acknowledged_gap_keys": sorted(acknowledged_gap_keys),
                    "acknowledged_source_outage": acknowledge_source_outage,
                },
                created_by=published_by,
            )
        )
        await session.commit()
        await session.refresh(report_version)
        return await _stored_with_results(session, report_version)


async def evaluate_publish_readiness(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
) -> PublishReadiness | None:
    """Read-only publish-readiness check — no locks, may run at any time.

    Uses the exact same `_evaluate_publish_readiness_core` blocker/gap/
    outage evaluation `publish_report` raises from, so this and `publish_report`
    can never disagree about whether a given draft is publishable. Returns
    `None` when the dashboard does not exist for this workspace.
    """
    async with metadata_session() as session:
        dashboard = await session.scalar(
            sa.select(Dashboard).where(
                dashboards_table.c.workspace_id == workspace_id,
                dashboards_table.c.id == dashboard_id,
                dashboards_table.c.soft_deleted_at.is_(None),
            )
        )
        if dashboard is None:
            return None
        layout = [dict(item) for item in list(dashboard.layout or [])]
        pin_ids = _layout_pin_ids(layout)
        pins_by_id: dict[uuid.UUID, Pin] = {}
        if pin_ids:
            pin_rows = await session.execute(
                sa.select(Pin).where(
                    pins_table.c.workspace_id == workspace_id,
                    pins_table.c.id.in_(pin_ids),
                )
            )
            pins_by_id = {pin.id: pin for pin in pin_rows.scalars().all()}

        (
            blockers,
            gaps,
            outage_tile_ids,
            _tile_results,
        ) = await _evaluate_publish_readiness_core(
            session, dashboard, layout, pins_by_id
        )

        oldest_cached_at: datetime | None = None
        for tile_id in outage_tile_ids:
            try:
                pin = pins_by_id[uuid.UUID(tile_id)]
            except (KeyError, ValueError):
                continue
            if pin.last_refreshed_at is not None and (
                oldest_cached_at is None or pin.last_refreshed_at < oldest_cached_at
            ):
                oldest_cached_at = pin.last_refreshed_at

        dashboard_version = int(dashboard.version)
        published_version_id = dashboard.published_version_id
        readiness_title = dashboard.title.strip()
        title_status: Literal["accepted", "needs_confirmation", "needs_name"]
        if (
            not readiness_title
            or readiness_title.casefold() in _PLACEHOLDER_TITLE_FOLDS
        ):
            title_status = "needs_name"
        elif dashboard.accepted_title != readiness_title:  # type: ignore[attr-defined]
            title_status = "needs_confirmation"
        else:
            title_status = "accepted"
        title_accepted = title_status == "accepted"

    published_version: int | None = None
    if published_version_id is not None:
        published_report = await get_report_version(
            workspace_id, dashboard_id, version_id=published_version_id
        )
        published_version = (
            published_report.version if published_report is not None else None
        )

    changes = await compute_draft_changes(workspace_id, dashboard_id)

    return PublishReadiness(
        dashboard_version=dashboard_version,
        can_publish=not blockers,
        blockers=tuple(blockers),
        gaps=tuple(gaps),
        source_outage=SourceOutageInfo(
            required=bool(outage_tile_ids),
            tile_ids=tuple(outage_tile_ids),
            oldest_cached_at=oldest_cached_at,
            max_age_seconds=get_settings().etchbi_report_max_publish_age_seconds,
        ),
        published_version=published_version,
        has_unpublished_changes=changes.has_unpublished_changes,
        draft_changes=changes.draft_changes,
        recipe_changes=changes.recipe_changes,
        title=readiness_title,
        title_accepted=title_accepted,
        title_status=title_status,
    )


async def compute_draft_changes(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
) -> DraftChanges:
    """Whether the draft differs from the current publication, and how.

    `has_unpublished_changes` is true when: the report was never published;
    the draft's title/layout/controls differ from the frozen
    publication; any tile's *current* Kept Answer version differs from the
    version frozen into the publication; or tiles were added/removed.
    Shared by the readiness endpoint and `HydratedDashboardResponse` (editors
    only) so both describe the draft-vs-publication delta identically.
    """
    async with metadata_session() as session:
        dashboard = await session.scalar(
            sa.select(Dashboard).where(
                dashboards_table.c.workspace_id == workspace_id,
                dashboards_table.c.id == dashboard_id,
            )
        )
        if dashboard is None or dashboard.published_version_id is None:
            return DraftChanges(
                has_unpublished_changes=True, draft_changes=(), recipe_changes=()
            )

        report = await get_report_version(
            workspace_id, dashboard_id, version_id=dashboard.published_version_id
        )
        if report is None:
            return DraftChanges(
                has_unpublished_changes=True, draft_changes=(), recipe_changes=()
            )

        draft_layout = [dict(item) for item in list(dashboard.layout or [])]
        draft_controls = (
            dict(dashboard.controls) if dashboard.controls is not None else None
        )

        draft_changes: list[str] = []
        if dashboard.title != report.title:
            draft_changes.append("title")

        def comparable_layout(
            items: list[dict[str, object]],
        ) -> list[dict[str, object]]:
            normalized: list[dict[str, object]] = []
            for item in items:
                comparable = dict(item)
                # Historical layouts omitted these equivalent defaults. The
                # editor may round-trip them explicitly; that is not a draft
                # change visible to a report reader.
                for key, empty in (
                    ("item_type", "pin"),
                    ("widget_override", None),
                    ("widget_spec", None),
                    ("pin_title_override", None),
                    ("user_placed", False),
                ):
                    if comparable.get(key) == empty:
                        comparable.pop(key, None)
                normalized.append(comparable)
            return normalized

        if comparable_layout(draft_layout) != comparable_layout(report.layout):
            draft_changes.append("layout")
        if draft_controls != report.controls:
            draft_changes.append("controls")

        draft_tile_ids = {
            str(item.get("i"))
            for item in draft_layout
            if item.get("item_type") != "decoration" and item.get("i") is not None
        }
        draft_layout_by_id = {
            str(item.get("i")): item
            for item in draft_layout
            if item.get("item_type") != "decoration" and item.get("i") is not None
        }
        published_tile_ids = set(report.results.keys())

        candidate_ids: set[uuid.UUID] = set()
        for raw in draft_tile_ids:
            try:
                candidate_ids.add(uuid.UUID(raw))
            except ValueError:
                continue
        pins_by_id: dict[uuid.UUID, Pin] = {}
        if candidate_ids:
            pin_rows = await session.execute(
                sa.select(Pin).where(
                    pins_table.c.workspace_id == workspace_id,
                    pins_table.c.id.in_(candidate_ids),
                )
            )
            pins_by_id = {pin.id: pin for pin in pin_rows.scalars().all()}

        recipe_changes: list[RecipeChange] = []
        for tile_id in sorted(draft_tile_ids | published_tile_ids):
            in_draft = tile_id in draft_tile_ids
            in_published = tile_id in published_tile_ids
            pin = None
            try:
                pin = pins_by_id.get(uuid.UUID(tile_id))
            except ValueError:
                pin = None

            if in_draft and not in_published:
                recipe_changes.append(
                    RecipeChange(
                        tile_id=tile_id,
                        tile_title=pin.title if pin is not None else None,
                        reason="added",
                    )
                )
                continue
            if in_published and not in_draft:
                snapshot = report.tile_snapshots.get(tile_id, {})
                snapshot_title = snapshot.get("pin_title")
                recipe_changes.append(
                    RecipeChange(
                        tile_id=tile_id,
                        tile_title=(
                            snapshot_title if isinstance(snapshot_title, str) else None
                        ),
                        reason="removed",
                    )
                )
                continue
            # In both: a recipe change is a different *current* Kept Answer
            # version than the one frozen into the publication — never a
            # bare title rename, which the semantic layer doesn't version.
            result = report.results.get(tile_id)
            if pin is None or result is None:
                continue
            snapshot = report.tile_snapshots.get(tile_id, {})
            snapshot_title = snapshot.get("pin_title")
            if isinstance(snapshot_title, str):
                draft_item = draft_layout_by_id.get(tile_id, {})
                draft_title = title_override(draft_item) or pin.title
                if draft_title != snapshot_title and "layout" not in draft_changes:
                    # The title is frozen with the published view snapshot,
                    # although a bare Pin rename does not change its recipe
                    # version or the layout JSON.
                    draft_changes.append("layout")
            if result.kept_answer_version_id != pin.current_version_id:
                recipe_changes.append(
                    RecipeChange(
                        tile_id=tile_id, tile_title=pin.title, reason="recipe_revised"
                    )
                )

        return DraftChanges(
            has_unpublished_changes=bool(draft_changes) or bool(recipe_changes),
            draft_changes=tuple(draft_changes),
            recipe_changes=tuple(recipe_changes),
        )


async def get_report_version(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    *,
    version: int | None = None,
    version_id: uuid.UUID | None = None,
) -> StoredReportVersion | None:
    async with metadata_session() as session:
        conditions = [
            report_versions_table.c.workspace_id == workspace_id,
            report_versions_table.c.dashboard_id == dashboard_id,
        ]
        if version_id is not None:
            conditions.append(report_versions_table.c.id == version_id)
        elif version is not None:
            conditions.append(report_versions_table.c.version == version)
        else:
            conditions.append(
                report_versions_table.c.id == dashboards_table.c.published_version_id
            )
        stmt = sa.select(ReportVersionRecord).where(*conditions)
        if version is None and version_id is None:
            stmt = stmt.select_from(
                report_versions_table.join(
                    dashboards_table,
                    sa.and_(
                        dashboards_table.c.workspace_id
                        == report_versions_table.c.workspace_id,
                        dashboards_table.c.id == report_versions_table.c.dashboard_id,
                    ),
                )
            )
        row = await session.execute(stmt)
        model = row.scalar_one_or_none()
        if model is None:
            return None
        return await _stored_with_results(session, model)


async def list_report_versions(
    workspace_id: uuid.UUID, dashboard_id: uuid.UUID
) -> tuple[StoredReportVersion, ...]:
    async with metadata_session() as session:
        rows = await session.execute(
            sa.select(ReportVersionRecord)
            .where(
                report_versions_table.c.workspace_id == workspace_id,
                report_versions_table.c.dashboard_id == dashboard_id,
            )
            .order_by(report_versions_table.c.version.desc())
        )
        return tuple(
            [
                await _stored_with_results(session, model)
                for model in rows.scalars().all()
            ]
        )


async def _frozen_pin_for_result(
    workspace_id: uuid.UUID,
    report: StoredReportVersion,
    result: StoredReportVersionResult,
) -> StoredPin:
    if result.kept_answer_version_id is None:
        raise ValueError("The published Kept Answer version was permanently erased.")
    try:
        pin_id = uuid.UUID(result.tile_id)
    except ValueError as exc:
        raise ValueError("The published tile has an invalid identity.") from exc
    pin = await get_pin(workspace_id, pin_id, include_deleted=True)
    version = await get_version(workspace_id, result.kept_answer_version_id)
    if pin is None or version is None or version.pin_id != pin_id:
        raise ValueError("The published Kept Answer version is unavailable.")
    snapshot = report.tile_snapshots.get(result.tile_id, {})
    return replace(
        pin,
        title=(
            str(snapshot["pin_title"])
            if isinstance(snapshot.get("pin_title"), str)
            else pin.title
        ),
        original_question=(
            str(snapshot["pin_original_question"])
            if isinstance(snapshot.get("pin_original_question"), str)
            else pin.original_question
        ),
        sql=version.sql,
        widget_spec=(result.widget_spec or version.widget_spec),
        widget_catalog_version=version.widget_catalog_version,
        skill_version=version.skill_version,
        time_reference_mode=version.time_reference_mode,
        last_refreshed_at=result.refreshed_at,
        last_refresh_started_at=None,
        last_result_rows=result.result_rows,
        last_refresh_error=result.refresh_error,
        consecutive_failures=1 if result.refresh_error else 0,
        refresh_paused=False,
        semantic_layer_version=version.semantic_layer_version,
        statements=version.statements,
        period_default=_snapshot_json(snapshot, "period_default", pin.period_default),
        breakdown=_snapshot_json(snapshot, "breakdown", pin.breakdown),
        reading_label=_snapshot_json(snapshot, "reading_label", pin.reading_label),
        current_version_id=version.id,
        last_result_version_id=version.id,
    )


def _version_sql(version: KeptAnswerVersion) -> list[str]:
    """Every SQL string a Kept Answer version re-runs."""
    statements = [version.sql]
    for statement in version.statements or []:
        sql = statement.get("sql") if isinstance(statement, dict) else None
        if isinstance(sql, str):
            statements.append(sql)
    return statements


def _snapshot_json(
    snapshot: dict[str, object],
    key: str,
    fallback: dict[str, object] | None,
) -> dict[str, object] | None:
    """A frozen JSON object from a tile snapshot; the live value for old snapshots."""
    if key not in snapshot:
        return fallback
    value = snapshot[key]
    return dict(value) if isinstance(value, dict) else None


@dataclass(frozen=True, slots=True)
class DailyRefresh:
    version_id: uuid.UUID
    day: date

    def still_due(self, dashboard: Dashboard, version: ReportVersionRecord) -> bool:
        return (
            dashboard.refresh_schedule == "daily"
            and dashboard.archived_at is None
            and version.id == self.version_id
            and not refresh_in_progress(version.refresh_started_at)
            and (
                version.last_refreshed_at is None
                or version.last_refreshed_at.astimezone(UTC).date() < self.day
            )
        )


async def refresh_published_report(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    *,
    pool: object,
    requested_by: uuid.UUID | None,
    abort_on: tuple[type[Exception], ...] = (),
    scheduled: DailyRefresh | None = None,
) -> ReportRefreshResult:
    """Refresh the current publication and swap every result cache atomically.

    The in-flight marker (``refresh_started_at``) is cleared on every exit
    path — success, a captured per-tile failure, or an
    ``asyncio.CancelledError`` delivered mid-refresh (worker shutdown,
    request timeout, a cooperative cancellation from the caller). The
    cancellation branch shields its own clearing write with
    ``asyncio.shield`` so a *second* cancellation delivered while we are
    already unwinding cannot itself interrupt that write and re-strand the
    marker — the exact failure mode this fixes (previously the marker was
    only ever cleared by the second of two separate transactions, so any
    interruption between them left it set forever).
    """
    refresh_token = datetime.now(UTC)
    async with metadata_session() as session:
        dashboard_row = await session.execute(
            sa.select(Dashboard)
            .where(
                dashboards_table.c.workspace_id == workspace_id,
                dashboards_table.c.id == dashboard_id,
                dashboards_table.c.soft_deleted_at.is_(None),
            )
            .with_for_update()
        )
        dashboard = dashboard_row.scalar_one_or_none()
        if dashboard is None or dashboard.published_version_id is None:
            return ReportRefreshResult("not_found", None, "Published report not found.")
        version_row = await session.execute(
            sa.select(ReportVersionRecord)
            .where(
                report_versions_table.c.workspace_id == workspace_id,
                report_versions_table.c.dashboard_id == dashboard_id,
                report_versions_table.c.id == dashboard.published_version_id,
            )
            .with_for_update()
        )
        model = version_row.scalar_one_or_none()
        if model is None:
            return ReportRefreshResult("not_found", None, "Published report not found.")
        # An editor or a second refresh can invalidate a queued job. Recheck
        # while both rows are locked, before setting the marker or reading data.
        if scheduled is not None and not scheduled.still_due(dashboard, model):
            return ReportRefreshResult("superseded", None, None)
        model.refresh_started_at = refresh_token
        await session.commit()
        await session.refresh(model)
        report = await _stored_with_results(session, model)

    executions: dict[str, RecipeExecutionResult] = {}
    failure: str | None = None
    failed_tile_id: str | None = None
    try:
        for tile_id in sorted(report.results):
            result = report.results[tile_id]
            try:
                pin = await _frozen_pin_for_result(workspace_id, report, result)
                period = (report.controls or {}).get("period")
                if pin.period_default is not None and isinstance(period, dict):
                    # The publication's own Period control decides the window.
                    pin = replace(pin, period_default=dict(period))
                executions[tile_id] = await execute_pin_recipe(
                    workspace_id,
                    pin,
                    pool=pool,
                    purpose=REPORT_REFRESH,
                )
            except abort_on:
                # The caller's own stop (a revoked credential): not a fault of
                # this publication, so leave no failure behind, only free it.
                await asyncio.shield(
                    _release_marker(workspace_id, report.id, refresh_token)
                )
                raise
            except Exception as exc:  # noqa: BLE001 - persisted as refresh state
                failure = f"Tile {tile_id}: {exc}"
                failed_tile_id = tile_id
                break
    except asyncio.CancelledError:
        await asyncio.shield(
            _finalize_refresh(
                workspace_id=workspace_id,
                dashboard_id=dashboard_id,
                report=report,
                refresh_token=refresh_token,
                executions=executions,
                failure=INTERRUPTED_REFRESH_ERROR,
                requested_by=requested_by,
            )
        )
        raise

    return await _finalize_refresh(
        workspace_id=workspace_id,
        dashboard_id=dashboard_id,
        report=report,
        refresh_token=refresh_token,
        executions=executions,
        failure=failure,
        requested_by=requested_by,
        failed_tile_id=failed_tile_id,
    )


async def _release_marker(
    workspace_id: uuid.UUID, report_version_id: uuid.UUID, refresh_token: datetime
) -> None:
    """Clear this refresh's in-flight marker without recording an outcome."""
    async with metadata_session() as session:
        await session.execute(
            sa.update(report_versions_table)
            .where(
                report_versions_table.c.workspace_id == workspace_id,
                report_versions_table.c.id == report_version_id,
                report_versions_table.c.refresh_started_at == refresh_token,
            )
            .values(refresh_started_at=None)
        )
        await session.commit()


async def _finalize_refresh(
    *,
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    report: StoredReportVersion,
    refresh_token: datetime,
    executions: dict[str, RecipeExecutionResult],
    failure: str | None,
    requested_by: uuid.UUID | None,
    failed_tile_id: str | None = None,
) -> ReportRefreshResult:
    """Clear the in-flight marker and persist the outcome — always runs.

    ``failure`` is the caller's verdict: a captured per-tile exception
    message, ``INTERRUPTED_REFRESH_ERROR`` on cancellation, or ``None`` when
    every tile in ``report.results`` executed. A ``None`` that did not in
    fact cover every tile (a defensive backstop; the two call sites above
    already pass an explicit failure whenever the loop didn't finish) is
    still treated as interrupted rather than silently persisted as success.
    """
    effective_failure = failure
    if effective_failure is None and len(executions) < len(report.results):
        effective_failure = INTERRUPTED_REFRESH_ERROR

    async with metadata_session() as session:
        dashboard_row = await session.execute(
            sa.select(Dashboard)
            .where(
                dashboards_table.c.workspace_id == workspace_id,
                dashboards_table.c.id == dashboard_id,
            )
            .with_for_update()
        )
        dashboard = dashboard_row.scalar_one_or_none()
        version_row = await session.execute(
            sa.select(ReportVersionRecord)
            .where(
                report_versions_table.c.workspace_id == workspace_id,
                report_versions_table.c.id == report.id,
            )
            .with_for_update()
        )
        model = version_row.scalar_one_or_none()
        if (
            dashboard is None
            or model is None
            or dashboard.published_version_id != report.id
            or model.refresh_started_at != refresh_token
        ):
            return ReportRefreshResult(
                "superseded",
                report,
                "Refresh was superseded by a newer publish or refresh.",
                executions,
            )

        model.refresh_started_at = None
        if effective_failure is not None:
            model.last_refresh_error = effective_failure
            await session.execute(
                sa.insert(dashboard_audit_table).values(
                    workspace_id=workspace_id,
                    dashboard_id=dashboard_id,
                    event="dashboard.published_refreshed",
                    payload={
                        "report_version_id": str(report.id),
                        "report_version": report.version,
                        "status": "failed",
                        "error": effective_failure,
                    },
                    created_by=requested_by,
                )
            )
            await session.commit()
            await session.refresh(model)
            return ReportRefreshResult(
                "failed",
                await _stored_with_results(session, model),
                effective_failure,
                executions,
                failed_tile_id,
            )

        for tile_id, execution in executions.items():
            await session.execute(
                sa.update(report_version_results_table)
                .where(
                    report_version_results_table.c.report_version_id == report.id,
                    report_version_results_table.c.tile_id == tile_id,
                )
                .values(
                    result_rows=json_safe(execution.rows),
                    widget_spec=json_safe(execution.widget_spec),
                    refreshed_at=execution.refreshed_at,
                    refresh_error=None,
                )
            )
        model.last_refreshed_at = min(
            (execution.refreshed_at for execution in executions.values()),
            default=refresh_token,
        )
        model.last_refresh_error = None
        await session.execute(
            sa.insert(dashboard_audit_table).values(
                workspace_id=workspace_id,
                dashboard_id=dashboard_id,
                event="dashboard.published_refreshed",
                payload={
                    "report_version_id": str(report.id),
                    "report_version": report.version,
                    "status": "refreshed",
                    "tile_count": len(executions),
                },
                created_by=requested_by,
            )
        )
        await session.commit()
        await session.refresh(model)
        return ReportRefreshResult(
            "refreshed",
            await _stored_with_results(session, model),
            None,
            executions,
        )


@dataclass(frozen=True, slots=True)
class RestoreOutcome:
    dashboard_version: int
    # None only if best-effort operation recording somehow raced past the
    # transaction boundary; in practice this is always set, since the insert
    # is part of the same transaction as the restore itself (see below) and
    # a failure there rolls back the restore too.
    operation_id: uuid.UUID | None


async def restore_report_version(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    report_version: int,
    *,
    expected_dashboard_version: int,
    restored_by: uuid.UUID,
) -> RestoreResult | RestoreOutcome:
    """Copy a publication into the mutable draft; never move publication history.

    Recorded as a typed, undoable ``RestoreVersionOp`` in the SAME
    transaction as the draft mutation (REP-016) — Undo must reproduce the
    exact prior draft, so the operation row cannot be a separate
    best-effort write bolted on after commit; either both land or neither
    does. ``pending_sections`` is set from the publication's
    ``acknowledged_gaps`` (the gaps that were true when it was published),
    not left as whatever the pre-restore draft happened to have pending.
    """
    async with metadata_session() as session:
        dashboard_row = await session.execute(
            sa.select(Dashboard)
            .where(
                dashboards_table.c.workspace_id == workspace_id,
                dashboards_table.c.id == dashboard_id,
                dashboards_table.c.soft_deleted_at.is_(None),
            )
            .with_for_update()
        )
        dashboard = dashboard_row.scalar_one_or_none()
        if dashboard is None:
            return "not_found"
        if int(dashboard.version) != expected_dashboard_version:
            return "version_conflict"
        version_row = await session.execute(
            sa.select(ReportVersionRecord).where(
                report_versions_table.c.workspace_id == workspace_id,
                report_versions_table.c.dashboard_id == dashboard_id,
                report_versions_table.c.version == report_version,
            )
        )
        published = version_row.scalar_one_or_none()
        if published is None:
            return "not_found"

        previous_draft = draft_snapshot(dashboard)

        # A tile permanently erased since this version was published lost its
        # `report_version_results` row and had its snapshot replaced with a
        # bare tombstone (`storage.pins.ERASED_TILE_SNAPSHOT`) — the
        # version's own layout was deliberately left untouched so history
        # stays truthful about what it once contained. Restoring that layout
        # VERBATIM would put a dangling tile id back into the mutable draft,
        # so a tombstoned tile is dropped here instead, at the one place a
        # publication's layout ever becomes a draft's again.
        def _is_erased_tombstone(tile_id: str) -> bool:
            snapshot = published.tile_snapshots.get(tile_id)
            return isinstance(snapshot, dict) and snapshot.get("item_type") == "erased"

        dropped_tile_ids = sorted(
            {
                str(item.get("i"))
                for item in published.layout
                if _is_erased_tombstone(str(item.get("i")))
            }
        )
        dropped_tile_id_set = frozenset(dropped_tile_ids)
        restored_layout = []
        for item in published.layout:
            tile_id = str(item.get("i"))
            if tile_id in dropped_tile_id_set:
                continue
            restored_item = dict(item)
            snapshot_value = published.tile_snapshots.get(tile_id)
            snapshot = snapshot_value if isinstance(snapshot_value, dict) else {}
            historical_title = snapshot.get("pin_title")
            if isinstance(historical_title, str) and historical_title.strip():
                restored_item["pin_title_override"] = historical_title
            restored_layout.append(restored_item)

        dashboard.title = published.title
        # The published title was accepted at publish time — restoring it is
        # itself an explicit editor action re-adopting an already-approved
        # title, so acceptance carries over rather than requiring the editor
        # to re-confirm a title they just chose to restore.
        dashboard.accepted_title = published.title
        dashboard.layout = restored_layout
        dashboard.controls = (
            dict(published.controls) if published.controls is not None else None
        )
        dashboard.pending_sections = list(published.acknowledged_gaps)  # type: ignore[attr-defined]
        dashboard.version = int(dashboard.version) + 1

        new_draft = draft_snapshot(dashboard)
        operation = await record_operation_in_session(
            session,
            workspace_id,
            dashboard_id,
            RestoreVersionOp(
                report_version=report_version,
                previous_draft=previous_draft,
                new_draft=new_draft,
            ),
            summary=f"Restored the report to published version {report_version}.",
            source="manual",
            conversation_id=None,
            turn_id=None,
        )

        await session.execute(
            sa.insert(dashboard_audit_table).values(
                workspace_id=workspace_id,
                dashboard_id=dashboard_id,
                event="dashboard.version_restored",
                payload={
                    "report_version_id": str(published.id),
                    "report_version": int(published.version),
                    "new_draft_version": int(dashboard.version),
                    "operation_id": str(operation.id),
                    "dropped_erased_tile_ids": dropped_tile_ids,
                },
                created_by=restored_by,
            )
        )
        await session.commit()
        return RestoreOutcome(
            dashboard_version=int(dashboard.version), operation_id=operation.id
        )


async def _stored_with_results(
    session: AsyncSession, model: ReportVersionRecord
) -> StoredReportVersion:
    rows = await session.execute(
        sa.select(report_version_results_table).where(
            report_version_results_table.c.report_version_id == model.id
        )
    )
    results = {
        str(row["tile_id"]): StoredReportVersionResult(
            tile_id=str(row["tile_id"]),
            kept_answer_version_id=row["kept_answer_version_id"],
            result_rows=(
                [dict(item) for item in row["result_rows"]]
                if row["result_rows"] is not None
                else None
            ),
            widget_spec=(
                dict(row["widget_spec"]) if row["widget_spec"] is not None else None
            ),
            refreshed_at=row["refreshed_at"],
            refresh_error=row["refresh_error"],
        )
        for row in rows.mappings().all()
    }
    return StoredReportVersion(
        id=model.id,
        workspace_id=model.workspace_id,
        dashboard_id=model.dashboard_id,
        version=int(model.version),
        source_dashboard_version=int(model.source_dashboard_version),
        title=model.title,
        layout=[dict(item) for item in model.layout],
        controls=dict(model.controls) if model.controls is not None else None,
        tile_snapshots={
            str(key): dict(value)
            for key, value in dict(model.tile_snapshots).items()
            if isinstance(value, dict)
        },
        acknowledged_gaps=[dict(item) for item in model.acknowledged_gaps],
        last_refreshed_at=model.last_refreshed_at,
        last_refresh_error=model.last_refresh_error,
        refresh_started_at=model.refresh_started_at,
        published_at=model.published_at,
        published_by=model.published_by,
        results=results,
    )
