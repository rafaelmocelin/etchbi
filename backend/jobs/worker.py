from __future__ import annotations

import asyncio
import os
import signal
import socket
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta

import sqlalchemy as sa
import structlog
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError

from backend.jobs.handlers import (
    handle_detect_drift,
    handle_model_check,
    handle_profile_dataset,
    handle_purge_soft_deletes,
    handle_refresh_latest_data_date,
    handle_refresh_pin,
    handle_refresh_published_report,
    handle_schedule_drift_detection,
    handle_schedule_latest_data_refreshes,
    handle_schedule_pin_refreshes,
    handle_schedule_report_refreshes,
)
from backend.jobs.queue import claim_next, complete, enqueue, fail
from backend.models.schema import JobState, jobs_table, worker_heartbeats_table
from backend.shared.db import metadata_session
from backend.shared.errors import CredentialDecryptionFailed, RecordedRefreshFailure

JobHandler = Callable[[dict[str, object]], Awaitable[None]]

# A worker that claims a job and then dies (crash, OOM, deploy) leaves it
# stuck in `claimed` forever. Any claim older than this lease is assumed
# abandoned and is released back to `pending` on the next sweep, without
# burning one of the job's own retry attempts.
DEFAULT_LEASE_SECONDS = 15 * 60


async def noop_handler(payload: dict[str, object]) -> None:
    del payload


HANDLERS: dict[str, JobHandler] = {
    "noop": noop_handler,
    "detect_drift": handle_detect_drift,
    "model_check": handle_model_check,
    "profile_dataset": handle_profile_dataset,
    "purge_soft_deletes": handle_purge_soft_deletes,
    "refresh_latest_data_date": handle_refresh_latest_data_date,
    "refresh_pin": handle_refresh_pin,
    "refresh_published_report": handle_refresh_published_report,
    "schedule_drift_detection": handle_schedule_drift_detection,
    "schedule_latest_data_refreshes": handle_schedule_latest_data_refreshes,
    "schedule_pin_refreshes": handle_schedule_pin_refreshes,
    "schedule_report_refreshes": handle_schedule_report_refreshes,
}


def utc_now() -> datetime:
    return datetime.now(UTC)


def daily_purge_job_id(day: date) -> uuid.UUID:
    return uuid.uuid5(
        uuid.NAMESPACE_URL,
        f"https://etchbi.local/jobs/purge-soft-deletes/{day.isoformat()}",
    )


def daily_drift_schedule_job_id(day: date) -> uuid.UUID:
    return uuid.uuid5(
        uuid.NAMESPACE_URL,
        f"https://etchbi.local/jobs/schedule-drift-detection/{day.isoformat()}",
    )


def daily_pin_refresh_schedule_job_id(day: date) -> uuid.UUID:
    return uuid.uuid5(
        uuid.NAMESPACE_URL,
        f"https://etchbi.local/jobs/schedule-pin-refreshes/{day.isoformat()}",
    )


def daily_latest_data_schedule_job_id(day: date) -> uuid.UUID:
    return uuid.uuid5(
        uuid.NAMESPACE_URL,
        f"https://etchbi.local/jobs/schedule-latest-data-refreshes/{day.isoformat()}",
    )


def daily_report_refresh_schedule_job_id(day: date) -> uuid.UUID:
    return uuid.uuid5(
        uuid.NAMESPACE_URL,
        f"https://etchbi.local/jobs/schedule-report-refreshes/{day.isoformat()}",
    )


async def enqueue_daily_purge_job(*, now: datetime | None = None) -> bool:
    resolved_now = now or utc_now()
    if resolved_now.tzinfo is None:
        day = resolved_now.replace(tzinfo=UTC).date()
    else:
        day = resolved_now.astimezone(UTC).date()

    try:
        await enqueue(
            "purge_soft_deletes",
            {"day": day.isoformat()},
            job_id=daily_purge_job_id(day),
        )
    except IntegrityError:
        return False

    return True


