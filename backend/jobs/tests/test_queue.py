"""Job-queue claim semantics.

Two things about this module's environment shape every test in it.

1. `jobs` is a *shared* table in the metadata database. A dev worker
   (`python -m backend.cli worker`) claims from the same queue, so an
   assertion of the form "the queue is now empty" is an assertion about the
   whole machine, not about the job under test. Every test here therefore
   asserts on the rows it created — via `claimed_by`, `state` and
   `run_after` — and never on the global emptiness of the queue.

2. `run_worker`'s first loop iteration performs the daily maintenance tick,
   whose handlers fan out one job per active dataset and one per pin due for
   refresh. On a database warmed by the rest of the suite that is hundreds of
   enqueues (measured at ~4.7s) before the worker can reach the job a test
   just enqueued; on a clean database it is none. The test that runs a worker
   loop therefore disables the tick, so its latency stops being a function of
   how much unrelated state the suite left behind. The tick itself is covered
   by `test_purge_soft_deletes.py`.
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from click.testing import CliRunner

from backend.cli import cli
from backend.jobs import worker as worker_module
from backend.jobs.handlers import refresh_pin, refresh_published_report
from backend.jobs.queue import claim_next, complete, enqueue, fail
from backend.jobs.worker import HANDLERS, run_worker
from backend.models.schema import Job, jobs_table, worker_heartbeats_table
from backend.pin_refresh.engine import REFRESH_SUPERSEDED_ERROR, PinRefreshResult
from backend.shared.db import get_engine, metadata_session
from backend.storage.report_versions import ReportRefreshResult

# A guard against a deadlocked worker, not a latency budget. The condition
# each wait is really waiting on is observable (a heartbeat row, a handler
# call); this only stops a hung worker from hanging the suite forever.
WORKER_DEADLOCK_GUARD_SECONDS = 10.0


@dataclass(frozen=True)
class ClaimRecord:
    """What the queue itself says happened to one job."""

    state: str
    claimed_by: str | None


async def make_job_ready(job_id: object) -> None:
    async with metadata_session() as session:
        await session.execute(
            sa.text(
                """
                UPDATE jobs
                SET run_after = CURRENT_TIMESTAMP - INTERVAL '1 second'
                WHERE id = :job_id
                """
            ),
            {"job_id": job_id},
        )
        await session.commit()


async def clear_jobs_table() -> None:
    async with metadata_session() as session:
        await session.execute(sa.text("TRUNCATE TABLE jobs RESTART IDENTITY"))
        await session.commit()


async def load_job_state(job_id: object) -> str | None:
    async with metadata_session() as session:
        result = await session.execute(
            sa.text("SELECT state FROM jobs WHERE id = :job_id"),
            {"job_id": job_id},
        )
        return result.scalar_one_or_none()


async def load_claim_records(
    job_ids: list[uuid.UUID],
) -> dict[uuid.UUID, ClaimRecord]:
    """The queue's own record of who holds each job."""
    async with metadata_session() as session:
        rows = await session.execute(
            sa.select(
                jobs_table.c.id,
                jobs_table.c.state,
                jobs_table.c.claimed_by,
            ).where(jobs_table.c.id.in_(job_ids))
        )
        return {
            row.id: ClaimRecord(state=row.state, claimed_by=row.claimed_by)
            for row in rows
        }


async def load_claim_record(job_id: uuid.UUID) -> ClaimRecord:
    records = await load_claim_records([job_id])
    record = records.get(job_id)
    assert record is not None, f"job {job_id} is missing from the queue"
    return record


async def claim_expecting(worker_id: str, expected: Job) -> Job:
    """Claim, turning "something else got there first" into a named failure.

    Without this, a dev worker claiming the row first surfaces as
    `assert None is not None` — indistinguishable from claim_next being
    broken, which is how this module's flakiness went unread for so long.
    """
    claimed_job = await claim_next(worker_id)
    if claimed_job is not None and claimed_job.id == expected.id:
        return claimed_job

    record = await load_claim_record(expected.id)
    pytest.fail(
        f"{worker_id} did not get the job it enqueued: the queue has it as "
        f"{record.state}, claimed by {record.claimed_by!r} (claim_next "
        f"returned {claimed_job.id if claimed_job else None}). A claimed_by "
        "this test did not set means another worker is claiming from this "
        "database — stop the dev worker before running the suite (CLAUDE.md)."
    )


async def load_run_after(job_id: uuid.UUID) -> datetime:
    async with metadata_session() as session:
        result = await session.execute(
            sa.select(jobs_table.c.run_after).where(jobs_table.c.id == job_id)
        )
        return result.scalar_one()


