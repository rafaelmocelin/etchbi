"""Unit tests for turn time accounting."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from backend.observability.time_accounting import (
    CallTimes,
    TimeAccounting,
    account_turn_time,
)


def test_empty_inputs() -> None:
    result = account_turn_time([], [])
    assert result == TimeAccounting(
        span_ms=0,
        model_ms=0,
        sql_ms=0,
        unexplained_ms=0,
        calls_recorded=0,
        calls_missing_timing=0,
    )


def test_sequential_calls_and_sql_zero_unexplained() -> None:
    t0 = datetime(2026, 9, 28, 12, 0, 0, tzinfo=UTC)
    calls = [
        CallTimes(started_at=t0, completed_at=t0 + timedelta(milliseconds=1000)),
        CallTimes(
            started_at=t0 + timedelta(milliseconds=1500),
            completed_at=t0 + timedelta(milliseconds=2500),
        ),
    ]
    sql_runs = [{"duration_ms": 500}]

    result = account_turn_time(calls, sql_runs)
    assert result.span_ms == 2500
    assert result.model_ms == 2000
    assert result.sql_ms == 500
    assert result.unexplained_ms == 0
    assert result.calls_recorded == 2
    assert result.calls_missing_timing == 0


def test_overlapping_parallel_calls_merge() -> None:
    t0 = datetime(2026, 9, 28, 12, 0, 0, tzinfo=UTC)
    calls = [
        CallTimes(started_at=t0, completed_at=t0 + timedelta(milliseconds=2000)),
        CallTimes(
            started_at=t0 + timedelta(milliseconds=500),
            completed_at=t0 + timedelta(milliseconds=1500),
        ),
    ]
    result = account_turn_time(calls, [])
    assert result.span_ms == 2000
    assert result.model_ms == 2000
    assert result.sql_ms == 0
    assert result.unexplained_ms == 0
    assert result.calls_recorded == 2
    assert result.calls_missing_timing == 0


def test_injected_gap_reported_as_unexplained() -> None:
    t0 = datetime(2026, 9, 28, 12, 0, 0, tzinfo=UTC)
    calls = [
        CallTimes(started_at=t0, completed_at=t0 + timedelta(milliseconds=1000)),
        CallTimes(
            started_at=t0 + timedelta(milliseconds=3000),
            completed_at=t0 + timedelta(milliseconds=4000),
        ),
    ]
    result = account_turn_time(calls, [])
    assert result.span_ms == 4000
    assert result.model_ms == 2000
    assert result.sql_ms == 0
    assert result.unexplained_ms == 2000
    assert result.calls_recorded == 2


def test_calls_missing_timing_counted() -> None:
    t0 = datetime(2026, 9, 28, 12, 0, 0, tzinfo=UTC)
    calls = [
        CallTimes(started_at=t0, completed_at=t0 + timedelta(milliseconds=1000)),
        CallTimes(started_at=t0 + timedelta(milliseconds=1500), completed_at=None),
    ]
    result = account_turn_time(calls, [])
    assert result.span_ms == 1000
    assert result.model_ms == 1000
    assert result.calls_recorded == 1
    assert result.calls_missing_timing == 1