async def enqueue_daily_drift_schedule_job(*, now: datetime | None = None) -> bool:
    resolved_now = now or utc_now()
    if resolved_now.tzinfo is None:
        day = resolved_now.replace(tzinfo=UTC).date()
    else:
        day = resolved_now.astimezone(UTC).date()

    try:
        await enqueue(
            "schedule_drift_detection",
            {"day": day.isoformat()},
            job_id=daily_drift_schedule_job_id(day),
        )
    except IntegrityError:
        return False

    return True


async def enqueue_daily_pin_refresh_schedule_job(
    *, now: datetime | None = None
) -> bool:
    resolved_now = now or utc_now()
    if resolved_now.tzinfo is None:
        day = resolved_now.replace(tzinfo=UTC).date()
    else:
        day = resolved_now.astimezone(UTC).date()

    try:
        await enqueue(
            "schedule_pin_refreshes",
            {"day": day.isoformat()},
            job_id=daily_pin_refresh_schedule_job_id(day),
        )
    except IntegrityError:
        return False

    return True


async def enqueue_daily_latest_data_schedule_job(
    *, now: datetime | None = None
) -> bool:
    resolved_now = now or utc_now()
    if resolved_now.tzinfo is None:
        day = resolved_now.replace(tzinfo=UTC).date()
    else:
        day = resolved_now.astimezone(UTC).date()

    try:
        await enqueue(
            "schedule_latest_data_refreshes",
            {"day": day.isoformat()},
            job_id=daily_latest_data_schedule_job_id(day),
        )
    except IntegrityError:
        return False

    return True


async def enqueue_daily_report_refresh_schedule_job(
    *, now: datetime | None = None
) -> bool:
    resolved_now = now or utc_now()
    day = (
        resolved_now.replace(tzinfo=UTC).date()
        if resolved_now.tzinfo is None
        else resolved_now.astimezone(UTC).date()
    )
    try:
        await enqueue(
            "schedule_report_refreshes",
            {"day": day.isoformat()},
            job_id=daily_report_refresh_schedule_job_id(day),
        )
    except IntegrityError:
        return False
    return True


def build_worker_id() -> str:
    return f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:8]}"


def install_signal_handlers(stop_event: asyncio.Event) -> Callable[[], None]:
    loop = asyncio.get_running_loop()
    registered_signals: list[signal.Signals] = []

    for current_signal in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(current_signal, stop_event.set)
        except (NotImplementedError, RuntimeError):
            continue
        registered_signals.append(current_signal)

    def cleanup() -> None:
        for current_signal in registered_signals:
            loop.remove_signal_handler(current_signal)

    return cleanup


async def release_expired_leases(
    *, lease_seconds: float = DEFAULT_LEASE_SECONDS
) -> int:
    """Release `claimed` jobs whose lease has expired back to `pending`.

    Does not touch `attempts` — an abandoned claim isn't the job's fault, so
    releasing it must not eat into its retry budget. Returns the number of
    jobs released.
    """
    cutoff = utc_now() - timedelta(seconds=lease_seconds)
    async with metadata_session() as session:
        result = await session.execute(
            sa.update(jobs_table)
            .where(
                jobs_table.c.state == JobState.CLAIMED.value,
                jobs_table.c.claimed_at.is_not(None),
                jobs_table.c.claimed_at < cutoff,
            )
            .values(
                state=JobState.PENDING.value,
                claimed_at=None,
                claimed_by=None,
                run_after=sa.text("CURRENT_TIMESTAMP"),
                updated_at=sa.text("CURRENT_TIMESTAMP"),
            )
            .returning(jobs_table.c.id)
        )
        released_ids = result.scalars().all()
        await session.commit()

    return len(released_ids)


