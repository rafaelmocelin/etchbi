from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

from sqlalchemy.exc import IntegrityError

from backend.jobs.queue import enqueue
from backend.storage.datasets import list_all_active_datasets


def _detect_drift_job_id(dataset_id: uuid.UUID, day: date) -> uuid.UUID:
    return uuid.uuid5(
        uuid.NAMESPACE_URL,
        f"https://etchbi.local/jobs/detect-drift/{dataset_id}/{day.isoformat()}",
    )


async def handle_schedule_drift_detection(payload: dict[str, object]) -> None:
    day_value = payload.get("day")
    day = (
        date.fromisoformat(str(day_value))
        if day_value is not None
        else datetime.now(UTC).date()
    )

    datasets = await list_all_active_datasets()

    for dataset in datasets:
        try:
            await enqueue(
                "detect_drift",
                {
                    "workspace_id": str(dataset.workspace_id),
                    "dataset_id": str(dataset.id),
                },
                job_id=_detect_drift_job_id(dataset.id, day),
            )
        except IntegrityError:
            continue
