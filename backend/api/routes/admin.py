from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, NamedTuple, TypedDict, cast

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, model_validator

from backend.api.middleware.auth import require_workspace_scope
from backend.jobs.error_signature import classify
from backend.models.schema import (
    AuditLogEntry,
    JobState,
    dashboards_table,
    datasets_table,
    jobs_table,
    pins_table,
    worker_heartbeats_table,
)
from backend.models.skill_loader import LATEST_SKILL_VERSIONS, SUPPORTED_SKILL_VERSIONS
from backend.permissions import require_capability
from backend.permissions.resolver import Capability
from backend.reports.persist import default_pin_skill_version
from backend.shared.db import metadata_session
from backend.storage.pins import (
    list_stale_pins,
)
from backend.widgets.registry import CATALOG_VERSION, WidgetRegistry
from backend.widgets.specs import (
    PivotTableWidgetSpec,
    ProseWidgetSpec,
    RankedBreakdownWidgetSpec,
    SectionHeadingWidgetSpec,
    SingleNumberWidgetSpec,
    TabularWidgetSpec,
    TimeTrendWidgetSpec,
)

router = APIRouter(prefix="/api/workspaces/{workspace_id}")

type WidgetSpec = (
    ProseWidgetSpec
    | SingleNumberWidgetSpec
    | TimeTrendWidgetSpec
    | RankedBreakdownWidgetSpec
    | TabularWidgetSpec
    | PivotTableWidgetSpec
    | SectionHeadingWidgetSpec
)


class WidgetFixture(TypedDict):
    widget: str
    name: str
    spec: dict[str, object]


class WidgetFixtures(TypedDict):
    valid: list[WidgetFixture]
    invalid: list[WidgetFixture]


class SkillVersionInfo(BaseModel):
    role: str
    current_version: int
    available_versions: list[int]


class WidgetVersionInfo(BaseModel):
    widget: str
    version: int


class WidgetCatalogInfo(BaseModel):
    catalog_version: str
    widgets: list[WidgetVersionInfo]


class StalePinInfo(BaseModel):
    pin_id: uuid.UUID
    dataset_id: uuid.UUID
    dataset_name: str
    title: str
    skill_version: str


class AdminVersionsResponse(BaseModel):
    skills: list[SkillVersionInfo]
    widget_catalog: WidgetCatalogInfo
    current_pin_skill_version: str
    stale_pins: list[StalePinInfo]


class AdminJobSubject(BaseModel):
    """What the job was working on, resolved to something a human recognises.

    `id` is None when the target row was deleted after the job was enqueued —
    the label degrades rather than the row disappearing.

    `dataset_id` is the subject's PARENT Dataset, and exists so the UI can build
    a canonical Dataset-scoped destination (UX-007 Slice B). Pins and Dashboards
    are only reachable through their Dataset, so without it the Jobs page could
    not offer a working link at all — which is why Round 13 removed its "Open"
    affordances rather than ship ones that landed on an unmatched route. It is
    None for a Dataset subject's own row is not the case — a Dataset is its own
    parent — but it is None whenever the target has since been deleted.

    The three types below are exactly what `_subject_ref` can emit, and the
    kind sets it dispatches on cover every job kind the queue enqueues. The
    Literal previously also declared "connection" and "workspace"; nothing
    produced either, and no job payload carries a connection id, so the
    frontend carried a `case 'connection'` branch that could never run. A type
    that promises more than the code can emit invites exactly that.
    """

    type: Literal["pin", "dataset", "dashboard"]
    id: uuid.UUID | None
    label: str
    dataset_id: uuid.UUID | None = None


class AdminJobRecord(BaseModel):
    id: uuid.UUID
    job_type: str
    status: str
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    run_after: datetime | None
    attempt: int
    max_attempts: int
    manual_retries: int
    error: str | None
    error_code: str | None
    error_fingerprint: str | None
    subject: AdminJobSubject | None
    is_sweep: bool


class BulkRetryRequest(BaseModel):
    job_ids: list[uuid.UUID] | None = None
    error_fingerprint: str | None = None

    @model_validator(mode="after")
    def exactly_one_selector(self) -> BulkRetryRequest:
        if (self.job_ids is None) == (self.error_fingerprint is None):
            raise ValueError("Supply exactly one of job_ids or error_fingerprint")
        if self.job_ids is not None and not self.job_ids:
            raise ValueError("job_ids must not be empty")
        return self


