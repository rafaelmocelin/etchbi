"""Connection health probing — the deep module behind the connections page redesign.

Public interface:
  classify(outcome) -> ConnectionHealthStatus   — pure, no I/O
  build_verdict(outcome) -> HealthVerdict        — pure, no I/O
  ConnectionHealthProber().probe(target) -> HealthVerdict  — the real network probe

``ConnectionHealthStatus`` mirrors the frontend's ``ConnectionHealthStatus``
union exactly (``ok`` / ``slow`` / ``unreachable`` / ``auth_failed`` /
``read_write`` / ``missing_select`` / ``untested``).
``untested`` is the absence of a probe. Neither classifier returns it and
only ``storage/connections.py`` writes it, and only as the initial value.

The PostgreSQL probe is built on ``connection_validator.ConnectionValidator``
rather than opening its own sockets: it reuses ``validate()`` for the
reachability + read-only-role check (timing it for latency), then — only when
that check actually reached the database — opens one more connection through
the same injectable connector to read the server version and a visible-table
count. Both the validator and the connector are constructor-injected, so
``ConnectionHealthProber`` never touches a network in tests.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from backend.query.adapters.registry import database_adapter
from backend.query.connection_validator import (
    ConnectionTarget,
    ConnectionValidator,
    SupportsConnector,
    ValidationStatus,
)

__all__ = [
    "SLOW_LATENCY_THRESHOLD_MS",
    "MAX_READABLE_SCHEMAS",
    "ConnectionHealthStatus",
    "ProbeOutcome",
    "HealthVerdict",
    "classify",
    "build_verdict",
    "ConnectionHealthProber",
]

SLOW_LATENCY_THRESHOLD_MS = 1000
MAX_READABLE_SCHEMAS = 12


class ConnectionHealthStatus(StrEnum):
    OK = "ok"
    SLOW = "slow"
    UNREACHABLE = "unreachable"
    AUTH_FAILED = "auth_failed"
    READ_WRITE = "read_write"
    MISSING_SELECT = "missing_select"
    UNTESTED = "untested"


@dataclass(frozen=True, slots=True)
class ProbeOutcome:
    """The raw signal from one connectivity attempt, pre-classification.

    ``latency_ms`` is ``None`` whenever the attempt never established a
    connection at all (auth/network failure) — there is no meaningful
    round-trip to report. ``server_version``/``table_count`` are best-effort:
    ``None`` when the follow-up queries weren't attempted or failed.
    """

    validation_status: ValidationStatus
    latency_ms: int | None
    server_version: str | None = None
    table_count: int | None = None
    readable_schemas: tuple[str, ...] = ()
    error_detail: str | None = None


@dataclass(frozen=True, slots=True)
class HealthVerdict:
    """Mirrors the frontend's ``ConnectionTestResult`` exactly.

    ``readable_schemas`` is best-effort like ``table_count``/
    ``server_version`` — empty when unknown, never a reason to fail the
    probe. It is not persisted by ``storage/connections.py:save_health``:
    nothing about it is cached, so every read is fresh.
    """

    ok: bool
    health: ConnectionHealthStatus
    latency_ms: int | None
    server_version: str | None
    is_read_only: bool
    table_count: int | None
    readable_schemas: tuple[str, ...] = ()
    error_code: str | None = None
    error_detail: str | None = None


def classify(outcome: ProbeOutcome) -> ConnectionHealthStatus:
    """Pure mapping from a probe outcome to a health verdict. No I/O.

    Precedence (each rule outranks the ones below it): auth failure, then
    unreachable, then excessive or missing grants, then slow latency, then ok. A
    read-write role is never reported as merely "slow" — trust outranks
    speed. Never returns ``UNTESTED``: that value only exists at rest, before
    any probe has run.
    """
    status = outcome.validation_status
    if status is ValidationStatus.AUTH_FAILED:
        return ConnectionHealthStatus.AUTH_FAILED
    if status is ValidationStatus.NETWORK_ERROR:
        return ConnectionHealthStatus.UNREACHABLE
    if status is ValidationStatus.READ_WRITE_ROLE:
        return ConnectionHealthStatus.READ_WRITE
    if status is ValidationStatus.MISSING_SELECT_PRIVILEGE or outcome.table_count == 0:
        return ConnectionHealthStatus.MISSING_SELECT
    if (
        outcome.latency_ms is not None
        and outcome.latency_ms > SLOW_LATENCY_THRESHOLD_MS
    ):
        return ConnectionHealthStatus.SLOW
    return ConnectionHealthStatus.OK


def build_verdict(outcome: ProbeOutcome) -> HealthVerdict:
    """Pure assembly of the full ``HealthVerdict`` from a probe outcome. No I/O."""
    health = classify(outcome)
    error = (
        ValidationStatus.MISSING_SELECT_PRIVILEGE
        if health is ConnectionHealthStatus.MISSING_SELECT
        else outcome.validation_status
    )
    healthy = health in (
        ConnectionHealthStatus.OK,
        ConnectionHealthStatus.SLOW,
    )
    return HealthVerdict(
        ok=healthy,
        health=health,
        latency_ms=outcome.latency_ms,
        server_version=outcome.server_version,
        is_read_only=health is not ConnectionHealthStatus.READ_WRITE,
        table_count=outcome.table_count,
        readable_schemas=outcome.readable_schemas,
        error_code=None if healthy else error.value,
        error_detail=(
            None if healthy else (outcome.error_detail or _default_error_detail(health))
        ),
    )


class ConnectionHealthProber:
    """Runs the reachability and read-only probe for a database target.

    Both dependencies are injectable so this never touches a network in
    tests: pass a stub ``validator`` (matching ``ConnectionValidator``'s
    public shape) and/or a stub ``connector`` (matching
    ``connection_validator.SupportsConnector``).
    """

    def __init__(
        self,
        *,
        validator: ConnectionValidator | None = None,
        connector: SupportsConnector | None = None,
    ) -> None:
        self._connector = connector
        self._validator = validator or ConnectionValidator(connector=self._connector)

    async def probe(self, target: ConnectionTarget) -> HealthVerdict:
        return await database_adapter(target.engine).probe(
            target, self._validator, self._connector
        )


def _default_error_detail(health: ConnectionHealthStatus) -> str:
    if health is ConnectionHealthStatus.AUTH_FAILED:
        return "Authentication failed — check the username and password."
    if health is ConnectionHealthStatus.UNREACHABLE:
        return "Could not reach the database host."
    if health is ConnectionHealthStatus.MISSING_SELECT:
        return "Grant schema USAGE and SELECT on a table or view, then test again."
    if health is ConnectionHealthStatus.READ_WRITE:
        return "Connection role has write privileges; a read-only role is required."
    return ""
