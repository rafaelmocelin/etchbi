from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Literal

import sqlalchemy as sa

from backend.models.schema import (
    ConversationRecord,
    Dashboard,
    DashboardVisibility,
    conversations_table,
    dashboards_table,
    datasets_table,
    pins_table,
)
from backend.shared.db import metadata_session
from backend.shared.errors import SampleDatasetRestriction
from backend.shared.retention import RESTORE_WINDOW
from backend.storage.pins import standalone_pin_filter

RestoreResult = Literal["restored", "not_found", "expired"]
UpdateResult = Literal["version_conflict"]
ReportRefreshSchedule = Literal["off", "daily"]


class _UnsetType:
    pass


_UNSET = _UnsetType()


@dataclass(frozen=True, slots=True)
class StoredDashboard:
    id: uuid.UUID
    workspace_id: uuid.UUID
    dataset_id: uuid.UUID
    title: str
    visibility: DashboardVisibility
    layout: list[dict[str, object]]
    version: int
    soft_deleted_at: datetime | None
    created_at: datetime
    created_by: uuid.UUID | None
    archived_at: datetime | None = None
    # Declared control bar (version-stamped blob, see
    # backend/storage/dashboard_controls.py). None = never declared.
    controls: dict[str, object] | None = None
    # Persisted conversational-authoring thread (ADR 0006). None = never
    # authored by the builder agent.
    authoring_conversation_id: uuid.UUID | None = None
    published_version_id: uuid.UUID | None = None
    freshness_policy_seconds: int = 86_400
    refresh_schedule: ReportRefreshSchedule = "off"
    # Failed tile specs (ProposedTile dicts) covering a requested_section.
    # Empty list = no pending work; populated after a partial build; cleared
    # when a retry for that section succeeds. See slice 20.
    pending_sections: list[dict[str, object]] = field(default_factory=list)
    # The title an editor last explicitly accepted (REP-012 / UX 8.1). None =
    # never accepted. See `update_dashboard`'s `accept_title` parameter.
    accepted_title: str | None = None


@dataclass(frozen=True, slots=True)
class DashboardDraft:
    dataset_id: uuid.UUID
    title: str
    created_by: uuid.UUID | None


async def create_dashboard(
    workspace_id: uuid.UUID, draft: DashboardDraft
) -> StoredDashboard:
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
            raise SampleDatasetRestriction(
                "The sample dataset does not support dashboards."
            )

        model = Dashboard(
            workspace_id=workspace_id,
            dataset_id=draft.dataset_id,
            title=draft.title,
            created_by=draft.created_by,
        )
        session.add(model)
        await session.commit()
        await session.refresh(model)

    return _to_stored(model)


async def get_dashboard(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    *,
    include_deleted: bool = False,
) -> StoredDashboard | None:
    async with metadata_session() as session:
        stmt = sa.select(Dashboard).where(
            dashboards_table.c.workspace_id == workspace_id,
            dashboards_table.c.id == dashboard_id,
        )
        if not include_deleted:
            stmt = stmt.where(dashboards_table.c.soft_deleted_at.is_(None))

        row = await session.execute(stmt)
        model = row.scalar_one_or_none()

    if model is None:
        return None
    return _to_stored(model)


async def list_dashboards_for_dataset(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    *,
    include_deleted: bool = False,
    include_archived: bool = False,
) -> list[StoredDashboard]:
    async with metadata_session() as session:
        stmt = sa.select(Dashboard).where(
            dashboards_table.c.workspace_id == workspace_id,
            dashboards_table.c.dataset_id == dataset_id,
        )
        if not include_deleted:
            stmt = stmt.where(dashboards_table.c.soft_deleted_at.is_(None))
        if not include_archived:
            stmt = stmt.where(dashboards_table.c.archived_at.is_(None))

        rows = await session.execute(
            stmt.order_by(
                dashboards_table.c.created_at.desc(),
                dashboards_table.c.id.desc(),
            )
        )
        models = rows.scalars().all()

    return [_to_stored(m) for m in models]


