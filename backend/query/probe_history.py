"""Probe history — the deep module behind the connection detail verdict block.

Public interface:
  ProbeSample                            — the shape ``storage.connection_probes``
                                            reads rows into (defined here, not in
                                            storage, so this module stays pure and
                                            storage imports the type — the same
                                            direction as ``connection_health.py``'s
                                            ``HealthVerdict``).
  summarize(samples, now=..., ...) -> ProbeHistory   — pure, no I/O

``summarize`` takes the *full* sample list a caller has on hand — not
window-clipped — because ``failing_since`` and ``consecutive_failures``
describe the current unbroken failure run, which can start before the
bucketed window even if the window itself is only 24h. Only ``buckets`` (and
therefore ``total_probes`` and ``p50_latency_ms``, both scoped to what the
buckets represent) are clipped to ``[now - window_hours, now]``. Callers that
want a correct "failing since" answer should pass everything they have
(bounded by the storage layer's own retention — 7 days in
``storage.connection_probes.record``), not just the last 24h.
"""

from __future__ import annotations

import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

__all__ = ["ProbeSample", "ProbeBucket", "ProbeHistory", "summarize"]


@dataclass(frozen=True, slots=True)
class ProbeSample:
    probed_at: datetime
    ok: bool
    latency_ms: int | None
    health_status: str
    error_code: str | None


@dataclass(frozen=True, slots=True)
class ProbeBucket:
    start: datetime
    ok_count: int
    failed_count: int


@dataclass(frozen=True, slots=True)
class ProbeHistory:
    buckets: tuple[ProbeBucket, ...]
    window_start: datetime
    last_success_at: datetime | None
    failing_since: datetime | None
    consecutive_failures: int
    p50_latency_ms: int | None
    total_probes: int


def summarize(
    samples: Sequence[ProbeSample],
    *,
    now: datetime,
    window_hours: int = 24,
    bucket_count: int = 32,
) -> ProbeHistory:
    """Reduce a connection's probe history to what the verdict block needs.

    Handles: no samples, all-success, a single sample, and samples whose
    ``probed_at`` is after ``now`` (clock skew) — those are clamped to ``now``
    rather than crashing or silently sorting out of order.
    """
    window_duration = timedelta(hours=window_hours)
    window_start = now - window_duration
    bucket_width = window_duration / bucket_count

    buckets = [
        ProbeBucket(start=window_start + i * bucket_width, ok_count=0, failed_count=0)
        for i in range(bucket_count)
    ]

    if not samples:
        return ProbeHistory(
            buckets=tuple(buckets),
            window_start=window_start,
            last_success_at=None,
            failing_since=None,
            consecutive_failures=0,
            p50_latency_ms=None,
            total_probes=0,
        )

    # Clamp future timestamps to `now`, then sort oldest -> newest. Ties (e.g.
    # two samples both clamped to `now`) fall back to their original
    # timestamp so a genuinely later probe still sorts after an earlier one
    # that merely also drifted past `now`.
    clamped = sorted(
        ((min(sample.probed_at, now), sample) for sample in samples),
        key=lambda pair: (pair[0], pair[1].probed_at),
    )

    # Bucket assignment + in-window aggregates.
    bucket_ok_counts = [0] * bucket_count
    bucket_failed_counts = [0] * bucket_count
    in_window_latencies: list[int] = []
    for clamped_at, sample in clamped:
        if clamped_at < window_start:
            continue
        offset = clamped_at - window_start
        index = min(bucket_count - 1, int(offset / bucket_width))
        if sample.ok:
            bucket_ok_counts[index] += 1
            if sample.latency_ms is not None:
                in_window_latencies.append(sample.latency_ms)
        else:
            bucket_failed_counts[index] += 1

    buckets = [
        ProbeBucket(
            start=bucket.start,
            ok_count=bucket_ok_counts[i],
            failed_count=bucket_failed_counts[i],
        )
        for i, bucket in enumerate(buckets)
    ]
    total_probes = sum(bucket_ok_counts) + sum(bucket_failed_counts)
    p50_latency_ms = (
        round(statistics.median(in_window_latencies))
        if in_window_latencies
        else None
    )

    # Full-history (not window-clipped) pass for last success + the current
    # failure run, since that run can predate the bucketed window.
    last_success_at: datetime | None = None
    for _, sample in clamped:
        if sample.ok:
            last_success_at = sample.probed_at

    latest_sample = clamped[-1][1]
    if latest_sample.ok:
        failing_since = None
        consecutive_failures = 0
    else:
        consecutive_failures = 0
        failing_since = None
        for _, sample in reversed(clamped):
            if sample.ok:
                break
            consecutive_failures += 1
            failing_since = sample.probed_at

    return ProbeHistory(
        buckets=tuple(buckets),
        window_start=window_start,
        last_success_at=last_success_at,
        failing_since=failing_since,
        consecutive_failures=consecutive_failures,
        p50_latency_ms=p50_latency_ms,
        total_probes=total_probes,
    )
