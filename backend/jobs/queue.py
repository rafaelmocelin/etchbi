from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa

from backend.jobs.error_signature import classify
from backend.models.schema import Job, JobState, jobs_table
from backend.shared.db import metadata_session

READY_CLOCK_SKEW = timedelta(seconds=1)


def utc_now() -> datetime:
    return datetime.now(UTC)


def build_job(
    kind: str,
    payload: dict[str, object],
    run_after: datetime | None = None,
    *,
    job_id: uuid.UUID | None = None,
    max_attempts: int = 3,
) -> Job:
    """A pending job row, not yet added to any session.

    Callers that must enqueue in the same transaction as other writes add it to their
    own session; ``enqueue`` is the standalone form.
    """
    return Job(
        id=job_id or uuid.uuid4(),
        kind=kind,
        payload=payload,
        state=JobState.PENDING.value,
        attempts=0,
        max_attempts=max_attempts,
        # The claim query compares against database time, so bias "now" slightly
        # into the past to avoid app/DB clock skew making fresh jobs unclaimable.
        run_after=run_after or (utc_now() - READY_CLOCK_SKEW),
    )


async def enqueue(
    kind: str,
    payload: dict[str, object],
    run_after: datetime | None = None,
    *,
    job_id: uuid.UUID | None = None,
    max_attempts: int = 3,
) -> Job:
    job = build_job(
        kind,
        payload,
        run_after,
        job_id=job_id,
        max_attempts=max_attempts,
    )

    async with metadata_session() as session:
        session.add(job)
        await session.commit()

    return job


async def cancel_pending_job(kind: str, payload_key: str, value: str) -> int:
    """Cancel the pending jobs of one kind whose payload names ``value``.

    Only ``pending`` is touched: a claimed job is already running, and its handler
    re-reads its own row before doing anything. Returns the number cancelled.
    """
    async with metadata_session() as session:
        result = await session.execute(
            sa.update(jobs_table)
            .where(
                jobs_table.c.kind == kind,
                jobs_table.c.state == JobState.PENDING.value,
                jobs_table.c.payload[payload_key].astext == value,
            )
            .values(
                state=JobState.CANCELLED.value,
                updated_at=sa.text("CURRENT_TIMESTAMP"),
            )
            .returning(jobs_table.c.id)
        )
        cancelled = result.scalars().all()
        await session.commit()
    return len(cancelled)


async def claim_next(worker_id: str) -> Job | None:
    async with metadata_session() as session:
        result = await session.execute(
            sa.text(
                """
                WITH next_job AS (
                    SELECT id
                    FROM jobs
                    WHERE state = 'pending' AND run_after <= CURRENT_TIMESTAMP
                    ORDER BY run_after, id
                    LIMIT 1
                    FOR UPDATE SKIP LOCKED
                )
                UPDATE jobs
                SET state = :claimed_state,
                    claimed_by = :worker_id,
                    claimed_at = CURRENT_TIMESTAMP,
                    updated_at = CURRENT_TIMESTAMP
                FROM next_job
                WHERE jobs.id = next_job.id
                RETURNING jobs.id
                """
            ),
            {
                "claimed_state": JobState.CLAIMED.value,
                "worker_id": worker_id,
            },
        )
        claimed_job_id = result.scalar_one_or_none()
        if claimed_job_id is None:
            await session.commit()
            return None

        claimed_job = await session.get(Job, claimed_job_id)
        await session.commit()

    if claimed_job is None:
        return None

    return claimed_job


async def complete(job: Job) -> None:
    async with metadata_session() as session:
        await session.execute(
            sa.update(jobs_table)
            .where(jobs_table.c.id == job.id)
            .values(
                state=JobState.DONE.value,
                # A job that succeeds after previously failing shouldn't keep
                # advertising its last failure — clear the whole error trio so
                # a completed job never resurfaces in an incident group.
                last_error=None,
                error_code=None,
                error_fingerprint=None,
                updated_at=sa.text("CURRENT_TIMESTAMP"),
            )
        )
        completed_job = await session.get(Job, job.id)
        await session.commit()

    if completed_job is None:
        return

    job.state = completed_job.state
    job.last_error = completed_job.last_error
    job.error_code = completed_job.error_code
    job.error_fingerprint = completed_job.error_fingerprint
    job.updated_at = completed_job.updated_at


async def fail(job: Job, reason: str, *, retry: bool = True) -> None:
    next_attempt = job.attempts + 1
    failed_at = utc_now()
    backoff_base = max(failed_at, job.claimed_at or failed_at)
    signature = classify(reason)

    values: dict[str, object] = {
        "attempts": next_attempt,
        "last_error": reason,
        "error_code": signature.code,
        "error_fingerprint": signature.fingerprint,
        "updated_at": failed_at,
    }
    if retry and next_attempt < job.max_attempts:
        values.update(
            state=JobState.PENDING.value,
            claimed_at=None,
            claimed_by=None,
            run_after=backoff_base + retry_backoff(next_attempt),
        )
    else:
        values.update(state=JobState.FAILED.value)

    async with metadata_session() as session:
        await session.execute(
            sa.update(jobs_table).where(jobs_table.c.id == job.id).values(**values)
        )
        failed_job = await session.get(Job, job.id)
        await session.commit()

    if failed_job is None:
        return

    job.state = failed_job.state
    job.attempts = failed_job.attempts
    job.run_after = failed_job.run_after
    job.claimed_at = failed_job.claimed_at
    job.claimed_by = failed_job.claimed_by
    job.last_error = failed_job.last_error
    job.error_code = failed_job.error_code
    job.error_fingerprint = failed_job.error_fingerprint
    job.updated_at = failed_job.updated_at


def retry_backoff(attempts: int) -> timedelta:
    return timedelta(seconds=2 ** (attempts - 1))
