"""One atomic lifecycle for workspace-owned, typed file Datasets."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from backend.imports.files import FileProblem, _column_names
from backend.imports.loader import PARSER_VERSION, Snapshot
from backend.imports.metadata import (
    ImportMode,
    align_replacement_types,
    compatible_replacement,
    latest_date,
    profile,
    provenance,
    semantic_layer,
)
from backend.imports.portable import View
from backend.imports.reports import (
    advance_report_period,
    check_replacement_views,
    create_report,
)
from backend.imports.tables import Table, driver
from backend.jobs.queue import build_job
from backend.models.schema import (
    AuditLogEntry,
    Connection,
    Dataset,
    connections_table,
    conversations_table,
    dashboards_table,
    datasets_table,
    file_sources_table,
    kept_answer_groups_table,
    pins_table,
    report_versions_table,
)
from backend.permissions.resolver import Capability, resolve
from backend.shared.db import metadata_session
from backend.shared.errors import (
    FileDatasetNotFound,
    PermissionDenied,
    SnapshotConflict,
)
from backend.shared.retention import RESTORE_WINDOW
from backend.storage.pins import refreshable_pin_filter, standalone_pin_filter


@dataclass(frozen=True, slots=True)
class SavedImport:
    dataset_id: uuid.UUID
    configurator_state: str
    report_id: uuid.UUID | None = None
    refresh_queued: int = 0


async def _authorize(workspace_id: uuid.UUID, actor: uuid.UUID) -> None:
    if not await resolve(workspace_id, actor, Capability.MANAGE_DATASETS):
        raise PermissionDenied("Only a workspace admin can manage file Datasets.")


def _audit(
    session: AsyncSession,
    dataset: Dataset,
    actor: uuid.UUID,
    action: str,
    source: dict[str, object],
) -> None:
    session.add(
        AuditLogEntry(
            workspace_id=dataset.workspace_id,
            actor_user_id=actor,
            event_type=f"dataset.file_{action}",
            target_type="dataset",
            target_id=str(dataset.id),
            payload={
                key: source[key]
                for key in ("format", "row_count", "digest", "parser_version")
            },
        )
    )


async def create(
    workspace_id: uuid.UUID,
    actor: uuid.UUID,
    name: str,
    snapshot: Snapshot,
    mode: ImportMode = "ready",
    *,
    quick_report: list[View] | None = None,
) -> SavedImport:
    await _authorize(workspace_id, actor)
    name = name.strip()
    if not name or len(name) > 240 or any(ord(char) < 32 for char in name):
        raise FileProblem("Enter a Dataset name of 1 to 240 characters.")
    if mode not in {"ready", "configure"} or (snapshot.report and mode != "ready"):
        raise FileProblem("Choose a valid setup method for this file.")
    if quick_report and (snapshot.report or mode != "ready"):
        raise FileProblem("Choose either file views, a quick Report or configuration.")
    views = snapshot.report.views if snapshot.report else quick_report
    target = Table(uuid.uuid4(), _column_names([name])[0])
    now = datetime.now(UTC)
    source = provenance(name, snapshot, now)
    layer = semantic_layer(name, snapshot) if mode == "ready" else {}
    profiling = await asyncio.to_thread(profile, snapshot.table, now)
    async with metadata_session() as session, session.begin():
        db = await driver(session)
        connection = await target.create(db, workspace_id, name, snapshot.table)
        session.add(connection)
        await session.flush()
        dataset = Dataset(
            id=target.dataset_id,
            workspace_id=workspace_id,
            connection_id=connection.id,
            schema_name=target.schema,
            table_name=target.name,
            kind="table",
            configurator_state="ready" if mode == "ready" else "pending",
            semantic_layer=layer,
            profiling=profiling,
            schema_version="v1",
            latest_data_date=latest_date(snapshot.table, layer),
            latest_data_date_computed_at=now if layer else None,
        )
        session.add(dataset)
        await session.flush()
        report_id = None
        if views:
            report = await create_report(
                session, dataset, actor, snapshot, views, name, now
            )
            report_id = report.id
            # Only the data bindings are needed for replacement checks.
            source["charts"] = [
                view.model_dump(
                    include={"type", "aggregate", "x", "y", "denominator"},
                    exclude_none=True,
                )
                for view in views
                if view.type in {"line", "bar"}
            ]
            if report.controls and "period" in report.controls:
                source["whole_file_report"] = {
                    "id": str(report.id),
                    "period": report.controls["period"],
                }
        await session.execute(
            sa.insert(file_sources_table).values(
                dataset_id=dataset.id,
                workspace_id=workspace_id,
                source=source,
            )
        )
        _audit(session, dataset, actor, "imported", source)
        return SavedImport(dataset.id, dataset.configurator_state, report_id)


async def _lock(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    digest: str,
) -> tuple[Dataset, Connection, Table, dict[str, object]]:
    d, c, f = datasets_table.c, connections_table.c, file_sources_table.c
    row = (
        await session.execute(
            sa.select(Dataset, Connection, f.source)
            .join_from(
                Dataset,
                Connection,
                sa.and_(
                    c.id == d.connection_id,
                    c.workspace_id == d.workspace_id,
                ),
            )
            .join(
                file_sources_table,
                sa.and_(
                    f.dataset_id == d.id,
                    f.workspace_id == d.workspace_id,
                ),
            )
            .where(
                d.workspace_id == workspace_id,
                d.id == dataset_id,
                d.soft_deleted_at.is_(None),
                c.engine == "file",
            )
            .with_for_update(of=[datasets_table, connections_table, file_sources_table])
        )
    ).one_or_none()
    if row is None:
        raise FileDatasetNotFound("File Dataset not found in this workspace.")
    dataset, connection, source = row
    target = Table(dataset.id, dataset.table_name)
    if dataset.schema_name != target.schema or connection.username != target.role:
        raise SnapshotConflict("The managed reader no longer matches this Dataset.")
    if not digest or source.get("digest") != digest:
        raise SnapshotConflict(
            "This Dataset changed. Reload it and review the latest file."
        )
    if dataset.configurator_state in {"profiling", "clarifying"}:
        raise SnapshotConflict("Finish or cancel the current configuration first.")
    return dataset, connection, target, source


async def replace(
    workspace_id: uuid.UUID,
    actor: uuid.UUID,
    dataset_id: uuid.UUID,
    previous_digest: str,
    snapshot: Snapshot,
) -> SavedImport:
    await _authorize(workspace_id, actor)
    now = datetime.now(UTC)
    profiling = await asyncio.to_thread(profile, snapshot.table, now)
    async with metadata_session() as session, session.begin():
        db = await driver(session)
        dataset, _, target, old = await _lock(
            session, workspace_id, dataset_id, previous_digest
        )
        if "header_digest" in old:
            aligned = await asyncio.to_thread(align_replacement_types, old, snapshot)
            if aligned is not snapshot:
                snapshot = aligned
                profiling = await asyncio.to_thread(profile, snapshot.table, now)
        if not compatible_replacement(old, snapshot):
            if "header_digest" not in old:
                raise SnapshotConflict(
                    "Verify the original file and selection first. If the original "
                    "export is unavailable, import a new Dataset."
                )
            raise SnapshotConflict(
                "Column headings, order or types changed. "
                "Import a new Dataset to keep saved work intact."
            )
        if "header_digest" not in old:
            # The exact original upload proves the v1 headers. Preserve every
            # other field, especially the revision used by in-flight refreshes.
            verified = {
                **old,
                "parser_version": PARSER_VERSION,
                "digest": snapshot.digest,
                "header_digest": snapshot.table.header_digest,
            }
            await session.execute(
                sa.update(file_sources_table)
                .where(
                    file_sources_table.c.dataset_id == dataset_id,
                    file_sources_table.c.workspace_id == workspace_id,
                )
                .values(source=verified)
            )
            _audit(session, dataset, actor, "headers_verified", verified)
            return SavedImport(dataset_id, dataset.configurator_state)
        if previous_digest == snapshot.digest:
            return SavedImport(dataset_id, dataset.configurator_state)
        # Lock in the same order as publication (all Pins by id, then Report).
        # A paused or restorable Pin can outlive the previous file too. It
        # loses its cache but must not be automatically refreshed.
        p = pins_table.c
        active = refreshable_pin_filter()
        affected = (
            await session.execute(
                sa.select(p.id, active.label("refresh"))
                .where(p.workspace_id == workspace_id, p.dataset_id == dataset_id)
                .order_by(p.id)
                .with_for_update()
            )
        ).all()
        ids = [pin_id for pin_id, refresh in affected if refresh]
        source = provenance(str(old["name"]), snapshot, now)
        # Only the first import creates file-authored readings. Remember when
        # that data stopped being served, including across later replacements.
        # A frozen publication may still show results from before this instant.
        source["original_imported_at"] = old.get(
            "original_imported_at", old["imported_at"]
        )
        source["first_replaced_at"] = (
            old.get("first_replaced_at") or datetime.now(UTC).isoformat()
        )
        marker = old.get("whole_file_report")
        if isinstance(marker, dict):
            next_period = await advance_report_period(
                session, dataset, marker, snapshot.table
            )
            if next_period is not None:
                source["whole_file_report"] = next_period
        # _lock checks the workspace, schema and reader. Table quotes both
        # parts of the stored relation. The replacement rows use binary COPY.
        # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query
        await db.execute(f"TRUNCATE TABLE {target.relation}")
        await target.load(db, snapshot.table)
        if "charts" in old:
            source["charts"] = old["charts"]
        try:
            await check_replacement_views(session, dataset, snapshot.table, source, ids)
        except FileProblem as exc:
            raise FileProblem(
                f"The previous file is unchanged. {exc} "
                "Use a smaller export or import a new Dataset."
            ) from None
        await session.execute(
            sa.update(file_sources_table)
            .where(
                file_sources_table.c.dataset_id == dataset_id,
                file_sources_table.c.workspace_id == workspace_id,
            )
            .values(source=source)
        )
        dataset.profiling = profiling
        dataset.latest_data_date = latest_date(snapshot.table, dataset.semantic_layer)
        dataset.latest_data_date_computed_at = now
        _audit(session, dataset, actor, "replaced", source)
        # Cached rows and their version belong to the old file. Publication
        # and the default view must wait for a result from the new revision,
        # including after a failed refresh or a manual pause.
        await session.execute(
            sa.update(pins_table)
            .where(p.workspace_id == workspace_id, p.dataset_id == dataset_id)
            .values(
                last_result_rows=sa.null(),
                last_result_version_id=None,
                last_refreshed_at=None,
                last_refresh_started_at=sa.case((active, now), else_=None),
            )
        )
        # A publication executes each tile separately. Invalidate a run that
        # may have read the previous table, without changing the publication
        # or overriding its owner's refresh schedule.
        r, d = report_versions_table.c, dashboards_table.c
        await session.execute(
            sa.update(report_versions_table)
            .where(
                r.workspace_id == workspace_id,
                r.refresh_started_at.is_not(None),
                r.dashboard_id.in_(
                    sa.select(d.id).where(
                        d.workspace_id == workspace_id, d.dataset_id == dataset_id
                    )
                ),
            )
            .values(refresh_started_at=None)
        )
        for pin_id in ids:
            session.add(
                build_job(
                    "refresh_pin",
                    {
                        "workspace_id": str(workspace_id),
                        "pin_id": str(pin_id),
                    },
                )
            )
        return SavedImport(
            dataset_id, dataset.configurator_state, refresh_queued=len(ids)
        )


async def remove(
    workspace_id: uuid.UUID, actor: uuid.UUID, dataset_id: uuid.UUID, digest: str
) -> None:
    await _authorize(workspace_id, actor)
    async with metadata_session() as session, session.begin():
        db = await driver(session)
        dataset, connection, target, source = await _lock(
            session, workspace_id, dataset_id, digest
        )
        cutoff = datetime.now(UTC) - RESTORE_WINDOW
        # The locked Dataset prevents new references. Expired soft deletes can
        # still exist (Reports have no purge job). Views owned by a Report
        # or a complete Answer share their parent's restore window.
        for table in (
            conversations_table,
            dashboards_table,
            kept_answer_groups_table,
            pins_table,
        ):
            c = table.c
            dependencies = sa.select(c.id).where(
                c.workspace_id == workspace_id,
                c.dataset_id == dataset_id,
                sa.or_(c.soft_deleted_at.is_(None), c.soft_deleted_at >= cutoff),
            )
            if table is pins_table:
                dependencies = dependencies.where(standalone_pin_filter())
            if await session.scalar(dependencies.limit(1).with_for_update()):
                raise SnapshotConflict(
                    "This Dataset has saved or recoverable work. Remove its chats, "
                    "Reports and Kept Answers and allow the 30-day restore period "
                    "to end before deleting the file."
                )
        await target.drop(db)
        _audit(session, dataset, actor, "removed", source)
        await session.execute(
            sa.delete(file_sources_table).where(
                file_sources_table.c.workspace_id == workspace_id,
                file_sources_table.c.dataset_id == dataset_id,
            )
        )
        await session.delete(dataset)
        await session.flush()
        await session.delete(connection)
