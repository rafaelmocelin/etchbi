from __future__ import annotations

from dataclasses import replace
from unittest.mock import AsyncMock

import pytest

from backend.query.connection_health import (
    ConnectionHealthProber,
    ConnectionHealthStatus,
    ProbeOutcome,
    build_verdict,
    classify,
)
from backend.query.connection_validator import (
    ConnectionTarget,
    ConnectionValidator,
    ValidationResult,
    ValidationStatus,
)


@pytest.mark.asyncio
@pytest.mark.parametrize("status", list(ValidationStatus))
async def test_starrocks_probe_and_validation_use_adapter(monkeypatch, status) -> None:
    target = replace(_target(), engine="starrocks", port=9030, tls=True)
    verdict = build_verdict(ProbeOutcome(validation_status=status, latency_ms=8))
    if status is ValidationStatus.MISSING_SELECT_PRIVILEGE:
        verdict = replace(verdict, ok=False, error_code=status.value)
    probe = AsyncMock(return_value=verdict)
    monkeypatch.setattr("backend.query.starrocks.probe", probe)
    postgres = AsyncMock()

    assert await ConnectionHealthProber(connector=postgres).probe(target) == verdict
    result = await ConnectionValidator(connector=postgres).validate(target)
    assert result.status is status

    assert probe.await_count == 2
    probe.assert_awaited_with(target)
    postgres.assert_not_called()


# --- classify(): pure, no I/O, no network -----------------------------------


def test_classify_read_write_role_is_read_write_regardless_of_latency() -> None:
    outcome = ProbeOutcome(
        validation_status=ValidationStatus.READ_WRITE_ROLE,
        latency_ms=5,
    )
    assert classify(outcome) is ConnectionHealthStatus.READ_WRITE


def test_classify_auth_failed() -> None:
    outcome = ProbeOutcome(
        validation_status=ValidationStatus.AUTH_FAILED,
        latency_ms=None,
    )
    assert classify(outcome) is ConnectionHealthStatus.AUTH_FAILED


def test_classify_network_error_is_unreachable() -> None:
    outcome = ProbeOutcome(
        validation_status=ValidationStatus.NETWORK_ERROR, latency_ms=None
    )
    assert classify(outcome) is ConnectionHealthStatus.UNREACHABLE


def test_classify_ok_under_threshold_is_ok() -> None:
    outcome = ProbeOutcome(validation_status=ValidationStatus.OK, latency_ms=1000)
    assert classify(outcome) is ConnectionHealthStatus.OK


def test_classify_ok_over_threshold_is_slow() -> None:
    outcome = ProbeOutcome(validation_status=ValidationStatus.OK, latency_ms=1001)
    assert classify(outcome) is ConnectionHealthStatus.SLOW


@pytest.mark.parametrize("latency", [50, 2500])
def test_classify_missing_select_privilege_still_reachable_and_read_only(
    latency: int,
) -> None:
    """No SELECT grants yet is not the same as unreachable or write-capable."""
    outcome = ProbeOutcome(
        validation_status=ValidationStatus.MISSING_SELECT_PRIVILEGE,
        latency_ms=latency,
    )
    verdict = build_verdict(outcome)
    assert verdict.health is ConnectionHealthStatus.MISSING_SELECT
    assert not verdict.ok and verdict.is_read_only
    assert verdict.error_code == "missing_select_privilege"


def test_classify_never_returns_untested() -> None:
    for status in ValidationStatus:
        for latency in (None, 5, 5000):
            result = classify(
                ProbeOutcome(validation_status=status, latency_ms=latency)
            )
            assert result is not ConnectionHealthStatus.UNTESTED


# --- build_verdict(): pure assembly -----------------------------------------


def test_build_verdict_ok_has_no_error_fields() -> None:
    verdict = build_verdict(
        ProbeOutcome(
            validation_status=ValidationStatus.OK,
            latency_ms=42,
            server_version="16.2",
            table_count=7,
        )
    )
    assert verdict.ok is True
    assert verdict.health is ConnectionHealthStatus.OK
    assert verdict.latency_ms == 42
    assert verdict.server_version == "16.2"
    assert verdict.table_count == 7
    assert verdict.is_read_only is True
    assert verdict.error_code is None
    assert verdict.error_detail is None


def test_build_verdict_slow_is_still_ok_true() -> None:
    verdict = build_verdict(
        ProbeOutcome(validation_status=ValidationStatus.OK, latency_ms=5000)
    )
    assert verdict.health is ConnectionHealthStatus.SLOW
    assert verdict.ok is True
    assert verdict.error_code is None


def test_build_verdict_read_write_is_not_ok_and_flags_is_read_only_false() -> None:
    verdict = build_verdict(
        ProbeOutcome(validation_status=ValidationStatus.READ_WRITE_ROLE, latency_ms=10)
    )
    assert verdict.ok is False
    assert verdict.is_read_only is False
    assert verdict.error_code == "read_write_role"
    assert verdict.error_detail


