from __future__ import annotations

import uuid

from backend.semantic.latest_data_date import refresh_latest_data_date


async def handle_refresh_latest_data_date(payload: dict[str, object]) -> None:
    from backend.jobs.handlers import _pool

    workspace_id = uuid.UUID(str(payload["workspace_id"]))
    dataset_id = uuid.UUID(str(payload["dataset_id"]))
    await refresh_latest_data_date(workspace_id, dataset_id, pool=_pool)
