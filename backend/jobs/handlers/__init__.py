"""Concrete job handlers — imported by worker.py for handler registration."""

from __future__ import annotations

import uuid

from backend.query.pool import CustomerPool
from backend.semantic.profiler import profile

from . import (
    detect_drift,
    model_check,
    purge_soft_deletes,
    refresh_latest_data_date,
    refresh_pin,
    refresh_published_report,
    schedule_drift_detection,
    schedule_latest_data_refreshes,
    schedule_pin_refreshes,
    schedule_report_refreshes,
)
from .detect_drift import handle_detect_drift
from .model_check import handle_model_check
from .purge_soft_deletes import handle_purge_soft_deletes
from .refresh_latest_data_date import handle_refresh_latest_data_date
from .refresh_pin import handle_refresh_pin
from .refresh_published_report import handle_refresh_published_report
from .schedule_drift_detection import handle_schedule_drift_detection
from .schedule_latest_data_refreshes import handle_schedule_latest_data_refreshes
from .schedule_pin_refreshes import handle_schedule_pin_refreshes
from .schedule_report_refreshes import handle_schedule_report_refreshes

__all__ = [
    "detect_drift",
    "model_check",
    "handle_detect_drift",
    "handle_model_check",
    "handle_profile_dataset",
    "handle_purge_soft_deletes",
    "handle_refresh_latest_data_date",
    "handle_refresh_pin",
    "handle_refresh_published_report",
    "handle_schedule_drift_detection",
    "handle_schedule_latest_data_refreshes",
    "handle_schedule_pin_refreshes",
    "handle_schedule_report_refreshes",
    "purge_soft_deletes",
    "refresh_latest_data_date",
    "refresh_pin",
    "refresh_published_report",
    "schedule_drift_detection",
    "schedule_latest_data_refreshes",
    "schedule_pin_refreshes",
    "schedule_report_refreshes",
]

# Shared pool — one asyncpg connection pool per customer DB, reused across jobs.
_pool = CustomerPool()


async def handle_profile_dataset(payload: dict[str, object]) -> None:
    workspace_id = uuid.UUID(str(payload["workspace_id"]))
    dataset_id = uuid.UUID(str(payload["dataset_id"]))
    await profile(workspace_id, dataset_id, pool=_pool)
