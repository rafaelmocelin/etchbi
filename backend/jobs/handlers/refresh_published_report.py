from __future__ import annotations

import uuid
from datetime import date

from backend.shared.errors import RecordedRefreshFailure
from backend.storage.report_versions import DailyRefresh, refresh_published_report


async def handle_refresh_published_report(payload: dict[str, object]) -> None:
    from backend.jobs.handlers import _pool

    requested_by = payload.get("requested_by")
    # On-open refreshes and jobs queued by older workers have no daily target.
    scheduled = None
    if "scheduled_day" in payload:
        scheduled = DailyRefresh(
            uuid.UUID(str(payload["report_version_id"])),
            date.fromisoformat(str(payload["scheduled_day"])),
        )
    result = await refresh_published_report(
        uuid.UUID(str(payload["workspace_id"])),
        uuid.UUID(str(payload["dashboard_id"])),
        pool=_pool,
        requested_by=(uuid.UUID(str(requested_by)) if requested_by else None),
        scheduled=scheduled,
    )
    if result.status == "failed":
        raise RecordedRefreshFailure(
            "The published Report did not refresh. Check the data source and retry."
        )