class BulkRetrySkip(BaseModel):
    job_id: uuid.UUID
    reason: str


class BulkRetryResult(BaseModel):
    retried: list[AdminJobRecord]
    skipped: list[BulkRetrySkip]


class QueueWorker(BaseModel):
    id: str
    last_seen_at: datetime
    claimed: int


class QueueSnapshot(BaseModel):
    depth: int
    running: int
    oldest_pending_age_s: int | None
    workers: list[QueueWorker]
    worker_online: bool
    last_heartbeat_at: datetime | None
    checked_at: datetime


FIXTURES_PATH = Path(__file__).resolve().parents[3] / "shared" / "widget-fixtures.json"


def _load_fixtures() -> WidgetFixtures:
    if not FIXTURES_PATH.exists():
        raise FileNotFoundError(
            f"Widget fixtures not found at {FIXTURES_PATH}. "
            "Ensure the shared/ directory is included in the deployment."
        )
    return cast(WidgetFixtures, json.loads(FIXTURES_PATH.read_text()))


def _widget_catalog_samples() -> list[dict[str, object]]:
    fixtures = _load_fixtures()
    seen_widgets: set[str] = set()
    samples: list[dict[str, object]] = []

    for fixture in fixtures["valid"]:
        widget = fixture["widget"]
        if widget in seen_widgets:
            continue
        seen_widgets.add(widget)
        samples.append(fixture["spec"])

    return samples


# Scheduler bookkeeping. These fire on a timer, always succeed, and carry no
# workspace in their payload — they exist to be folded into one line, not to
# bury the handful of rows that need a person.
SWEEP_KINDS = frozenset(
    {
        "purge_soft_deletes",
        "schedule_drift_detection",
        "schedule_latest_data_refreshes",
        "schedule_pin_refreshes",
        "schedule_report_refreshes",
    }
)

# Which payload key names the job's subject, per kind.
_PIN_KINDS = frozenset({"refresh_pin"})
_DATASET_KINDS = frozenset(
    {"detect_drift", "profile_dataset", "refresh_latest_data_date"}
)
_DASHBOARD_KINDS = frozenset({"build_dashboard_tile", "refresh_published_report"})

# A worker polls every 5s; three missed polls is a confident "silent".
WORKER_LIVENESS_SECONDS = 90

BULK_RETRY_LIMIT = 200

RETRYABLE_STATES = (JobState.FAILED.value, JobState.CANCELLED.value)


def _job_status(state: str, attempts: int) -> str:
    """The queue has one `pending` state but it means two different things.

    A job that has never run is *queued* and the queue is working as designed.
    A job that crashed and is backing off is *retrying* — same DB state, but
    the admin question ("does this need me?") is answered differently. The old
    page collapsed both into one amber chip.
    """
    if state == JobState.PENDING.value:
        return "retrying" if attempts > 0 else "pending"
    return {
        JobState.CLAIMED.value: "in_progress",
        JobState.DONE.value: "complete",
        JobState.FAILED.value: "failed",
        JobState.CANCELLED.value: "cancelled",
    }[state]


def _row_status(row: sa.RowMapping) -> str:
    return _job_status(cast(str, row["state"]), cast(int, row["attempts"]))


def _row_fingerprint(row: sa.RowMapping) -> str | None:
    """The stored fingerprint, falling back to classifying the error on read.

    The fallback is what lets rows written before migration 0035 still group
    into incidents — and it has to be the *same* derivation the bulk-retry
    endpoint matches on, or the page offers a retry that selects nothing.
    """
    stored = cast(str | None, row["error_fingerprint"])
    if stored is not None:
        return stored
    return classify(cast(str | None, row["last_error"])).fingerprint


def _job_completed_at(state: str, updated_at: datetime) -> datetime | None:
    if state in {JobState.DONE.value, JobState.FAILED.value}:
        return updated_at
    return None


def _job_scope_clause(workspace_id: uuid.UUID) -> sa.ColumnElement[bool]:
    return cast(
        sa.ColumnElement[bool],
        jobs_table.c.payload["workspace_id"].astext == str(workspace_id),
    )


