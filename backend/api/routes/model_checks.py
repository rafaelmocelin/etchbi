"""Workspace model checks (ADR 0027, MP-6b): the built-in check on the workspace model.

Routes under ``/api/workspaces/{workspace_id}/model-provider/checks``, all behind
``manage_workspace``:

- ``GET /estimate``: the cost and minutes of a full check for the current model.
- ``POST``: start a check. Creates a ``queued`` row and enqueues the ``model_check`` job
  in one transaction, under an advisory lock, so two starts cannot both pass the
  "already running" test. 409 when the workspace has a queued or running check, or when
  the model-check system is not set up.
- ``GET``: the 20 latest checks, newest first, as summaries (no answers).
- ``GET /{check_id}``: one check with its per-case results and answer text.
- ``POST /{check_id}/cancel``: cancel a queued or running check.

Nothing here returns a secret. A check's ``is_current_config`` says whether it was run
against the workspace's model as it is now.
"""

from __future__ import annotations

import statistics
import uuid
from datetime import datetime
from typing import Any, Final, Literal

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from backend.agents.model_config import config_fingerprint, resolve_model_config
from backend.api.middleware.auth import require_active_session, require_workspace_scope
from backend.evaluation.model_check.estimate import estimate_model_check_cost
from backend.evaluation.model_check.ids import (
    MODEL_CHECK_DATASET_ID,
    MODEL_CHECK_WORKSPACE_ID,
)
from backend.jobs.queue import build_job, cancel_pending_job
from backend.models.schema import datasets_table, users_table, workspaces_table
from backend.permissions import require_capability
from backend.permissions.resolver import Capability
from backend.shared.db import metadata_session
from backend.storage import audit_log, model_checks
from backend.storage.model_checks import StoredModelCheck

router = APIRouter(prefix="/api/workspaces/{workspace_id}/model-provider/checks")

JOB_KIND: Final = "model_check"
#: Namespace of the advisory lock that serialises starts per workspace.
START_LOCK_NAMESPACE: Final = "model_check.start"
NOT_SET_UP_DETAIL: Final = (
    "Model checks aren't set up on this install. "
    "An administrator needs to run model-check setup."
)
ACTIVE_DETAIL: Final = "A model check is already running for this workspace."
NOT_CANCELLABLE_DETAIL: Final = "Only a queued or running check can be cancelled."
NOT_FOUND_DETAIL: Final = "Model check not found."


class ModelCheckEstimate(BaseModel):
    cost_usd: float | None
    minutes: int
    model_id: str


class ModelCheckArm(BaseModel):
    arm: Literal["etchbi", "control"]
    completed: bool
    passed_checks: list[str]
    failed_checks: list[str]
    answer_text: str | None
    seconds: float
    cost_usd: float | None
    error: str | None


class ModelCheckCaseArms(BaseModel):
    etchbi: ModelCheckArm
    control: ModelCheckArm


class ModelCheckCase(BaseModel):
    case: str
    failure: str | None
    arms: ModelCheckCaseArms


class ModelCheckSummary(BaseModel):
    id: uuid.UUID
    state: str
    model_id: str
    config_fingerprint: str
    #: The engine's verdict once the check has finished; None before that.
    verdict: str | None
    #: Why the check ended without a verdict (config changed, stopped unexpectedly).
    reason: str | None
    #: Cases whose EtchBI run passed. Zero until a case has finished.
    passed: int
    #: Cases run so far (each one is an EtchBI run and a control run).
    runs: int
    total_cost: float | None
    median_seconds: float | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    created_by_email: str | None
    is_current_config: bool


class ModelCheckDetail(ModelCheckSummary):
    cases: list[ModelCheckCase]