async def write_heartbeat(worker_id: str, *, claimed_job_id: uuid.UUID | None) -> None:
    """Upsert this worker's liveness row. Called every loop iteration —
    including idle ones, so a worker that simply has nothing to do doesn't
    look indistinguishable from a dead one."""
    now = utc_now()
    async with metadata_session() as session:
        statement = pg_insert(worker_heartbeats_table).values(
            worker_id=worker_id,
            last_seen_at=now,
            claimed_job_id=claimed_job_id,
            updated_at=now,
        )
        statement = statement.on_conflict_do_update(
            index_elements=[worker_heartbeats_table.c.worker_id],
            set_={
                "last_seen_at": statement.excluded.last_seen_at,
                "claimed_job_id": statement.excluded.claimed_job_id,
                "updated_at": statement.excluded.updated_at,
            },
        )
        await session.execute(statement)
        await session.commit()


async def process_next_job(worker_id: str) -> bool:
    logger = structlog.get_logger(__name__)
    job = await claim_next(worker_id)
    if job is None:
        return False

    await write_heartbeat(worker_id, claimed_job_id=job.id)

    handler = HANDLERS.get(job.kind)
    if handler is None:
        reason = f"no handler registered for job kind {job.kind!r}"
        logger.warning(
            "worker.job_handler_missing",
            worker_id=worker_id,
            job_id=str(job.id),
            kind=job.kind,
        )
        await fail(job, reason)
        return True

    try:
        await handler(job.payload)
    except RecordedRefreshFailure as exc:
        # The target recorded the failure, including any consecutive-failure
        # count. Retrying here would count a single outage multiple times.
        await fail(job, str(exc), retry=False)
        return True
    except CredentialDecryptionFailed as exc:
        # Known, classified and permanent for this connection: a stack trace
        # per scheduled probe buries every other error in the log without
        # telling an operator anything the message does not already say.
        logger.warning(
            "worker.job_failed",
            worker_id=worker_id,
            job_id=str(job.id),
            kind=job.kind,
            reason=CredentialDecryptionFailed.__name__,
        )
        await fail(job, str(exc))
        return True
    except Exception as exc:
        logger.exception(
            "worker.job_failed",
            worker_id=worker_id,
            job_id=str(job.id),
            kind=job.kind,
        )
        await fail(job, str(exc))
        return True

    await complete(job)
    logger.info(
        "worker.job_done",
        worker_id=worker_id,
        job_id=str(job.id),
        kind=job.kind,
    )
    return True


async def run_worker(
    *,
    once: bool = False,
    poll_interval_seconds: float = 5.0,
    stop_event: asyncio.Event | None = None,
    worker_id: str | None = None,
    lease_seconds: float = DEFAULT_LEASE_SECONDS,
) -> None:
    logger = structlog.get_logger(__name__)
    resolved_worker_id = worker_id or build_worker_id()
    resolved_stop_event = stop_event or asyncio.Event()
    scheduled_day: date | None = None
    cleanup_signal_handlers: Callable[[], None] = (
        (lambda: None) if once else install_signal_handlers(resolved_stop_event)
    )

    try:
        while not resolved_stop_event.is_set():
            current_day = utc_now().date()
            if scheduled_day != current_day:
                tick_now = datetime.combine(
                    current_day, datetime.min.time(), tzinfo=UTC
                )
                await enqueue_daily_purge_job(now=tick_now)
                await enqueue_daily_drift_schedule_job(now=tick_now)
                await enqueue_daily_pin_refresh_schedule_job(now=tick_now)
                await enqueue_daily_latest_data_schedule_job(now=tick_now)
                await enqueue_daily_report_refresh_schedule_job(now=tick_now)
                scheduled_day = current_day

            await release_expired_leases(lease_seconds=lease_seconds)

            processed = await process_next_job(resolved_worker_id)
            if not processed:
                # process_next_job already wrote the heartbeat when it
                # claimed a job; an idle pass still needs one so a worker
                # with nothing to do doesn't look like a dead one.
                await write_heartbeat(resolved_worker_id, claimed_job_id=None)
            if once:
                return
            if processed:
                continue

            logger.info("worker.idle", worker_id=resolved_worker_id)
            try:
                await asyncio.wait_for(
                    resolved_stop_event.wait(),
                    timeout=poll_interval_seconds,
                )
            except TimeoutError:
                continue
    finally:
        cleanup_signal_handlers()