def _job_list_scope_clause(workspace_id: uuid.UUID) -> sa.ColumnElement[bool]:
    """Workspace rows, plus the workspace-less scheduler sweeps.

    Sweep payloads are `{"day": ...}` with no workspace_id, so the strict
    scope clause hides them entirely — the queue's own bookkeeping was
    invisible on a page whose job is to show queue health. They carry no
    workspace-identifying data and this endpoint is MANAGE_WORKSPACE-gated,
    so surfacing them is not a cross-tenant leak. Mutations stay strictly
    scoped via `_job_scope_clause`.
    """
    return sa.or_(
        _job_scope_clause(workspace_id),
        sa.and_(
            jobs_table.c.kind.in_(SWEEP_KINDS),
            jobs_table.c.payload["workspace_id"].astext.is_(None),
        ),
    )


_JOB_COLUMNS = (
    jobs_table.c.id,
    jobs_table.c.kind,
    jobs_table.c.payload,
    jobs_table.c.state,
    jobs_table.c.created_at,
    jobs_table.c.claimed_at,
    jobs_table.c.updated_at,
    jobs_table.c.run_after,
    jobs_table.c.attempts,
    jobs_table.c.max_attempts,
    jobs_table.c.manual_retries,
    jobs_table.c.last_error,
    jobs_table.c.error_code,
    jobs_table.c.error_fingerprint,
)


async def _load_job_record(
    workspace_id: uuid.UUID,
    job_id: uuid.UUID,
) -> sa.RowMapping | None:
    async with metadata_session() as session:
        result = await session.execute(
            sa.select(*_JOB_COLUMNS).where(
                jobs_table.c.id == job_id,
                _job_scope_clause(workspace_id),
            )
        )
        return result.mappings().one_or_none()


def _payload_uuid(payload: object, key: str) -> uuid.UUID | None:
    if not isinstance(payload, dict):
        return None
    raw = payload.get(key)
    if raw is None:
        return None
    try:
        return uuid.UUID(str(raw))
    except ValueError:
        return None


def _subject_ref(row: sa.RowMapping) -> tuple[str, uuid.UUID] | None:
    """The (type, id) a row points at, before any name lookup."""
    kind = cast(str, row["kind"])
    payload = row["payload"]

    if kind in _PIN_KINDS:
        pin_id = _payload_uuid(payload, "pin_id")
        return ("pin", pin_id) if pin_id else None
    if kind in _DATASET_KINDS:
        dataset_id = _payload_uuid(payload, "dataset_id")
        return ("dataset", dataset_id) if dataset_id else None
    if kind in _DASHBOARD_KINDS:
        dashboard_id = _payload_uuid(payload, "dashboard_id")
        return ("dashboard", dashboard_id) if dashboard_id else None
    return None


class _SubjectInfo(NamedTuple):
    """A resolved subject: what to call it, and the Dataset it lives under."""

    label: str
    dataset_id: uuid.UUID | None