async def clear_worker_heartbeat(worker_id: str) -> None:
    async with metadata_session() as session:
        await session.execute(
            sa.delete(worker_heartbeats_table).where(
                worker_heartbeats_table.c.worker_id == worker_id
            )
        )
        await session.commit()


async def worker_is_idle(worker_id: str) -> bool:
    """True once the worker has completed a pass with no job to claim.

    `run_worker` writes a heartbeat on every iteration, with `claimed_job_id`
    set while it holds a job and NULL on an idle pass — so a NULL row is the
    queue's own evidence that this worker is up, has drained whatever was
    waiting, and is now polling.
    """
    async with metadata_session() as session:
        result = await session.execute(
            sa.select(worker_heartbeats_table.c.claimed_job_id).where(
                worker_heartbeats_table.c.worker_id == worker_id
            )
        )
        row = result.first()
    return row is not None and row.claimed_job_id is None


async def wait_until_worker_is_idle(worker_id: str) -> None:
    async with asyncio.timeout(WORKER_DEADLOCK_GUARD_SECONDS):
        while not await worker_is_idle(worker_id):
            await asyncio.sleep(0.005)


@contextlib.asynccontextmanager
async def running_worker(
    worker_id: str, stop_event: asyncio.Event
) -> AsyncIterator[asyncio.Task[None]]:
    """Run a worker for the body, and guarantee it is dead afterwards.

    A worker task that outlives its test keeps claiming and enqueueing against
    the shared queue — including *after* the cleanup that was supposed to leave
    the table empty, which poisons whatever test runs next.
    """
    worker_task = asyncio.create_task(
        run_worker(
            worker_id=worker_id,
            poll_interval_seconds=0.01,
            stop_event=stop_event,
        )
    )
    try:
        yield worker_task
    finally:
        stop_event.set()
        _, still_running = await asyncio.wait({worker_task}, timeout=2.0)
        if still_running:
            worker_task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await worker_task
        await clear_worker_heartbeat(worker_id)


async def _no_daily_job(*, now: datetime | None = None) -> bool:
    """Stand-in for the daily maintenance tick. See the module docstring."""
    del now
    return False


def disable_daily_maintenance_tick(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "enqueue_daily_purge_job",
        "enqueue_daily_drift_schedule_job",
        "enqueue_daily_pin_refresh_schedule_job",
        "enqueue_daily_latest_data_schedule_job",
        "enqueue_daily_report_refresh_schedule_job",
    ):
        monkeypatch.setattr(worker_module, name, _no_daily_job)


def run_job_test(test_body: Callable[[], Awaitable[None]]) -> None:
    async def runner() -> None:
        get_engine.cache_clear()
        await clear_jobs_table()
        try:
            await test_body()
        finally:
            await clear_jobs_table()
            await get_engine().dispose()
            get_engine.cache_clear()

    asyncio.run(runner())


@pytest.mark.parametrize(
    ("kind", "outcome", "state"),
    [
        (
            "refresh_published_report",
            ReportRefreshResult("failed", None, "private"),
            "failed",
        ),
        ("refresh_pin", PinRefreshResult("failed", None, "private"), "failed"),
        (
            "refresh_published_report",
            ReportRefreshResult("superseded", None, None),
            "done",
        ),
        (
            "refresh_pin",
            PinRefreshResult("failed", None, REFRESH_SUPERSEDED_ERROR),
            "done",
        ),
        ("refresh_pin", PinRefreshResult("not_found", None, "removed"), "done"),
    ],
)
def test_worker_reports_a_recorded_refresh_failure_only_once(
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    outcome: ReportRefreshResult | PinRefreshResult,
    state: str,
) -> None:
    async def refresh(*args: object, **kwargs: object) -> object:
        return outcome

    monkeypatch.setattr(refresh_pin, "refresh_pin", refresh)
    monkeypatch.setattr(refresh_published_report, "refresh_published_report", refresh)
    worker = "refresh-check-" + str(uuid.uuid4())

    async def scenario() -> None:
        payload: dict[str, object] = {
            key: str(uuid.uuid4()) for key in ("workspace_id", "dashboard_id", "pin_id")
        }
        job = await enqueue(kind, payload)
        try:
            assert await worker_module.process_next_job(worker)
            async with metadata_session() as session:
                row = await session.get(Job, job.id)
                assert row is not None and row.state == state
                if state == "failed":
                    assert row.attempts == 1
                    assert row.last_error and "private" not in row.last_error
                    assert row.error_fingerprint
                else:
                    assert row.last_error is None
        finally:
            await clear_worker_heartbeat(worker)

    run_job_test(scenario)


