from __future__ import annotations

import uuid

from backend.drift.detector import detect_drift


async def handle_detect_drift(payload: dict[str, object]) -> None:
    from backend.jobs.handlers import _pool

    workspace_id = uuid.UUID(str(payload["workspace_id"]))
    dataset_id = uuid.UUID(str(payload["dataset_id"]))
    await detect_drift(workspace_id, dataset_id, pool=_pool)