def _cases_of(result: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not result:
        return []
    cases = result.get("cases")
    return list(cases) if isinstance(cases, list) else []


def _case_passed(case: dict[str, Any]) -> bool:
    # The engine's rule for a passed case: the EtchBI run completed, with no error and
    # no failing check. Progress rows carry only cases, so the numbers are read here.
    etchbi = case["arms"]["etchbi"]
    return (
        bool(etchbi["completed"])
        and etchbi["error"] is None
        and not etchbi["failed_checks"]
    )


def _numbers(
    result: dict[str, Any] | None, cases: list[dict[str, Any]]
) -> tuple[int, int, float | None]:
    """(passed, runs, median seconds) from a finished result, or from its cases."""
    if result and "runs" in result:
        return int(result["passed"]), int(result["runs"]), result.get("median_seconds")
    seconds = [case["arms"]["etchbi"]["seconds"] for case in cases]
    return (
        sum(1 for case in cases if _case_passed(case)),
        len(cases),
        statistics.median(seconds) if seconds else None,
    )


async def _emails(user_ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not user_ids:
        return {}
    async with metadata_session() as session:
        rows = await session.execute(
            sa.select(users_table.c.id, users_table.c.email).where(
                users_table.c.id.in_(user_ids)
            )
        )
        return {user_id: email for user_id, email in rows.all()}


def _summary(
    row: StoredModelCheck,
    *,
    current_fingerprint: str,
    emails: dict[uuid.UUID, str],
) -> ModelCheckSummary:
    result = row.result
    cases = _cases_of(result)
    passed, runs, median = _numbers(result, cases)
    return ModelCheckSummary(
        id=row.id,
        state=row.state,
        model_id=row.model_id,
        config_fingerprint=row.config_fingerprint,
        verdict=result.get("verdict") if result else None,
        reason=result.get("reason") if result else None,
        passed=passed,
        runs=runs,
        total_cost=None if row.total_cost is None else float(row.total_cost),
        median_seconds=median,
        created_at=row.created_at,
        started_at=row.started_at,
        finished_at=row.finished_at,
        created_by_email=emails.get(row.created_by) if row.created_by else None,
        is_current_config=row.config_fingerprint == current_fingerprint,
    )


async def _current_fingerprint(workspace_id: uuid.UUID) -> str:
    return config_fingerprint(await resolve_model_config(workspace_id))


async def _system_ready(session: AsyncSession) -> bool:
    """True when the model-check system workspace and its Dataset both exist."""
    workspace = (
        await session.execute(
            sa.select(workspaces_table.c.id).where(
                workspaces_table.c.id == MODEL_CHECK_WORKSPACE_ID
            )
        )
    ).first()
    dataset = (
        await session.execute(
            sa.select(datasets_table.c.id).where(
                datasets_table.c.id == MODEL_CHECK_DATASET_ID,
                datasets_table.c.workspace_id == MODEL_CHECK_WORKSPACE_ID,
                datasets_table.c.soft_deleted_at.is_(None),
            )
        )
    ).first()
    return workspace is not None and dataset is not None


@router.get(
    "/estimate",
    response_model=ModelCheckEstimate,
    dependencies=[
        require_workspace_scope(),
        require_active_session(),
        require_capability(Capability.MANAGE_WORKSPACE),
    ],
)
async def get_model_check_estimate(workspace_id: uuid.UUID) -> ModelCheckEstimate:
    config = await resolve_model_config(workspace_id)
    cost, minutes = estimate_model_check_cost(config)
    return ModelCheckEstimate(cost_usd=cost, minutes=minutes, model_id=config.model_id)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=ModelCheckSummary,
    dependencies=[
        require_workspace_scope(),
        require_active_session(),
        require_capability(Capability.MANAGE_WORKSPACE),
    ],
)
async def start_model_check(
    workspace_id: uuid.UUID,
    request: Request,
) -> ModelCheckSummary:
    actor_id: uuid.UUID = request.state.user_id
    config = await resolve_model_config(workspace_id)
    fingerprint = config_fingerprint(config)
    cost, minutes = estimate_model_check_cost(config)

    async with metadata_session() as session:
        if not await _system_ready(session):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail=NOT_SET_UP_DETAIL
            )
        # Held until this transaction commits, so a second start for the same workspace
        # waits here and then sees the first row.
        await session.execute(
            sa.text("SELECT pg_advisory_xact_lock(hashtext(:ns), hashtext(:ws))"),
            {"ns": START_LOCK_NAMESPACE, "ws": str(workspace_id)},
        )
        await model_checks.expire_stale(session, workspace_id)
        if await model_checks.has_active(session, workspace_id):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail=ACTIVE_DETAIL
            )
        row = await model_checks.add_queued(
            session,
            workspace_id,
            config_fingerprint=fingerprint,
            model_id=config.model_id,
            created_by=actor_id,
        )
        session.add(
            build_job(
                JOB_KIND,
                {"workspace_id": str(workspace_id), "check_id": str(row.id)},
                max_attempts=1,
            )
        )
        await session.commit()

    await audit_log.record(
        workspace_id,
        actor_id,
        "model_check.started",
        "model_check",
        str(row.id),
        {
            "model_id": config.model_id,
            "config_fingerprint": fingerprint,
            "estimate": {"cost_usd": cost, "minutes": minutes},
        },
    )
    emails = await _emails({actor_id})
    return _summary(row, current_fingerprint=fingerprint, emails=emails)