async def _resolve_subject_labels(
    workspace_id: uuid.UUID,
    rows: Sequence[sa.RowMapping],
) -> dict[tuple[str, uuid.UUID], _SubjectInfo]:
    """One batched lookup per subject type for the whole page of rows.

    Deliberately not per-row: `refresh_pin` alone can be most of a 200-row
    page, and the point of naming the subject is lost if it costs 200 queries.
    """
    wanted: dict[str, set[uuid.UUID]] = {
        "pin": set(),
        "dataset": set(),
        "dashboard": set(),
    }
    for row in rows:
        ref = _subject_ref(row)
        if ref is not None:
            wanted[ref[0]].add(ref[1])

    labels: dict[tuple[str, uuid.UUID], _SubjectInfo] = {}
    async with metadata_session() as session:
        if wanted["pin"]:
            result = await session.execute(
                sa.select(pins_table.c.id, pins_table.c.title, pins_table.c.dataset_id)
                .join(
                    datasets_table,
                    datasets_table.c.id == pins_table.c.dataset_id,
                )
                .where(
                    pins_table.c.id.in_(wanted["pin"]),
                    pins_table.c.workspace_id == workspace_id,
                    pins_table.c.soft_deleted_at.is_(None),
                    datasets_table.c.workspace_id == workspace_id,
                    datasets_table.c.soft_deleted_at.is_(None),
                )
            )
            for pin_id, title, dataset_id in result.all():
                labels[("pin", pin_id)] = _SubjectInfo(title, dataset_id)

        if wanted["dataset"]:
            result = await session.execute(
                sa.select(
                    datasets_table.c.id,
                    datasets_table.c.schema_name,
                    datasets_table.c.table_name,
                ).where(
                    datasets_table.c.id.in_(wanted["dataset"]),
                    datasets_table.c.workspace_id == workspace_id,
                    datasets_table.c.soft_deleted_at.is_(None),
                )
            )
            for dataset_id, schema_name, table_name in result.all():
                # A Dataset is its own parent for destination purposes.
                labels[("dataset", dataset_id)] = _SubjectInfo(
                    f"{schema_name}.{table_name}", dataset_id
                )

        if wanted["dashboard"]:
            result = await session.execute(
                sa.select(
                    dashboards_table.c.id,
                    dashboards_table.c.title,
                    dashboards_table.c.dataset_id,
                )
                .join(
                    datasets_table,
                    datasets_table.c.id == dashboards_table.c.dataset_id,
                )
                .where(
                    dashboards_table.c.id.in_(wanted["dashboard"]),
                    dashboards_table.c.workspace_id == workspace_id,
                    dashboards_table.c.soft_deleted_at.is_(None),
                    datasets_table.c.workspace_id == workspace_id,
                    datasets_table.c.soft_deleted_at.is_(None),
                )
            )
            for dashboard_id, title, dataset_id in result.all():
                labels[("dashboard", dashboard_id)] = _SubjectInfo(title, dataset_id)

    return labels


_DELETED_LABELS = {
    "pin": "Deleted pin",
    "dataset": "Deleted dataset",
    "dashboard": "Deleted dashboard",
}


def _job_subject(
    row: sa.RowMapping,
    labels: dict[tuple[str, uuid.UUID], _SubjectInfo],
) -> AdminJobSubject | None:
    ref = _subject_ref(row)
    if ref is None:
        return None

    subject_type, subject_id = ref
    info = labels.get(ref)
    if info is None:
        # The target was deleted after the job was enqueued. Keep the row —
        # a failure against a deleted pin is still a failure worth seeing —
        # but drop the id so the UI doesn't offer a dead link.
        return AdminJobSubject(
            type=cast(Any, subject_type),
            id=None,
            label=_DELETED_LABELS[subject_type],
        )

    label = info.label
    if subject_type == "dashboard":
        tile_index = row["payload"].get("planned_tile_index")
        if tile_index is not None:
            label = f"{label} · tile {tile_index}"

    return AdminJobSubject(
        type=cast(Any, subject_type),
        id=subject_id,
        label=label,
        dataset_id=info.dataset_id,
    )


def _serialize_job(
    row: sa.RowMapping,
    labels: dict[tuple[str, uuid.UUID], _SubjectInfo] | None = None,
) -> AdminJobRecord:
    state = cast(str, row["state"])
    updated_at = cast(datetime, row["updated_at"])
    attempts = cast(int, row["attempts"])
    stored_error = cast(str | None, row["last_error"])

    # Prefer the stored signature, but fall back to classifying on read so
    # rows written before migration 0035 still group into incidents.
    code = cast(str | None, row["error_code"])
    fingerprint = _row_fingerprint(row)
    if code is None and stored_error is not None:
        code = classify(stored_error).code

    return AdminJobRecord(
        id=cast(uuid.UUID, row["id"]),
        job_type=cast(str, row["kind"]),
        status=_job_status(state, attempts),
        created_at=cast(datetime, row["created_at"]),
        started_at=cast(datetime | None, row["claimed_at"]),
        completed_at=_job_completed_at(state, updated_at),
        run_after=cast(datetime | None, row["run_after"]),
        attempt=attempts,
        max_attempts=cast(int, row["max_attempts"]),
        manual_retries=cast(int, row["manual_retries"]),
        error=stored_error,
        error_code=code,
        error_fingerprint=fingerprint,
        subject=_job_subject(row, labels or {}),
        is_sweep=cast(str, row["kind"]) in SWEEP_KINDS,
    )