def test_build_verdict_auth_failed_has_error_code_and_null_latency() -> None:
    verdict = build_verdict(
        ProbeOutcome(validation_status=ValidationStatus.AUTH_FAILED, latency_ms=None)
    )
    assert verdict.ok is False
    assert verdict.health is ConnectionHealthStatus.AUTH_FAILED
    assert verdict.latency_ms is None
    assert verdict.error_code == "auth_failed"
    assert verdict.error_detail


def test_build_verdict_unreachable_has_error_code() -> None:
    verdict = build_verdict(
        ProbeOutcome(validation_status=ValidationStatus.NETWORK_ERROR, latency_ms=None)
    )
    assert verdict.ok is False
    assert verdict.health is ConnectionHealthStatus.UNREACHABLE
    assert verdict.error_code == "network_error"
    assert verdict.error_detail


def test_build_verdict_passes_through_readable_schemas() -> None:
    verdict = build_verdict(
        ProbeOutcome(
            validation_status=ValidationStatus.OK,
            latency_ms=10,
            readable_schemas=("gold", "public"),
        )
    )
    assert verdict.readable_schemas == ("gold", "public")


def test_build_verdict_default_readable_schemas_is_empty() -> None:
    verdict = build_verdict(
        ProbeOutcome(validation_status=ValidationStatus.AUTH_FAILED, latency_ms=None)
    )
    assert verdict.readable_schemas == ()


# --- ConnectionHealthProber.probe(): injectable, no real network -----------


class _FakeRow(dict):
    def __getitem__(self, key: object) -> object:
        return dict.__getitem__(self, key)


class _FakeConnection:
    def __init__(
        self,
        *,
        server_version: str = "16.2",
        table_count: int = 3,
        schema_names: tuple[str, ...] | None = ("public",),
    ) -> None:
        self._server_version = server_version
        self._table_count = table_count
        # ``None`` mirrors what ``array_agg(DISTINCT ...)`` returns over zero
        # matching rows in real Postgres — NULL, not an empty array.
        self._schema_names = schema_names
        self.closed = False

    async def fetchrow(self, query: str) -> _FakeRow:
        if "server_version" in query:
            return _FakeRow(server_version=self._server_version)
        return _FakeRow(table_count=self._table_count, schema_names=self._schema_names)

    async def close(self) -> None:
        self.closed = True


def _target() -> ConnectionTarget:
    return ConnectionTarget(
        host="warehouse.internal",
        port=5432,
        database_name="analytics",
        username="readonly",
        password="super-secret",
    )


@pytest.mark.asyncio
async def test_probe_ok_gathers_server_version_and_table_count() -> None:
    validator = AsyncMock()
    validator.validate.return_value = ValidationResult(status=ValidationStatus.OK)
    fake_connection = _FakeConnection(server_version="16.2", table_count=5)
    connector = AsyncMock(return_value=fake_connection)

    prober = ConnectionHealthProber(validator=validator, connector=connector)
    verdict = await prober.probe(_target())

    assert verdict.ok is True
    assert verdict.health is ConnectionHealthStatus.OK
    assert verdict.server_version == "16.2"
    assert verdict.table_count == 5
    assert verdict.latency_ms is not None
    assert verdict.latency_ms >= 0
    assert fake_connection.closed is True


@pytest.mark.asyncio
async def test_probe_ok_gathers_readable_schemas_sorted_and_deduped() -> None:
    validator = AsyncMock()
    validator.validate.return_value = ValidationResult(status=ValidationStatus.OK)
    fake_connection = _FakeConnection(schema_names=("silver", "gold", "gold", "public"))
    connector = AsyncMock(return_value=fake_connection)

    prober = ConnectionHealthProber(validator=validator, connector=connector)
    verdict = await prober.probe(_target())

    assert verdict.readable_schemas == ("gold", "public", "silver")


@pytest.mark.asyncio
async def test_probe_readable_schemas_empty_when_no_visible_tables() -> None:
    """``array_agg(DISTINCT ...)`` over zero rows is NULL, not an empty
    array. The last grant may have disappeared since validation."""
    validator = AsyncMock()
    validator.validate.return_value = ValidationResult(status=ValidationStatus.OK)
    fake_connection = _FakeConnection(table_count=0, schema_names=None)
    connector = AsyncMock(return_value=fake_connection)

    prober = ConnectionHealthProber(validator=validator, connector=connector)
    verdict = await prober.probe(_target())

    assert not verdict.ok
    assert verdict.health is ConnectionHealthStatus.MISSING_SELECT
    assert verdict.error_code == "missing_select_privilege"
    assert verdict.table_count == 0
    assert verdict.readable_schemas == ()


@pytest.mark.asyncio
async def test_probe_readable_schemas_capped_at_twelve() -> None:
    validator = AsyncMock()
    validator.validate.return_value = ValidationResult(status=ValidationStatus.OK)
    many_schemas = tuple(f"schema_{i:02d}" for i in range(20))
    fake_connection = _FakeConnection(schema_names=many_schemas)
    connector = AsyncMock(return_value=fake_connection)

    prober = ConnectionHealthProber(validator=validator, connector=connector)
    verdict = await prober.probe(_target())

    assert len(verdict.readable_schemas) == 12
    assert verdict.readable_schemas == tuple(sorted(many_schemas)[:12])


