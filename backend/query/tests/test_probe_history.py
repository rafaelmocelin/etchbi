from __future__ import annotations

from datetime import UTC, datetime, timedelta

from backend.query.probe_history import ProbeSample, summarize

NOW = datetime(2026, 7, 31, 12, 0, tzinfo=UTC)


def _sample(
    *,
    hours_ago: float,
    ok: bool,
    latency_ms: int | None = 40,
    health_status: str = "ok",
    error_code: str | None = None,
) -> ProbeSample:
    return ProbeSample(
        probed_at=NOW - timedelta(hours=hours_ago),
        ok=ok,
        latency_ms=latency_ms if ok else None,
        health_status=health_status,
        error_code=error_code,
    )


# --- no samples at all -------------------------------------------------------


def test_no_samples_returns_empty_buckets_and_no_signal() -> None:
    history = summarize([], now=NOW)

    assert len(history.buckets) == 32
    assert all(b.ok_count == 0 and b.failed_count == 0 for b in history.buckets)
    assert history.window_start == NOW - timedelta(hours=24)
    assert history.last_success_at is None
    assert history.failing_since is None
    assert history.consecutive_failures == 0
    assert history.p50_latency_ms is None
    assert history.total_probes == 0


def test_buckets_are_oldest_to_newest_and_exactly_bucket_count() -> None:
    history = summarize([], now=NOW, window_hours=24, bucket_count=8)

    assert len(history.buckets) == 8
    starts = [b.start for b in history.buckets]
    assert starts == sorted(starts)
    assert starts[0] == NOW - timedelta(hours=24)


# --- all-success --------------------------------------------------------------


def test_all_success_has_no_failure_signal() -> None:
    samples = [
        _sample(hours_ago=3, ok=True, latency_ms=40),
        _sample(hours_ago=2, ok=True, latency_ms=44),
        _sample(hours_ago=1, ok=True, latency_ms=42),
    ]
    history = summarize(samples, now=NOW)

    assert history.failing_since is None
    assert history.consecutive_failures == 0
    assert history.last_success_at == NOW - timedelta(hours=1)
    assert history.total_probes == 3
    assert history.p50_latency_ms == 42


# --- a single sample ------------------------------------------------------


def test_single_successful_sample() -> None:
    history = summarize([_sample(hours_ago=1, ok=True, latency_ms=41)], now=NOW)

    assert history.total_probes == 1
    assert history.p50_latency_ms == 41
    assert history.last_success_at == NOW - timedelta(hours=1)
    assert history.consecutive_failures == 0
    assert history.failing_since is None


def test_single_failed_sample() -> None:
    history = summarize(
        [_sample(hours_ago=1, ok=False, health_status="unreachable")], now=NOW
    )

    assert history.total_probes == 1
    assert history.consecutive_failures == 1
    assert history.failing_since == NOW - timedelta(hours=1)
    assert history.last_success_at is None
    assert history.p50_latency_ms is None


# --- failure run extending outside the bucketed window ------------------------


def test_failing_since_looks_past_the_window_when_the_run_started_earlier() -> None:
    # The connection has been down for 3 days; the bucketed window is only
    # 24h. failing_since must still report the true start of the run.
    samples = [
        _sample(hours_ago=80, ok=True, latency_ms=41),
        _sample(hours_ago=72, ok=False, health_status="unreachable"),
        _sample(hours_ago=48, ok=False, health_status="unreachable"),
        _sample(hours_ago=10, ok=False, health_status="unreachable"),
        _sample(hours_ago=1, ok=False, health_status="unreachable"),
    ]
    history = summarize(samples, now=NOW, window_hours=24)

    assert history.failing_since == NOW - timedelta(hours=72)
    assert history.consecutive_failures == 4
    assert history.last_success_at == NOW - timedelta(hours=80)
    # Only the samples within the 24h window count toward total_probes
    # (the 80h/72h/48h samples predate the window; 10h/1h fall inside it).
    assert history.total_probes == 2