async def list_dashboards_for_workspace(
    workspace_id: uuid.UUID,
    *,
    pin_id: uuid.UUID | None = None,
    include_deleted: bool = False,
    include_archived: bool = False,
) -> list[StoredDashboard]:
    async with metadata_session() as session:
        stmt = sa.select(Dashboard).where(
            dashboards_table.c.workspace_id == workspace_id,
        )
        if pin_id is not None:
            stmt = stmt.where(dashboards_table.c.layout.contains([{"i": str(pin_id)}]))
        if not include_deleted:
            stmt = stmt.where(dashboards_table.c.soft_deleted_at.is_(None))
        if not include_archived:
            stmt = stmt.where(dashboards_table.c.archived_at.is_(None))

        rows = await session.execute(
            stmt.order_by(
                dashboards_table.c.created_at.desc(),
                dashboards_table.c.id.desc(),
            )
        )
        models = rows.scalars().all()

    return [_to_stored(m) for m in models]


async def update_dashboard(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    *,
    title: str | None = None,
    layout: list[dict[str, object]] | None = None,
    expected_version: int | None = None,
    accept_title: bool = False,
    new_pin_ids: set[uuid.UUID] | None = None,
) -> StoredDashboard | UpdateResult | None:
    """Update the mutable draft. `accept_title` records editor title
    acceptance (REP-012 / UX 8.1) in the SAME update as the title write.

    Only `PUT /dashboards/{id}` (the direct editor endpoint) may pass
    `accept_title=True` — every other caller (Keep, apply/reuse, the
    authoring agent's `retitle` tool, `canvas_edit`'s conversational
    retitle, planner layout persistence) updates `title` without it, so a
    later non-editor title change silently drops acceptance the next time
    `accepted_title` is compared against `title`.
    """
    values: dict[str, object] = {}
    if title is not None:
        values["title"] = title
        if accept_title:
            values["accepted_title"] = title
    if layout is not None:
        values["layout"] = layout

    if not values:
        return await get_dashboard(workspace_id, dashboard_id)

    values["version"] = dashboards_table.c.version + 1

    async with metadata_session() as session:
        d = dashboards_table.c
        target = sa.and_(
            d.workspace_id == workspace_id,
            d.id == dashboard_id,
            d.soft_deleted_at.is_(None),
        )
        if new_pin_ids:
            # Archive and publish acquire these locks before touching the Report.
            # A concurrent archive cannot slip between this read and the write.
            p = pins_table.c
            locked = await session.scalars(
                sa.select(p.id)
                .where(
                    p.workspace_id == workspace_id,
                    p.dataset_id
                    == sa.select(d.dataset_id).where(target).scalar_subquery(),
                    p.id.in_(new_pin_ids),
                    p.soft_deleted_at.is_(None),
                    p.archived_at.is_(None),
                    standalone_pin_filter(),
                )
                .order_by(p.id)
                .with_for_update()
            )
            if set(locked) != new_pin_ids:
                return None

        stmt = sa.update(dashboards_table).where(target)
        if expected_version is not None:
            stmt = stmt.where(dashboards_table.c.version == expected_version)

        result = await session.execute(
            stmt.values(**values).returning(dashboards_table.c.id)
        )
        updated_id = result.scalar_one_or_none()
        await session.commit()

    if updated_id is None:
        # Determine if it's a conflict or not found
        existing = await get_dashboard(workspace_id, dashboard_id)
        if existing is not None and expected_version is not None:
            return "version_conflict"
        return None

    return await get_dashboard(workspace_id, dashboard_id)


async def set_controls(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    controls: dict[str, object],
    *,
    expected_version: int | None = None,
) -> StoredDashboard | UpdateResult | None:
    """Persist the declared control bar (validated blob), bumping version.

    Mirrors ``set_visibility``: callers validate the blob via
    ``backend.storage.dashboard_controls.DashboardControls`` before calling.
    """
    async with metadata_session() as session:
        stmt = sa.update(dashboards_table).where(
            dashboards_table.c.workspace_id == workspace_id,
            dashboards_table.c.id == dashboard_id,
            dashboards_table.c.soft_deleted_at.is_(None),
        )
        if expected_version is not None:
            stmt = stmt.where(dashboards_table.c.version == expected_version)
        result = await session.execute(
            stmt.values(
                controls=controls,
                version=dashboards_table.c.version + 1,
            ).returning(dashboards_table.c.id)
        )
        updated_id = result.scalar_one_or_none()
        await session.commit()

    if updated_id is None:
        if expected_version is not None:
            existing = await get_dashboard(workspace_id, dashboard_id)
            if existing is not None:
                return "version_conflict"
        return None

    return await get_dashboard(workspace_id, dashboard_id)


