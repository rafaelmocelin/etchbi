from __future__ import annotations

from datetime import UTC, datetime, timedelta

from backend.query.connection_activity import AuditEvent, build_activity
from backend.query.probe_history import ProbeSample

NOW = datetime(2026, 7, 31, 12, 0, tzinfo=UTC)


def _probe(*, hours_ago: float, ok: bool) -> ProbeSample:
    return ProbeSample(
        probed_at=NOW - timedelta(hours=hours_ago),
        ok=ok,
        latency_ms=40 if ok else None,
        health_status="ok" if ok else "unreachable",
        error_code=None if ok else "network_error",
    )


def test_empty_input_returns_empty_timeline() -> None:
    assert build_activity(audit_events=[], probe_samples=[]) == []


def test_audit_events_pass_through_newest_first() -> None:
    created = AuditEvent(
        event_type="connection.created",
        at=NOW - timedelta(days=10),
        payload={"name": "warehouse"},
    )
    rotated = AuditEvent(
        event_type="connection.credentials_rotated",
        at=NOW - timedelta(days=1),
        payload={"name": "warehouse"},
    )
    events = build_activity(audit_events=[created, rotated], probe_samples=[])

    assert [e.headline for e in events] == ["Credentials updated", "Connection created"]
    assert all(e.tone == "idle" for e in events)
    assert "warehouse" in events[1].detail


def test_unknown_event_type_is_humanized_not_dropped() -> None:
    event = AuditEvent(event_type="connection.schema_refreshed", at=NOW, payload={})
    events = build_activity(audit_events=[event], probe_samples=[])

    assert len(events) == 1
    assert events[0].headline == "Connection schema refreshed"


def test_all_success_probes_report_only_the_latest_success() -> None:
    """An always-healthy connection gets one anchoring line, not silence.

    Transitions alone would leave the feed blank, which reads as "nothing has
    been checked" rather than "every check passed" — and it is not a replay
    either: two successes still produce one event.
    """
    samples = [_probe(hours_ago=2, ok=True), _probe(hours_ago=1, ok=True)]
    events = build_activity(audit_events=[], probe_samples=samples)

    assert [e.headline for e in events] == ["Probe ok"]
    assert events[0].tone == "ok"
    assert events[0].at == samples[-1].probed_at


def test_first_failure_and_still_failing_are_both_reported() -> None:
    samples = [
        _probe(hours_ago=5, ok=True),
        _probe(hours_ago=4, ok=True),
        _probe(hours_ago=3, ok=False),
        _probe(hours_ago=2, ok=False),
        _probe(hours_ago=1, ok=False),
    ]
    events = build_activity(audit_events=[], probe_samples=samples)
    headlines = [e.headline for e in events]

    assert "First failure" in headlines
    assert "Probe failed" in headlines
    first_failure = next(e for e in events if e.headline == "First failure")
    assert first_failure.tone == "bad"
    assert first_failure.at == NOW - timedelta(hours=3)
    assert "2 consecutive successful probes" in first_failure.detail

    latest_failure = next(e for e in events if e.headline == "Probe failed")
    assert latest_failure.at == NOW - timedelta(hours=1)
    assert "3rd consecutive failure" in latest_failure.detail


def test_single_failure_run_has_no_separate_probe_failed_event() -> None:
    # A run of exactly one failure is fully described by "First failure" —
    # a second "Probe failed" event saying the same thing would be noise.
    samples = [_probe(hours_ago=2, ok=True), _probe(hours_ago=1, ok=False)]
    events = build_activity(audit_events=[], probe_samples=samples)

    assert [e.headline for e in events] == ["First failure"]


def test_recovery_is_reported_with_the_failed_run_length() -> None:
    samples = [
        _probe(hours_ago=4, ok=False),
        _probe(hours_ago=3, ok=False),
        _probe(hours_ago=2, ok=False),
        _probe(hours_ago=1, ok=True),
    ]
    events = build_activity(audit_events=[], probe_samples=samples)

    recovered = next(e for e in events if e.headline == "Recovered")
    assert recovered.tone == "ok"
    assert recovered.at == NOW - timedelta(hours=1)
    assert "3 consecutive failed probes" in recovered.detail


def test_audit_and_probe_events_merge_into_one_newest_first_timeline() -> None:
    created = AuditEvent(
        event_type="connection.created",
        at=NOW - timedelta(days=5),
        payload={"name": "warehouse"},
    )
    samples = [
        _probe(hours_ago=3, ok=True),
        _probe(hours_ago=2, ok=False),
        _probe(hours_ago=1, ok=False),
    ]
    events = build_activity(audit_events=[created], probe_samples=samples)

    ats = [e.at for e in events]
    assert ats == sorted(ats, reverse=True)
    assert events[-1].headline == "Connection created"


def test_limit_caps_the_merged_timeline() -> None:
    events_in = [
        AuditEvent(
            event_type="connection.created", at=NOW - timedelta(hours=h), payload={}
        )
        for h in range(5)
    ]
    events = build_activity(audit_events=events_in, probe_samples=[], limit=2)

    assert len(events) == 2