@router.get(
    "/widget-catalog",
    response_model=list[WidgetSpec],
    response_model_exclude_unset=True,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.MANAGE_DATASETS),
    ],
)
async def get_widget_catalog(
    workspace_id: uuid.UUID,
) -> list[dict[str, object]]:
    del workspace_id
    return _widget_catalog_samples()


@router.get(
    "/admin/jobs",
    response_model=list[AdminJobRecord],
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.VIEW_OPERATIONS),
    ],
)
async def list_jobs(workspace_id: uuid.UUID) -> list[AdminJobRecord]:
    async with metadata_session() as session:
        result = await session.execute(
            sa.select(*_JOB_COLUMNS)
            .where(_job_list_scope_clause(workspace_id))
            .order_by(jobs_table.c.created_at.desc())
            .limit(200)
        )
        rows = result.mappings().all()

    labels = await _resolve_subject_labels(workspace_id, rows)
    return [_serialize_job(row, labels) for row in rows]


# A manual retry deliberately resets `attempts` to 0 instead of incrementing
# it. The old behaviour meant a job sitting at 3 of 3 came back as attempt
# 4 of 3 and died on its first error — the retry button could not actually
# retry anything. Manual retries are counted separately.
_RETRY_VALUES: dict[str, object] = {
    "state": JobState.PENDING.value,
    "attempts": 0,
    "manual_retries": jobs_table.c.manual_retries + 1,
    "claimed_at": None,
    "claimed_by": None,
    "last_error": None,
    "error_code": None,
    "error_fingerprint": None,
    "run_after": sa.text("CURRENT_TIMESTAMP"),
    "updated_at": sa.text("CURRENT_TIMESTAMP"),
}


def _job_event(
    workspace_id: uuid.UUID,
    actor_id: uuid.UUID,
    row: sa.RowMapping,
    action: Literal["job.retry_requested", "job.cancelled"],
    *,
    bulk: bool = False,
) -> AuditLogEntry:
    """Record the operator request with the queue change, separate from its outcome."""
    kind = row["kind"]
    if kind not in _PIN_KINDS | _DATASET_KINDS | _DASHBOARD_KINDS:
        kind = "other"
    return AuditLogEntry(
        workspace_id=workspace_id,
        actor_user_id=actor_id,
        event_type=action,
        target_type="job",
        target_id=str(row["id"]),
        payload={"kind": kind, "manual_retries": row["manual_retries"], "bulk": bulk},
    )