async def set_authoring_conversation(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    conversation_id: uuid.UUID,
) -> StoredDashboard | None:
    """Link the persisted conversational-authoring thread (ADR 0006).

    Internal metadata, not a user-facing edit, so this does not bump the
    optimistic-concurrency version.
    """
    async with metadata_session() as session:
        result = await session.execute(
            sa.update(dashboards_table)
            .where(
                dashboards_table.c.workspace_id == workspace_id,
                dashboards_table.c.id == dashboard_id,
                dashboards_table.c.soft_deleted_at.is_(None),
            )
            .values(authoring_conversation_id=conversation_id)
            .returning(dashboards_table.c.id)
        )
        updated_id = result.scalar_one_or_none()
        await session.commit()

    if updated_id is None:
        return None

    return await get_dashboard(workspace_id, dashboard_id)


async def ensure_authoring_conversation(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
) -> uuid.UUID | None:
    """Attach one conversation to a legacy report without changing its version."""
    async with metadata_session() as session:
        row = await session.execute(
            sa.select(Dashboard)
            .where(
                dashboards_table.c.workspace_id == workspace_id,
                dashboards_table.c.id == dashboard_id,
                dashboards_table.c.soft_deleted_at.is_(None),
                dashboards_table.c.archived_at.is_(None),
            )
            .with_for_update()
        )
        dashboard = row.scalar_one_or_none()
        if dashboard is None:
            return None
        if dashboard.authoring_conversation_id is not None:
            linked = await session.scalar(
                sa.select(ConversationRecord)
                .where(
                    conversations_table.c.workspace_id == workspace_id,
                    conversations_table.c.id == dashboard.authoring_conversation_id,
                    conversations_table.c.dataset_id == dashboard.dataset_id,
                )
                .with_for_update()
            )
            if linked is not None and linked.soft_deleted_at is None:
                if linked.archived_at is not None:
                    linked.archived_at = None
                    await session.commit()
                return linked.id
        conversation = ConversationRecord(
            workspace_id=workspace_id,
            dataset_id=dashboard.dataset_id,
        )
        session.add(conversation)
        await session.flush()
        dashboard.authoring_conversation_id = conversation.id
        await session.commit()
        return conversation.id


async def set_visibility(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    visibility: DashboardVisibility,
) -> StoredDashboard | None:
    async with metadata_session() as session:
        result = await session.execute(
            sa.update(dashboards_table)
            .where(
                dashboards_table.c.workspace_id == workspace_id,
                dashboards_table.c.id == dashboard_id,
                dashboards_table.c.soft_deleted_at.is_(None),
            )
            .values(
                visibility=visibility.value,
                version=dashboards_table.c.version + 1,
            )
            .returning(dashboards_table.c.id)
        )
        updated_id = result.scalar_one_or_none()
        await session.commit()

    if updated_id is None:
        return None

    return await get_dashboard(workspace_id, dashboard_id)


async def append_pin_to_layout(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    *,
    pin_id: uuid.UUID,
    x: int | None = None,
    y: int | None = None,
    w: int,
    h: int,
    expected_version: int | None = None,
) -> StoredDashboard | UpdateResult | None:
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
        model = row.scalar_one_or_none()
        if model is None:
            return None

        if expected_version is not None and int(model.version) != expected_version:
            return "version_conflict"

        current_layout = list(model.layout) if model.layout is not None else []
        pin_id_str = str(pin_id)
        if any(str(item.get("i")) == pin_id_str for item in current_layout):
            await session.commit()
            return _to_stored(model)

        if x is None or y is None:
            x, y = next_open_layout_slot(current_layout, w=w, h=h)
        else:
            x, y = next_open_layout_slot_from_hint(
                current_layout,
                x=x,
                y=y,
                w=w,
                h=h,
            )
        model.layout = [
            *current_layout,
            {"i": pin_id_str, "x": x, "y": y, "w": w, "h": h},
        ]
        model.version = int(model.version) + 1
        await session.commit()
        await session.refresh(model)

    return _to_stored(model)


async def append_decoration_to_layout(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    *,
    item_id: str,
    widget_spec: dict[str, object],
    x: int | None = None,
    y: int | None = None,
    w: int,
    h: int,
) -> StoredDashboard | None:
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
        model = row.scalar_one_or_none()
        if model is None:
            return None

        current_layout = list(model.layout) if model.layout is not None else []
        if any(str(item.get("i")) == item_id for item in current_layout):
            await session.commit()
            return _to_stored(model)

        if x is None or y is None:
            x, y = next_open_layout_slot(current_layout, w=w, h=h)
        else:
            x, y = next_open_layout_slot_from_hint(
                current_layout,
                x=x,
                y=y,
                w=w,
                h=h,
            )

        model.layout = [
            *current_layout,
            {
                "i": item_id,
                "item_type": "decoration",
                "x": x,
                "y": y,
                "w": w,
                "h": h,
                "widget_spec": widget_spec,
            },
        ]
        model.version = int(model.version) + 1
        await session.commit()
        await session.refresh(model)

    return _to_stored(model)