@pytest.mark.asyncio
async def test_probe_read_write_role_still_gathers_details_but_flags_unsafe() -> None:
    validator = AsyncMock()
    validator.validate.return_value = ValidationResult(
        status=ValidationStatus.READ_WRITE_ROLE
    )
    connector = AsyncMock(return_value=_FakeConnection())

    prober = ConnectionHealthProber(validator=validator, connector=connector)
    verdict = await prober.probe(_target())

    assert verdict.health is ConnectionHealthStatus.READ_WRITE
    assert verdict.ok is False
    assert verdict.is_read_only is False
    assert verdict.server_version == "16.2"


@pytest.mark.asyncio
async def test_probe_auth_failed_never_opens_a_second_connection() -> None:
    validator = AsyncMock()
    validator.validate.return_value = ValidationResult(
        status=ValidationStatus.AUTH_FAILED
    )
    connector = AsyncMock()

    prober = ConnectionHealthProber(validator=validator, connector=connector)
    verdict = await prober.probe(_target())

    assert verdict.health is ConnectionHealthStatus.AUTH_FAILED
    assert verdict.latency_ms is None
    assert verdict.server_version is None
    assert verdict.table_count is None
    assert verdict.readable_schemas == ()
    connector.assert_not_called()


@pytest.mark.asyncio
async def test_probe_network_error_never_opens_a_second_connection() -> None:
    validator = AsyncMock()
    validator.validate.return_value = ValidationResult(
        status=ValidationStatus.NETWORK_ERROR
    )
    connector = AsyncMock()

    prober = ConnectionHealthProber(validator=validator, connector=connector)
    verdict = await prober.probe(_target())

    assert verdict.health is ConnectionHealthStatus.UNREACHABLE
    assert verdict.readable_schemas == ()
    connector.assert_not_called()


@pytest.mark.asyncio
async def test_probe_survives_follow_up_query_failure() -> None:
    """A reachable connection whose follow-up queries fail still reports ok
    — ``readable_schemas`` is best-effort exactly like ``table_count``/
    ``server_version`` and degrades to empty rather than failing the probe.
    """
    validator = AsyncMock()
    validator.validate.return_value = ValidationResult(status=ValidationStatus.OK)

    class _BrokenConnection(_FakeConnection):
        async def fetchrow(self, query: str) -> _FakeRow:
            raise OSError("boom")

    connector = AsyncMock(return_value=_BrokenConnection())

    prober = ConnectionHealthProber(validator=validator, connector=connector)
    verdict = await prober.probe(_target())

    assert verdict.health is ConnectionHealthStatus.OK
    assert verdict.server_version is None
    assert verdict.table_count is None
    assert verdict.readable_schemas == ()


@pytest.mark.asyncio
async def test_probe_survives_malformed_schema_names_value() -> None:
    """A driver returning something other than a list/tuple for
    ``schema_names`` (a defensive edge case, not a real asyncpg shape) must
    degrade to an empty tuple rather than raising."""
    validator = AsyncMock()
    validator.validate.return_value = ValidationResult(status=ValidationStatus.OK)

    class _WeirdConnection(_FakeConnection):
        async def fetchrow(self, query: str) -> _FakeRow:
            if "server_version" in query:
                return _FakeRow(server_version="16.2")
            return _FakeRow(table_count=3, schema_names="not-a-list")

    connector = AsyncMock(return_value=_WeirdConnection())

    prober = ConnectionHealthProber(validator=validator, connector=connector)
    verdict = await prober.probe(_target())

    assert verdict.health is ConnectionHealthStatus.OK
    assert verdict.table_count == 3
    assert verdict.readable_schemas == ()


@pytest.mark.asyncio
async def test_postgres_missing_database_returns_safe_setup_guidance() -> None:
    import asyncpg  # type: ignore[import-untyped]

    connect = AsyncMock(side_effect=asyncpg.InvalidCatalogNameError("internal-only"))
    verdict = await ConnectionHealthProber(connector=connect).probe(_target())
    assert not verdict.ok
    assert verdict.health is ConnectionHealthStatus.UNREACHABLE
    assert "database name" in (verdict.error_detail or "")
    assert "internal-only" not in str(verdict)
    connect.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure", [TimeoutError("internal-only"), OSError("internal-only"), None]
)
async def test_incomplete_grant_probe_cannot_be_saved_as_healthy(
    failure: OSError | None,
) -> None:
    conn = AsyncMock()
    conn.fetchrow = AsyncMock(return_value=None, side_effect=failure)
    connect = AsyncMock(return_value=conn)
    verdict = await ConnectionHealthProber(connector=connect).probe(_target())

    assert not verdict.ok
    assert verdict.health is ConnectionHealthStatus.UNREACHABLE
    assert "permissions" in (verdict.error_detail or "")
    assert "internal-only" not in str(verdict)
    connect.assert_awaited_once()
    conn.close.assert_awaited_once()