def test_claim_next_returns_the_oldest_ready_job_only() -> None:
    async def scenario() -> None:
        deferred_run_after = datetime.now(UTC) + timedelta(minutes=5)
        deferred_job = await enqueue("noop", {"name": "deferred"}, deferred_run_after)
        ready_job = await enqueue("noop", {"name": "ready"})

        claimed_job = await claim_expecting("worker-1", ready_job)

        assert claimed_job.kind == "noop"
        assert claimed_job.payload == {"name": "ready"}
        assert claimed_job.state == "claimed"
        assert claimed_job.claimed_by == "worker-1"
        assert claimed_job.claimed_at is not None
        assert claimed_job.run_after <= datetime.now(UTC)

        # A job whose run_after is in the future stays untouched — asserted on
        # the deferred row itself rather than on the queue being empty, which
        # would also be claiming that nothing else on this machine has work.
        assert deferred_job.run_after == deferred_run_after
        deferred_record = await load_claim_record(deferred_job.id)
        assert deferred_record.state == "pending"
        assert deferred_record.claimed_by is None

    run_job_test(scenario)


def test_worker_once_processes_a_noop_job_and_exits_zero() -> None:
    async def scenario() -> None:
        job = await enqueue("noop", {"name": "ready"})
        runner = CliRunner()
        await get_engine().dispose()
        get_engine.cache_clear()

        result = await asyncio.to_thread(runner.invoke, cli, ["worker", "--once"])

        get_engine.cache_clear()
        assert result.exit_code == 0, result.output
        assert await load_job_state(job.id) == "done"

    run_job_test(scenario)


def test_worker_processes_jobs_until_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    disable_daily_maintenance_tick(monkeypatch)

    async def scenario() -> None:
        handled = asyncio.Event()
        stop_event = asyncio.Event()
        worker_id = f"worker-loop-{uuid.uuid4().hex[:8]}"
        original_handler = HANDLERS["noop"]

        async def tracking_handler(payload: dict[str, object]) -> None:
            assert payload == {"name": "later"}
            handled.set()

        HANDLERS["noop"] = tracking_handler

        try:
            async with running_worker(worker_id, stop_event) as worker_task:
                # Wait on the worker's own heartbeat rather than on a clock:
                # an idle pass is recorded, so this proves the worker is up
                # and polling before the job it must pick up even exists.
                await wait_until_worker_is_idle(worker_id)

                job = await enqueue("noop", {"name": "later"})

                try:
                    async with asyncio.timeout(WORKER_DEADLOCK_GUARD_SECONDS):
                        await handled.wait()
                except TimeoutError:
                    record = await load_claim_record(job.id)
                    pytest.fail(
                        f"worker {worker_id} never handled its job: the queue "
                        f"has it as {record.state}, claimed by "
                        f"{record.claimed_by!r}. A claimed_by that is not this "
                        "worker means another worker is running against this "
                        "database — stop the dev worker before running the "
                        "suite (see CLAUDE.md)."
                    )

                stop_event.set()
                async with asyncio.timeout(WORKER_DEADLOCK_GUARD_SECONDS):
                    await worker_task

                record = await load_claim_record(job.id)
                assert record.state == "done"
                assert record.claimed_by == worker_id
        finally:
            HANDLERS["noop"] = original_handler

    run_job_test(scenario)


