"""Pure time accounting for agent turns.

Reconciles total turn span across model calls, merged model execution intervals,
and sequential SQL durations to reveal unexplained latency gaps.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any


@dataclass(frozen=True, slots=True)
class TimeAccounting:
    span_ms: int
    model_ms: int
    sql_ms: int
    unexplained_ms: int
    calls_recorded: int
    calls_missing_timing: int


@dataclass(frozen=True, slots=True)
class CallTimes:
    started_at: datetime
    completed_at: datetime | None


def _parse_dt(val: Any) -> datetime | None:
    if isinstance(val, datetime):
        return val
    if isinstance(val, str):
        try:
            return datetime.fromisoformat(val)
        except ValueError:
            return None
    return None


def _call_dates(call: Any) -> tuple[datetime | None, datetime | None]:
    if isinstance(call, Mapping):
        return _parse_dt(call.get("started_at")), _parse_dt(call.get("completed_at"))
    return _parse_dt(getattr(call, "started_at", None)), _parse_dt(
        getattr(call, "completed_at", None)
    )


def account_turn_time(
    calls: Sequence[Any],
    sql_runs: Sequence[Any],
) -> TimeAccounting:
    """Compute turn latency accounting from model calls and SQL runs."""
    calls_recorded = 0
    calls_missing_timing = 0
    intervals: list[tuple[int, int]] = []

    for call in calls:
        started_at, completed_at = _call_dates(call)
        if started_at is None or completed_at is None:
            calls_missing_timing += 1
            continue

        calls_recorded += 1
        t_start = int(started_at.timestamp() * 1000)
        t_end = int(completed_at.timestamp() * 1000)
        if t_end < t_start:
            t_end = t_start
        intervals.append((t_start, t_end))

    if not intervals:
        span_ms = 0
        model_ms = 0
    else:
        span_ms = max(
            0, max(end for _, end in intervals) - min(start for start, _ in intervals)
        )
        sorted_intervals = sorted(intervals, key=lambda x: (x[0], x[1]))
        merged: list[tuple[int, int]] = []
        for start, end in sorted_intervals:
            if not merged:
                merged.append((start, end))
            else:
                prev_start, prev_end = merged[-1]
                if start <= prev_end:
                    merged[-1] = (prev_start, max(prev_end, end))
                else:
                    merged.append((start, end))
        model_ms = max(0, sum(end - start for start, end in merged))

    sql_ms = 0
    for run in sql_runs:
        duration: Any = None
        if isinstance(run, Mapping):
            duration = run.get("duration_ms")
        else:
            duration = getattr(run, "duration_ms", None)
        if duration is not None:
            try:
                sql_ms += max(0, int(duration))
            except (TypeError, ValueError):
                pass

    unexplained_ms = max(0, span_ms - model_ms - sql_ms)

    return TimeAccounting(
        span_ms=span_ms,
        model_ms=model_ms,
        sql_ms=sql_ms,
        unexplained_ms=unexplained_ms,
        calls_recorded=calls_recorded,
        calls_missing_timing=calls_missing_timing,
    )
