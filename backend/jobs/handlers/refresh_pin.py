from __future__ import annotations

import uuid

from backend.pin_refresh.engine import REFRESH_SUPERSEDED_ERROR, refresh_pin
from backend.shared.errors import RecordedRefreshFailure


async def handle_refresh_pin(payload: dict[str, object]) -> None:
    from backend.jobs.handlers import _pool

    workspace_id = uuid.UUID(str(payload["workspace_id"]))
    pin_id = uuid.UUID(str(payload["pin_id"]))
    result = await refresh_pin(workspace_id, pin_id, pool=_pool)
    if result.status == "failed" and result.error != REFRESH_SUPERSEDED_ERROR:
        raise RecordedRefreshFailure(
            "The saved result did not refresh. Check the data source and retry."
        )
