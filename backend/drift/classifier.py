"""Drift classifier — pure function, no I/O."""

from __future__ import annotations

from dataclasses import dataclass

from backend.query.adapters.profile import ColumnProfile, ProfilingResult


@dataclass(frozen=True)
class DriftReport:
    additive: list[str]
    modifying: list[str]
    destructive: list[str]


def _is_nullable(col: ColumnProfile) -> bool:
    return col.nullable_fraction > 0.0


def classify_drift(old: ProfilingResult, new: ProfilingResult) -> DriftReport:
    # An empty stored profile is the first snapshot, not a table that gained
    # every column overnight. Treating it as additive drift stranded a
    # freshly configured Dataset behind a 29-row "Added" wall with no
    # continue action.
    if not old.columns:
        return DriftReport(additive=[], modifying=[], destructive=[])

    old_by_name: dict[str, ColumnProfile] = {c.name: c for c in old.columns}
    new_by_name: dict[str, ColumnProfile] = {c.name: c for c in new.columns}

    additive = [name for name in new_by_name if name not in old_by_name]
    destructive = [name for name in old_by_name if name not in new_by_name]
    modifying = [
        name
        for name in old_by_name
        if name in new_by_name
        and (
            old_by_name[name].data_type != new_by_name[name].data_type
            or _is_nullable(old_by_name[name]) != _is_nullable(new_by_name[name])
        )
    ]

    return DriftReport(additive=additive, modifying=modifying, destructive=destructive)


def public_drift_report(
    report: DriftReport, *, current_column_names: list[str]
) -> DriftReport:
    """Hide a stale first-snapshot report that lists the whole current schema.

    A nightly job can classify empty stored profiling against the live table
    and persist every column as additive. After configurator profiling fills
    in, that summary still matches the current schema exactly — it is not
    drift a person can act on.
    """
    if report.modifying or report.destructive:
        return report
    current = {name for name in current_column_names if name}
    if current and set(report.additive) == current:
        return DriftReport(additive=[], modifying=[], destructive=[])
    return report


def profiling_column_names(profiling: dict[str, object] | None) -> list[str]:
    if not isinstance(profiling, dict):
        return []
    columns = profiling.get("columns")
    if not isinstance(columns, list):
        return []
    names: list[str] = []
    for column in columns:
        if isinstance(column, dict):
            name = column.get("name")
            if isinstance(name, str) and name:
                names.append(name)
    return names


def public_drift_from_summary(
    summary: dict[str, object] | None,
    *,
    current_column_names: list[str],
) -> DriftReport:
    payload = summary or {}

    def _names(key: str) -> list[str]:
        raw = payload.get(key) or []
        if not isinstance(raw, list):
            return []
        return [item for item in raw if isinstance(item, str)]

    return public_drift_report(
        DriftReport(
            additive=_names("additive"),
            modifying=_names("modifying"),
            destructive=_names("destructive"),
        ),
        current_column_names=current_column_names,
    )


def pending_changes(previous: DriftReport, observed: DriftReport) -> DriftReport:
    """A fresh profile advances the comparison, not the admin's review.

    A later change for the same column replaces the earlier one. An
    unchanged column still needs review until dismissed or accepted.
    """
    changed = set(observed.additive + observed.modifying + observed.destructive)

    def keep(old: list[str], new: list[str]) -> list[str]:
        return [name for name in old if name not in changed] + new

    return DriftReport(
        additive=keep(previous.additive, observed.additive),
        modifying=keep(previous.modifying, observed.modifying),
        destructive=keep(previous.destructive, observed.destructive),
    )