async def patch_tile_layout_size(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    *,
    pin_id: uuid.UUID,
    w: int,
    h: int,
) -> bool:
    """Update w, h of an existing layout item.

    Returns True if item found and patched.
    """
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
        model = row.scalar_one_or_none()
        if model is None:
            await session.commit()
            return False

        current_layout = list(model.layout) if model.layout is not None else []
        pin_id_str = str(pin_id)
        patched = False
        new_layout: list[dict[str, object]] = []
        for item in current_layout:
            if str(item.get("i")) == pin_id_str:
                new_layout.append({**item, "w": w, "h": h})
                patched = True
            else:
                new_layout.append(item)

        if patched:
            model.layout = new_layout
            model.version = int(model.version) + 1

        await session.commit()
        if patched:
            await session.refresh(model)

    return patched


def next_open_layout_slot(
    layout: list[dict[str, object]],
    *,
    w: int,
    h: int,
) -> tuple[int, int]:
    y = 0
    while True:
        for x in range(0, 12 - w + 1):
            overlaps = any(_overlaps(x, y, w, h, item) for item in layout)
            if not overlaps:
                return (x, y)
        y += 1


def next_open_layout_slot_from_hint(
    layout: list[dict[str, object]],
    *,
    x: int,
    y: int,
    w: int,
    h: int,
) -> tuple[int, int]:
    """Persist the designed slot. Overlap is allowed (free placement).

    Walking ``y`` on collision used to stagger a scorecard when a neighbor
    grew. Out-of-bounds hints still fall back to a scan.
    """
    if x < 0 or y < 0 or x + w > 12:
        return next_open_layout_slot(layout, w=w, h=h)
    return (x, y)


def _coerce_int(value: object, default: int) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    return default


def _overlaps(
    x: int,
    y: int,
    w: int,
    h: int,
    item: dict[str, object],
) -> bool:
    item_x = _coerce_int(item.get("x"), 0)
    item_y = _coerce_int(item.get("y"), 0)
    item_w = _coerce_int(item.get("w"), 6)
    item_h = _coerce_int(item.get("h"), 4)
    return (
        x < item_x + item_w
        and x + w > item_x
        and y < item_y + item_h
        and y + h > item_y
    )


async def soft_delete_dashboard(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    *,
    deleted_at: datetime | None = None,
) -> bool:
    async with metadata_session() as session:
        result = await session.execute(
            sa.update(dashboards_table)
            .where(
                dashboards_table.c.workspace_id == workspace_id,
                dashboards_table.c.id == dashboard_id,
                dashboards_table.c.soft_deleted_at.is_(None),
            )
            .values(soft_deleted_at=deleted_at or datetime.now(UTC), archived_at=None)
            .returning(dashboards_table.c.id)
        )
        deleted_id = result.scalar_one_or_none()
        await session.commit()

    return deleted_id is not None


async def set_dashboard_archived(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    *,
    archived: bool,
) -> StoredDashboard | None:
    async with metadata_session() as session:
        result = await session.execute(
            sa.update(dashboards_table)
            .where(
                dashboards_table.c.workspace_id == workspace_id,
                dashboards_table.c.id == dashboard_id,
                dashboards_table.c.soft_deleted_at.is_(None),
            )
            .values(archived_at=datetime.now(UTC) if archived else None)
            .returning(dashboards_table.c.id)
        )
        updated_id = result.scalar_one_or_none()
        await session.commit()
    if updated_id is None:
        return None
    return await get_dashboard(workspace_id, updated_id)


