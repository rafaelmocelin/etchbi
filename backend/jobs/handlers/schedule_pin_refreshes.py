from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time

from sqlalchemy.exc import IntegrityError

from backend.jobs.queue import enqueue
from backend.storage.pins import get_pins_due_for_refresh


def pin_refresh_job_id(pin_id: uuid.UUID, day: date) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_URL, f"{pin_id}:{day.isoformat()}")


async def handle_schedule_pin_refreshes(payload: dict[str, object]) -> None:
    day_value = payload.get("day")
    day = (
        date.fromisoformat(str(day_value))
        if day_value is not None
        else datetime.now(UTC).date()
    )
    refresh_before = datetime.combine(day, time.min, tzinfo=UTC)
    pins = await get_pins_due_for_refresh(refresh_before=refresh_before, limit=None)

    for pin in pins:
        try:
            await enqueue(
                "refresh_pin",
                {
                    "workspace_id": str(pin.workspace_id),
                    "pin_id": str(pin.id),
                },
                job_id=pin_refresh_job_id(pin.id, day),
            )
        except IntegrityError:
            continue