@router.post(
    "/admin/jobs/{job_id}/retry",
    response_model=AdminJobRecord,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.MANAGE_WORKSPACE),
    ],
)
async def retry_job(
    workspace_id: uuid.UUID,
    job_id: uuid.UUID,
    http: Request,
) -> AdminJobRecord:
    async with metadata_session() as session:
        result = await session.execute(
            sa.update(jobs_table)
            .where(
                jobs_table.c.id == job_id,
                _job_scope_clause(workspace_id),
                jobs_table.c.state.in_(RETRYABLE_STATES),
            )
            .values(**_RETRY_VALUES)
            .returning(*_JOB_COLUMNS)
        )
        retried = result.mappings().one_or_none()
        if retried is not None:
            session.add(
                _job_event(
                    workspace_id, http.state.user_id, retried, "job.retry_requested"
                )
            )
        await session.commit()

    if retried is not None:
        labels = await _resolve_subject_labels(workspace_id, [retried])
        return _serialize_job(retried, labels)

    existing = await _load_job_record(workspace_id, job_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Job not found")

    raise HTTPException(status_code=409, detail="Only failed jobs can be retried")


@router.post(
    "/admin/jobs/retry",
    response_model=BulkRetryResult,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.MANAGE_WORKSPACE),
    ],
)
async def retry_jobs(
    workspace_id: uuid.UUID,
    request: BulkRetryRequest,
    http: Request,
) -> BulkRetryResult:
    """Retry an incident in one go.

    Jobs that can't be retried come back in `skipped` with a reason rather
    than failing the whole call — an incident is a mixed bag (some spent,
    some still backing off) and a partial success is the useful outcome.
    """
    selector: sa.ColumnElement[bool]
    if request.job_ids is not None:
        selector = jobs_table.c.id.in_(request.job_ids)
    else:
        # Deliberately NOT `WHERE error_fingerprint = :fp`. Rows written before
        # migration 0035 have a NULL column and are fingerprinted at read time,
        # so a SQL-side match would render a "Retry all 9" button that retries
        # nothing. Narrow in SQL to rows that could match, then compare using
        # the same derivation the list endpoint uses.
        selector = jobs_table.c.last_error.is_not(None)

    async with metadata_session() as session:
        candidates = (
            (
                await session.execute(
                    sa.select(*_JOB_COLUMNS)
                    .where(_job_scope_clause(workspace_id), selector)
                    .order_by(jobs_table.c.created_at.desc())
                    .limit(BULK_RETRY_LIMIT)
                )
            )
            .mappings()
            .all()
        )

        if request.error_fingerprint is not None:
            candidates = [
                row
                for row in candidates
                if _row_fingerprint(row) == request.error_fingerprint
            ]

        retryable = {
            cast(uuid.UUID, row["id"]): row["updated_at"]
            for row in candidates
            if cast(str, row["state"]) in RETRYABLE_STATES
        }
        skipped = [
            BulkRetrySkip(
                job_id=cast(uuid.UUID, row["id"]),
                reason=(f"Job is {_row_status(row)}, not failed or cancelled"),
            )
            for row in candidates
            if cast(str, row["state"]) not in RETRYABLE_STATES
        ]

        retried_rows: Sequence[sa.RowMapping] = []
        if retryable:
            # The selection may already be stale when the UPDATE gets its lock.
            # A later failure of the same job is a different operator decision.
            result = await session.execute(
                sa.update(jobs_table)
                .where(
                    _job_scope_clause(workspace_id),
                    jobs_table.c.state.in_(RETRYABLE_STATES),
                    sa.tuple_(jobs_table.c.id, jobs_table.c.updated_at).in_(
                        list(retryable.items())
                    ),
                )
                .values(**_RETRY_VALUES)
                .returning(*_JOB_COLUMNS)
            )
            retried_rows = result.mappings().all()
            for row in retried_rows:
                session.add(
                    _job_event(
                        workspace_id,
                        http.state.user_id,
                        row,
                        "job.retry_requested",
                        bulk=True,
                    )
                )
                del retryable[row["id"]]
            skipped.extend(
                BulkRetrySkip(job_id=job_id, reason="Job changed before retry")
                for job_id in retryable
            )

        await session.commit()

    # Anything the caller named that we never saw is out of scope or gone.
    if request.job_ids is not None:
        seen = {cast(uuid.UUID, row["id"]) for row in candidates}
        skipped.extend(
            BulkRetrySkip(job_id=job_id, reason="Job not found in this workspace")
            for job_id in request.job_ids
            if job_id not in seen
        )

    labels = await _resolve_subject_labels(workspace_id, retried_rows)
    return BulkRetryResult(
        retried=[_serialize_job(row, labels) for row in retried_rows],
        skipped=skipped,
    )


