from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time, timedelta

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from backend.jobs.queue import enqueue
from backend.models.schema import dashboards_table, report_versions_table
from backend.shared.db import metadata_session
from backend.storage.report_versions import REPORT_REFRESH_ABANDONED_AFTER_SECONDS


def report_refresh_job_id(report_version_id: uuid.UUID, day: date) -> uuid.UUID:
    return uuid.uuid5(
        uuid.NAMESPACE_URL,
        f"https://etchbi.local/jobs/report-refresh/{report_version_id}/{day.isoformat()}",
    )


async def handle_schedule_report_refreshes(payload: dict[str, object]) -> None:
    day_value = payload.get("day")
    day = (
        date.fromisoformat(str(day_value))
        if day_value is not None
        else datetime.now(UTC).date()
    )
    # A return yesterday, even just after midnight, is due again today.
    cutoff = datetime.combine(day, time.min, tzinfo=UTC)
    now = datetime.now(UTC)
    abandoned_before = now - timedelta(seconds=REPORT_REFRESH_ABANDONED_AFTER_SECONDS)
    async with metadata_session() as session:
        rows = await session.execute(
            sa.select(
                dashboards_table.c.workspace_id,
                dashboards_table.c.id.label("dashboard_id"),
                report_versions_table.c.id.label("report_version_id"),
            )
            .select_from(
                dashboards_table.join(
                    report_versions_table,
                    sa.and_(
                        report_versions_table.c.id
                        == dashboards_table.c.published_version_id,
                        report_versions_table.c.workspace_id
                        == dashboards_table.c.workspace_id,
                        report_versions_table.c.dashboard_id == dashboards_table.c.id,
                    ),
                )
            )
            .where(
                dashboards_table.c.soft_deleted_at.is_(None),
                dashboards_table.c.archived_at.is_(None),
                dashboards_table.c.refresh_schedule == "daily",
                # A refresh_started_at marker left by a refresh that was
                # itself interrupted (process killed outright, no exception
                # to clear it) must not block this report from ever being
                # scheduled again — only a genuinely recent, live marker does.
                sa.or_(
                    report_versions_table.c.refresh_started_at.is_(None),
                    report_versions_table.c.refresh_started_at < abandoned_before,
                ),
                sa.or_(
                    report_versions_table.c.last_refreshed_at.is_(None),
                    report_versions_table.c.last_refreshed_at < cutoff,
                ),
            )
        )
        due = rows.mappings().all()

    for row in due:
        try:
            await enqueue(
                "refresh_published_report",
                {
                    "workspace_id": str(row["workspace_id"]),
                    "dashboard_id": str(row["dashboard_id"]),
                    "report_version_id": str(row["report_version_id"]),
                    "scheduled_day": day.isoformat(),
                },
                job_id=report_refresh_job_id(row["report_version_id"], day),
            )
        except IntegrityError:
            continue