@router.get(
    "",
    response_model=list[ModelCheckSummary],
    dependencies=[
        require_workspace_scope(),
        require_active_session(),
        require_capability(Capability.MANAGE_WORKSPACE),
    ],
)
async def list_model_checks(workspace_id: uuid.UUID) -> list[ModelCheckSummary]:
    fingerprint = await _current_fingerprint(workspace_id)
    rows = await model_checks.list_latest(workspace_id, limit=20)
    emails = await _emails({row.created_by for row in rows if row.created_by})
    return [
        _summary(row, current_fingerprint=fingerprint, emails=emails) for row in rows
    ]


@router.get(
    "/{check_id}",
    response_model=ModelCheckDetail,
    dependencies=[
        require_workspace_scope(),
        require_active_session(),
        require_capability(Capability.MANAGE_WORKSPACE),
    ],
)
async def get_model_check(
    workspace_id: uuid.UUID, check_id: uuid.UUID
) -> ModelCheckDetail:
    row = await model_checks.get(workspace_id, check_id)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=NOT_FOUND_DETAIL
        )
    fingerprint = await _current_fingerprint(workspace_id)
    emails = await _emails({row.created_by} if row.created_by else set())
    summary = _summary(row, current_fingerprint=fingerprint, emails=emails)
    return ModelCheckDetail(
        **summary.model_dump(),
        cases=[ModelCheckCase.model_validate(case) for case in _cases_of(row.result)],
    )


@router.post(
    "/{check_id}/cancel",
    response_model=ModelCheckSummary,
    dependencies=[
        require_workspace_scope(),
        require_active_session(),
        require_capability(Capability.MANAGE_WORKSPACE),
    ],
)
async def cancel_model_check(
    workspace_id: uuid.UUID,
    check_id: uuid.UUID,
) -> ModelCheckSummary:
    row = await model_checks.get(workspace_id, check_id)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=NOT_FOUND_DETAIL
        )
    if not await model_checks.cancel(workspace_id, check_id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=NOT_CANCELLABLE_DETAIL
        )
    # A queued job is removed so no worker picks it up. A running one stops at its next
    # case boundary: the handler sees the row is no longer running.
    await cancel_pending_job(JOB_KIND, "check_id", str(check_id))

    row = await model_checks.get(workspace_id, check_id)
    if row is None:  # pragma: no cover - the row was just cancelled in this workspace
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=NOT_FOUND_DETAIL
        )
    fingerprint = await _current_fingerprint(workspace_id)
    emails = await _emails({row.created_by} if row.created_by else set())
    return _summary(row, current_fingerprint=fingerprint, emails=emails)