def test_consecutive_failures_reset_after_a_recovery() -> None:
    samples = [
        _sample(hours_ago=5, ok=False, health_status="unreachable"),
        _sample(hours_ago=4, ok=False, health_status="unreachable"),
        _sample(hours_ago=3, ok=True, latency_ms=50),
        _sample(hours_ago=2, ok=False, health_status="unreachable"),
        _sample(hours_ago=1, ok=False, health_status="unreachable"),
    ]
    history = summarize(samples, now=NOW)

    assert history.consecutive_failures == 2
    assert history.failing_since == NOW - timedelta(hours=2)
    assert history.last_success_at == NOW - timedelta(hours=3)


def test_currently_healthy_has_no_failing_since_even_after_past_failures() -> None:
    samples = [
        _sample(hours_ago=5, ok=False, health_status="unreachable"),
        _sample(hours_ago=4, ok=False, health_status="unreachable"),
        _sample(hours_ago=3, ok=True, latency_ms=50),
    ]
    history = summarize(samples, now=NOW)

    assert history.failing_since is None
    assert history.consecutive_failures == 0
    assert history.last_success_at == NOW - timedelta(hours=3)


# --- samples newer than `now` (clock skew) -------------------------------


def test_samples_after_now_are_clamped_not_crashed() -> None:
    samples = [
        _sample(hours_ago=1, ok=True, latency_ms=40),
        _sample(hours_ago=-2, ok=True, latency_ms=48),  # 2h in the "future"
    ]
    history = summarize(samples, now=NOW, window_hours=24, bucket_count=4)

    # Doesn't raise, and the future sample lands in the last bucket rather
    # than being dropped or indexed out of range.
    assert len(history.buckets) == 4
    assert history.buckets[-1].ok_count >= 1
    assert history.total_probes == 2


def test_future_failed_sample_still_counts_toward_the_current_run() -> None:
    samples = [
        _sample(hours_ago=1, ok=True, latency_ms=40),
        _sample(hours_ago=-1, ok=False, health_status="unreachable"),
    ]
    history = summarize(samples, now=NOW)

    assert history.consecutive_failures == 1
    assert history.last_success_at == NOW - timedelta(hours=1)


# --- bucket placement + p50 ------------------------------------------------


def test_p50_latency_only_counts_successful_probes_in_window() -> None:
    samples = [
        _sample(hours_ago=48, ok=True, latency_ms=999),  # outside window
        _sample(hours_ago=3, ok=True, latency_ms=10),
        _sample(hours_ago=2, ok=True, latency_ms=20),
        _sample(hours_ago=1, ok=False),  # failures never contribute latency
    ]
    history = summarize(samples, now=NOW)

    assert history.p50_latency_ms == 15
    assert history.total_probes == 3


def test_bucket_ok_and_failed_counts() -> None:
    # window_hours=24, bucket_count=24 -> each bucket is exactly 1 hour wide.
    samples = [
        _sample(hours_ago=23.5, ok=True),
        _sample(hours_ago=0.5, ok=False, health_status="unreachable"),
    ]
    history = summarize(samples, now=NOW, window_hours=24, bucket_count=24)

    assert history.buckets[0].ok_count == 1
    assert history.buckets[0].failed_count == 0
    assert history.buckets[-1].ok_count == 0
    assert history.buckets[-1].failed_count == 1


def test_samples_older_than_the_window_are_excluded_from_buckets() -> None:
    samples = [_sample(hours_ago=100, ok=True, latency_ms=40)]
    history = summarize(samples, now=NOW, window_hours=24, bucket_count=8)

    assert all(b.ok_count == 0 and b.failed_count == 0 for b in history.buckets)
    assert history.total_probes == 0
    # But it's still visible to the full-history signals.
    assert history.last_success_at == NOW - timedelta(hours=100)