@pytest.mark.parametrize("iteration", range(50))
def test_concurrent_claims_never_double_deliver(iteration: int) -> None:
    async def scenario() -> None:
        # A run-unique prefix, so a claim made by anything other than this
        # test's own claimants is unambiguous in the `claimed_by` column.
        run_token = uuid.uuid4().hex[:8]

        def claimant_id(worker_index: int) -> str:
            return f"claimant-{run_token}-{worker_index}"

        jobs = [await enqueue("noop", {"index": index}) for index in range(32)]
        job_ids = [job.id for job in jobs]
        start_claiming = asyncio.Event()

        async def claimant(worker_index: int) -> list[uuid.UUID]:
            claimed_ids: list[uuid.UUID] = []
            await start_claiming.wait()

            while True:
                claimed_job = await claim_next(claimant_id(worker_index))
                if claimed_job is None:
                    return claimed_ids
                claimed_ids.append(claimed_job.id)

        claimant_tasks = [
            asyncio.create_task(claimant(worker_index)) for worker_index in range(8)
        ]
        start_claiming.set()

        claimed_lists = await asyncio.gather(*claimant_tasks)

        delivered_to: dict[uuid.UUID, str] = {}
        double_delivered: list[tuple[uuid.UUID, str, str]] = []
        for worker_index, claimed_list in enumerate(claimed_lists):
            for job_id in claimed_list:
                previous_holder = delivered_to.get(job_id)
                if previous_holder is not None:
                    double_delivered.append(
                        (job_id, previous_holder, claimant_id(worker_index))
                    )
                delivered_to[job_id] = claimant_id(worker_index)

        # Everything this test's claimants were handed, plus everything it
        # enqueued. Those are not the same set: on a machine where a dev
        # worker is running, a scheduler job can drop rows into the queue
        # mid-test and our claimants will pick those up too.
        records = await load_claim_records(list({*job_ids, *delivered_to}))

        # The invariant: one job, one claimant.
        assert not double_delivered, (
            f"claim_next handed {len(double_delivered)} jobs to two "
            "claimants, first few (job, first holder, second holder): "
            f"{[(str(j), a, b) for j, a, b in double_delivered[:5]]}"
        )

        # And the queue agrees about who holds what — a delivery that the
        # `jobs` row attributes to someone else is a double delivery that a
        # matching count would have hidden.
        misattributed = {
            str(job_id): (
                holder,
                records[job_id].claimed_by if job_id in records else "<no row>",
            )
            for job_id, holder in delivered_to.items()
            if job_id not in records or records[job_id].claimed_by != holder
        }
        assert not misattributed, (
            "claim_next returned jobs the queue attributes to a different "
            f"worker (delivered_to, claimed_by): {misattributed}"
        )

        # And the queue drains: each job this test enqueued was claimed by
        # somebody. Jobs taken by a foreign claimant are named rather than
        # silently subtracted from a count, so a dev worker claiming against
        # this database reads as what it is instead of as a lost job.
        our_records = {
            job_id: records[job_id] for job_id in job_ids if job_id in records
        }
        assert len(our_records) == len(jobs), "enqueued jobs vanished from the queue"

        left_pending = sorted(
            str(job_id)
            for job_id, record in our_records.items()
            if record.state == "pending"
        )
        foreign_claims = {
            str(job_id): record.claimed_by
            for job_id, record in our_records.items()
            if job_id not in delivered_to
        }
        assert not left_pending, (
            f"{len(left_pending)} of {len(jobs)} jobs were left unclaimed "
            f"after every claimant drained: {left_pending}. Jobs claimed by a "
            f"foreign worker: {foreign_claims or 'none'}"
        )
        claimed_by_us = [job_id for job_id in job_ids if job_id in delivered_to]
        assert len(claimed_by_us) + len(foreign_claims) == len(jobs)

    run_job_test(scenario)


def test_complete_marks_a_claimed_job_done_and_terminal() -> None:
    async def scenario() -> None:
        job = await enqueue("noop", {"name": "ready"})
        claimed_job = await claim_expecting("worker-1", job)

        await complete(claimed_job)

        assert claimed_job.state == "done"
        assert claimed_job.updated_at is not None

        # Terminal: `done` is outside the set claim_next can select from, so
        # the job can never be handed out again.
        record = await load_claim_record(claimed_job.id)
        assert record.state == "done"

    run_job_test(scenario)


def test_fail_requeues_with_backoff_until_max_attempts_then_marks_failed() -> None:
    async def scenario() -> None:
        job = await enqueue("noop", {"name": "retryable"})
        claimed_job = await claim_expecting("worker-1", job)

        first_claimed_at = claimed_job.claimed_at
        assert first_claimed_at is not None
        await fail(claimed_job, "first failure")

        assert claimed_job.state == "pending"
        assert claimed_job.attempts == 1
        assert claimed_job.last_error == "first failure"
        assert claimed_job.claimed_at is None
        assert claimed_job.claimed_by is None
        assert claimed_job.run_after > first_claimed_at
        # Requeued behind its backoff, so it is not claimable yet.
        assert await load_run_after(claimed_job.id) > datetime.now(UTC)

        first_retry_at = claimed_job.run_after
        await make_job_ready(claimed_job.id)
        second_claim = await claim_expecting("worker-2", claimed_job)

        await fail(second_claim, "second failure")

        assert second_claim.state == "pending"
        assert second_claim.attempts == 2
        assert second_claim.last_error == "second failure"
        assert second_claim.run_after > first_retry_at

        await make_job_ready(second_claim.id)
        third_claim = await claim_expecting("worker-3", second_claim)

        await fail(third_claim, "third failure")

        assert third_claim.state == "failed"
        assert third_claim.attempts == 3
        assert third_claim.last_error == "third failure"
        # Terminal after max_attempts — never requeued.
        record = await load_claim_record(third_claim.id)
        assert record.state == "failed"

    run_job_test(scenario)