@router.post(
    "/admin/jobs/{job_id}/cancel",
    response_model=AdminJobRecord,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.MANAGE_WORKSPACE),
    ],
)
async def cancel_job(
    workspace_id: uuid.UUID,
    job_id: uuid.UUID,
    http: Request,
) -> AdminJobRecord:
    """Stop queued work before a worker picks it up.

    Only `pending` is cancellable: a claimed job is already executing inside a
    worker this endpoint cannot interrupt, and pretending otherwise would be
    worse than refusing.
    """
    async with metadata_session() as session:
        result = await session.execute(
            sa.update(jobs_table)
            .where(
                jobs_table.c.id == job_id,
                _job_scope_clause(workspace_id),
                jobs_table.c.state == JobState.PENDING.value,
            )
            .values(
                state=JobState.CANCELLED.value,
                claimed_at=None,
                claimed_by=None,
                updated_at=sa.text("CURRENT_TIMESTAMP"),
            )
            .returning(*_JOB_COLUMNS)
        )
        cancelled = result.mappings().one_or_none()
        if cancelled is not None:
            session.add(
                _job_event(workspace_id, http.state.user_id, cancelled, "job.cancelled")
            )
        await session.commit()

    if cancelled is not None:
        labels = await _resolve_subject_labels(workspace_id, [cancelled])
        return _serialize_job(cancelled, labels)

    existing = await _load_job_record(workspace_id, job_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Job not found")

    raise HTTPException(status_code=409, detail="Only queued jobs can be cancelled")


@router.get(
    "/admin/queue",
    response_model=QueueSnapshot,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.VIEW_OPERATIONS),
    ],
)
async def get_queue_snapshot(workspace_id: uuid.UUID) -> QueueSnapshot:
    """Queue depth and worker liveness.

    Deliberately global rather than workspace-scoped: there is one queue and
    one worker pool, and "is a worker alive?" has no per-workspace answer.
    The endpoint is operations-gated and returns counts, not rows.
    """
    del workspace_id
    checked_at = datetime.now(UTC)

    async with metadata_session() as session:
        counts = (
            await session.execute(
                sa.select(jobs_table.c.state, sa.func.count())
                .where(
                    jobs_table.c.state.in_(
                        (JobState.PENDING.value, JobState.CLAIMED.value)
                    )
                )
                .group_by(jobs_table.c.state)
            )
        ).all()
        by_state = {state: count for state, count in counts}

        oldest_pending = (
            await session.execute(
                sa.select(sa.func.min(jobs_table.c.created_at)).where(
                    jobs_table.c.state == JobState.PENDING.value
                )
            )
        ).scalar_one_or_none()

        worker_rows = (
            await session.execute(
                sa.select(
                    worker_heartbeats_table.c.worker_id,
                    worker_heartbeats_table.c.last_seen_at,
                    worker_heartbeats_table.c.claimed_job_id,
                ).order_by(worker_heartbeats_table.c.last_seen_at.desc())
            )
        ).all()

    workers = [
        QueueWorker(
            id=worker_id,
            last_seen_at=last_seen_at,
            claimed=1 if claimed_job_id is not None else 0,
        )
        for worker_id, last_seen_at, claimed_job_id in worker_rows
    ]
    last_heartbeat_at = workers[0].last_seen_at if workers else None
    worker_online = (
        last_heartbeat_at is not None
        and (checked_at - last_heartbeat_at).total_seconds() <= WORKER_LIVENESS_SECONDS
    )

    oldest_pending_age_s = (
        int((checked_at - oldest_pending).total_seconds())
        if oldest_pending is not None
        else None
    )

    return QueueSnapshot(
        depth=by_state.get(JobState.PENDING.value, 0),
        running=by_state.get(JobState.CLAIMED.value, 0),
        oldest_pending_age_s=oldest_pending_age_s,
        workers=workers,
        worker_online=worker_online,
        last_heartbeat_at=last_heartbeat_at,
        checked_at=checked_at,
    )


@router.get(
    "/admin/versions",
    response_model=AdminVersionsResponse,
    dependencies=[
        require_workspace_scope(),
        require_capability(Capability.VIEW_OPERATIONS),
    ],
)
async def get_versions(workspace_id: uuid.UUID) -> AdminVersionsResponse:
    skills = [
        SkillVersionInfo(
            role=role,
            current_version=LATEST_SKILL_VERSIONS[role],
            available_versions=sorted(SUPPORTED_SKILL_VERSIONS[role]),
        )
        for role in sorted(SUPPORTED_SKILL_VERSIONS)
    ]

    registry = WidgetRegistry()
    widget_catalog = WidgetCatalogInfo(
        catalog_version=CATALOG_VERSION,
        widgets=[
            WidgetVersionInfo(widget=name, version=ver)
            for name, ver in registry.registered_widgets()
        ],
    )

    current_pin_skill_version = default_pin_skill_version()
    stale = await list_stale_pins(workspace_id, current_pin_skill_version)

    return AdminVersionsResponse(
        skills=skills,
        widget_catalog=widget_catalog,
        current_pin_skill_version=current_pin_skill_version,
        stale_pins=[
            StalePinInfo(
                pin_id=s.id,
                dataset_id=s.dataset_id,
                dataset_name=s.dataset_name,
                title=s.title,
                skill_version=s.skill_version,
            )
            for s in stale
        ],
    )
