from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

import sqlalchemy as sa
from fastapi import APIRouter
from pydantic import BaseModel

from backend.models.schema import llm_calls_table, query_executions_table
from backend.shared.db import metadata_session
from backend.shared.errors import CredentialDecryptionFailed

router = APIRouter()


WINDOW_MINUTES = 5
# Excluded from the transient-degradation signal; see the query below.
PERMANENT_CREDENTIAL_ERROR = CredentialDecryptionFailed.__name__
FAILURE_RATE_THRESHOLD = 0.20
MIN_ATTEMPTS = 5


class DegradedStatusResponse(BaseModel):
    degraded: bool
    reason: str | None
    failure_rate: FailureRateStatus
    authoring_pool: AuthoringPoolStatus


class FailureRateStatus(BaseModel):
    degraded: bool
    reason: str | None
    attempt_count: int
    failure_count: int


class AuthoringPoolConnectionStatus(BaseModel):
    manager: str
    connection_id: uuid.UUID
    open_connections: int
    idle_connections: int
    in_use_connections: int
    min_connections: int | None
    max_connections: int | None
    availability: Literal["available", "saturated", "exhausted", "unknown"]


class AuthoringPoolStatus(BaseModel):
    degraded: bool
    availability: Literal["available", "saturated", "exhausted", "unknown"]
    reason: str | None
    pools: list[AuthoringPoolConnectionStatus]


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/health/degraded", response_model=DegradedStatusResponse)
async def degraded_health() -> DegradedStatusResponse:
    attempt_count, failure_count = await _load_recent_failure_stats()
    failure_rate = _failure_rate_status(
        attempt_count=attempt_count,
        failure_count=failure_count,
    )
    authoring_pool = _load_authoring_pool_status()

    return DegradedStatusResponse(
        degraded=failure_rate.degraded,
        reason=failure_rate.reason,
        failure_rate=failure_rate,
        authoring_pool=authoring_pool,
    )


async def _load_recent_failure_stats() -> tuple[int, int]:
    window_start = datetime.now(UTC) - timedelta(minutes=WINDOW_MINUTES)
    recent_attempts = sa.union_all(
        sa.select(
            sa.case(
                (llm_calls_table.c.error_code.is_not(None), 1),
                else_=0,
            ).label("failure"),
        ).where(llm_calls_table.c.started_at >= window_start),
        sa.select(
            sa.case(
                (query_executions_table.c.error_code.is_not(None), 1),
                else_=0,
            ).label("failure"),
        ).where(
            query_executions_table.c.started_at >= window_start,
            # A connection whose stored secret cannot be decrypted fails every
            # attempt, forever. Counting it here pins the banner on for everyone
            # over a fault that is permanent, specific to one connection, and
            # already reported by that connection's own health page — which is
            # where the operator can actually fix it. This banner is for
            # transient degradation.
            query_executions_table.c.error_code.is_distinct_from(
                PERMANENT_CREDENTIAL_ERROR
            ),
        ),
    ).subquery()

    async with metadata_session() as session:
        row = await session.execute(
            sa.select(
                sa.func.count().label("attempt_count"),
                sa.func.coalesce(sa.func.sum(recent_attempts.c.failure), 0).label(
                    "failure_count"
                ),
            ).select_from(recent_attempts)
        )
        mapping = row.mappings().one()

    return int(mapping["attempt_count"]), int(mapping["failure_count"])


def _failure_rate_status(
    *,
    attempt_count: int,
    failure_count: int,
) -> FailureRateStatus:
    if attempt_count == 0 or attempt_count <= MIN_ATTEMPTS:
        return FailureRateStatus(
            degraded=False,
            reason=None,
            attempt_count=attempt_count,
            failure_count=failure_count,
        )

    rate = failure_count / attempt_count
    failure_pct = round(rate * 100)
    degraded = rate > FAILURE_RATE_THRESHOLD
    return FailureRateStatus(
        degraded=degraded,
        reason=(
            f"Failure rate is {failure_pct}% across {attempt_count} recent attempts."
            if degraded
            else None
        ),
        attempt_count=attempt_count,
        failure_count=failure_count,
    )


def _load_authoring_pool_status() -> AuthoringPoolStatus:
    from backend.api.routes import dashboards as dashboard_routes

    connections: list[AuthoringPoolConnectionStatus] = []
    for manager, pool in (
        ("dashboard_routes", dashboard_routes.build_customer_pool()),
    ):
        for snapshot in pool.health_snapshot():
            connections.append(
                AuthoringPoolConnectionStatus(
                    manager=manager,
                    connection_id=snapshot.connection_id,
                    open_connections=snapshot.open_connections,
                    idle_connections=snapshot.idle_connections,
                    in_use_connections=snapshot.in_use_connections,
                    min_connections=snapshot.min_connections,
                    max_connections=snapshot.max_connections,
                    availability=snapshot.availability,
                )
            )

    if not connections:
        return AuthoringPoolStatus(
            degraded=False,
            availability="unknown",
            reason=None,
            pools=[],
        )

    if any(item.availability == "exhausted" for item in connections):
        return AuthoringPoolStatus(
            degraded=True,
            availability="exhausted",
            reason="Authoring pool capacity is exhausted for at least one connection.",
            pools=connections,
        )
    if any(item.availability == "saturated" for item in connections):
        return AuthoringPoolStatus(
            degraded=True,
            availability="saturated",
            reason="Authoring pool saturation is high for at least one connection.",
            pools=connections,
        )
    return AuthoringPoolStatus(
        degraded=False,
        availability="available",
        reason=None,
        pools=connections,
    )
