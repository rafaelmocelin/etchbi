"""Connection activity feed — the deep module behind the detail page's Activity tab.

Public interface:
  AuditEvent                              — the shape ``storage.connections``
                                             reads audit_log rows into
  ActivityEvent                           — one merged, timeline-ready entry
  build_activity(audit_events, probe_samples, now=...) -> list[ActivityEvent]

Pure, no I/O: merges two independently-sourced sequences (audit_log rows for
this connection, and its probe history) into one newest-first timeline.
Audit rows are passed through with a small headline/detail mapping. Probe
transitions are *derived*, not stored — a probe history is just a sequence of
ok/fail booleans, and "first failure", "recovered", and "still failing" are
computed by walking it once, oldest to newest.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from backend.query.probe_history import ProbeSample

__all__ = ["AuditEvent", "ActivityEvent", "build_activity"]

Tone = Literal["ok", "bad", "idle"]

_HEADLINES: dict[str, str] = {
    "connection.created": "Connection created",
    "connection.credentials_rotated": "Credentials updated",
    "connection.deleted": "Connection removed",
}


@dataclass(frozen=True, slots=True)
class AuditEvent:
    event_type: str
    at: datetime
    payload: dict[str, object]


@dataclass(frozen=True, slots=True)
class ActivityEvent:
    at: datetime
    tone: Tone
    headline: str
    detail: str


def build_activity(
    *,
    audit_events: Sequence[AuditEvent],
    probe_samples: Sequence[ProbeSample],
    limit: int | None = None,
) -> list[ActivityEvent]:
    """Merge audit-log rows and derived probe transitions, newest first."""
    events = [_from_audit_event(event) for event in audit_events]
    events.extend(_probe_transitions(probe_samples))
    events.sort(key=lambda event: event.at, reverse=True)
    return events[:limit] if limit is not None else events


def _from_audit_event(event: AuditEvent) -> ActivityEvent:
    headline = _HEADLINES.get(event.event_type, _humanize(event.event_type))
    return ActivityEvent(
        at=event.at,
        tone="idle",
        headline=headline,
        detail=_audit_detail(event),
    )


def _audit_detail(event: AuditEvent) -> str:
    name = event.payload.get("name")
    if event.event_type == "connection.created":
        return f"'{name}' added to the workspace" if name else "added to the workspace"
    if event.event_type == "connection.credentials_rotated":
        return "credentials rotated in place — datasets stayed attached"
    if event.event_type == "connection.deleted":
        return f"'{name}' removed" if name else "removed"
    return ""


def _humanize(event_type: str) -> str:
    return event_type.replace(".", " ").replace("_", " ").strip().capitalize()


def _probe_transitions(samples: Sequence[ProbeSample]) -> list[ActivityEvent]:
    if not samples:
        return []

    ordered = sorted(samples, key=lambda sample: sample.probed_at)
    events: list[ActivityEvent] = []
    run_length = 0
    previous_ok: bool | None = None

    for sample in ordered:
        if previous_ok is None:
            run_length = 1
        elif sample.ok == previous_ok:
            run_length += 1
        else:
            if sample.ok:
                events.append(
                    ActivityEvent(
                        at=sample.probed_at,
                        tone="ok",
                        headline="Recovered",
                        detail=f"after {run_length} consecutive failed probes",
                    )
                )
            else:
                events.append(
                    ActivityEvent(
                        at=sample.probed_at,
                        tone="bad",
                        headline="First failure",
                        detail=f"after {run_length} consecutive successful probes",
                    )
                )
            run_length = 1
        previous_ok = sample.ok

    latest = ordered[-1]
    if not latest.ok and run_length > 1:
        events.append(
            ActivityEvent(
                at=latest.probed_at,
                tone="bad",
                headline="Probe failed",
                detail=f"{run_length}{_ordinal_suffix(run_length)} consecutive failure",
            )
        )
    elif latest.ok:
        # Transitions alone leave a connection that has always been healthy
        # with a blank feed, which reads as "nothing was checked" rather than
        # "everything passed". The newest success anchors it — one line, not a
        # replay of every probe.
        detail = (
            f"{latest.latency_ms} ms" if latest.latency_ms is not None else "reachable"
        )
        events.append(
            ActivityEvent(
                at=latest.probed_at,
                tone="ok",
                headline="Probe ok",
                detail=detail,
            )
        )

    return events


def _ordinal_suffix(n: int) -> str:
    if 10 <= n % 100 <= 20:
        return "th"
    return {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