async def restore_dashboard(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    *,
    now: datetime | None = None,
    restore_window: timedelta = RESTORE_WINDOW,
) -> RestoreResult:
    resolved_now = now or datetime.now(UTC)

    async with metadata_session() as session:
        row = await session.execute(
            sa.select(dashboards_table.c.soft_deleted_at).where(
                dashboards_table.c.workspace_id == workspace_id,
                dashboards_table.c.id == dashboard_id,
            )
        )
        soft_deleted_at = row.scalar_one_or_none()

        if soft_deleted_at is None:
            active_exists = await session.scalar(
                sa.select(sa.literal(True)).where(
                    dashboards_table.c.workspace_id == workspace_id,
                    dashboards_table.c.id == dashboard_id,
                    dashboards_table.c.soft_deleted_at.is_(None),
                )
            )
            return "not_found" if active_exists is None else "restored"

        if soft_deleted_at < resolved_now - restore_window:
            return "expired"

        await session.execute(
            sa.update(dashboards_table)
            .where(
                dashboards_table.c.workspace_id == workspace_id,
                dashboards_table.c.id == dashboard_id,
            )
            .values(soft_deleted_at=None)
        )
        await session.commit()

    return "restored"


def _to_stored(model: Dashboard) -> StoredDashboard:
    # pending_sections is declared on the ORM model but __allow_unmapped__
    # confuses mypy into thinking the attr is undefined.
    raw_pending = model.pending_sections  # type: ignore[attr-defined]
    if model.refresh_schedule not in ("off", "daily"):
        raise ValueError(f"Invalid report refresh schedule: {model.refresh_schedule}")
    refresh_schedule: ReportRefreshSchedule = (
        "daily" if model.refresh_schedule == "daily" else "off"
    )
    return StoredDashboard(
        id=model.id,
        workspace_id=model.workspace_id,
        dataset_id=model.dataset_id,
        title=model.title,
        visibility=DashboardVisibility(model.visibility),
        layout=list(model.layout) if model.layout is not None else [],
        version=int(model.version),
        soft_deleted_at=model.soft_deleted_at,
        archived_at=model.archived_at,
        created_at=model.created_at,
        created_by=model.created_by,
        controls=dict(model.controls) if model.controls is not None else None,
        authoring_conversation_id=model.authoring_conversation_id,
        published_version_id=model.published_version_id,
        freshness_policy_seconds=int(model.freshness_policy_seconds),
        refresh_schedule=refresh_schedule,
        pending_sections=list(raw_pending) if raw_pending is not None else [],
        accepted_title=model.accepted_title,
    )


async def set_report_refresh_policy(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    *,
    freshness_policy_seconds: int,
    refresh_schedule: ReportRefreshSchedule,
) -> StoredDashboard | None:
    async with metadata_session() as session:
        await session.execute(
            sa.update(dashboards_table)
            .where(
                dashboards_table.c.workspace_id == workspace_id,
                dashboards_table.c.id == dashboard_id,
                dashboards_table.c.soft_deleted_at.is_(None),
            )
            .values(
                freshness_policy_seconds=freshness_policy_seconds,
                refresh_schedule=refresh_schedule,
            )
        )
        await session.commit()
    return await get_dashboard(workspace_id, dashboard_id)


def to_stored_dashboard(model: Dashboard) -> StoredDashboard:
    """Public conversion for services that own a larger transaction."""
    return _to_stored(model)


async def set_pending_sections(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    pending_tiles: list[dict[str, object]],
) -> None:
    """Persist the list of failed tile specs that covered a requested_section.

    Replaces the existing pending_sections in full.  Callers compute the
    merged list (remove cleared sections, add new failures) before calling.
    Does not bump the optimistic-concurrency version — this is internal
    authoring metadata, not a user-facing edit.
    """
    async with metadata_session() as session:
        await session.execute(
            sa.update(dashboards_table)
            .where(
                dashboards_table.c.workspace_id == workspace_id,
                dashboards_table.c.id == dashboard_id,
                dashboards_table.c.soft_deleted_at.is_(None),
            )
            .values(pending_sections=pending_tiles)
        )
        await session.commit()


async def remove_pending_section(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    section_placement: str,
) -> list[dict[str, object]]:
    """Atomically remove one completed section from authoring pending work.

    Concurrent tile retries must not replace one another's results from stale
    dashboard snapshots. A row lock serializes read/filter/write against the
    latest committed pending list and returns the canonical remainder.
    """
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
        model = row.scalar_one_or_none()
        if model is None:
            return []

        raw_pending = model.pending_sections  # type: ignore[attr-defined]
        remaining = [
            dict(item)
            for item in (raw_pending or [])
            if item.get("section_placement") != section_placement
        ]
        model.pending_sections = remaining  # type: ignore[attr-defined]
        await session.commit()
        return remaining
