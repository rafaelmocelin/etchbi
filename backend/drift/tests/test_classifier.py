"""Tests for drift classifier — pure function, no I/O."""
from __future__ import annotations

from backend.drift.classifier import DriftReport, classify_drift
from backend.semantic.profiler import ColumnProfile, ProfilingResult


def _profiling(*columns: ColumnProfile) -> ProfilingResult:
    return ProfilingResult(
        row_count=1000,
        column_count=len(columns),
        columns=list(columns),
        sample_rows=[],
        profiled_at="2026-05-18T00:00:00Z",
    )


def _col(
    name: str, *, data_type: str = "integer", nullable_fraction: float = 0.0
) -> ColumnProfile:
    return ColumnProfile(
        name=name,
        data_type=data_type,
        nullable_fraction=nullable_fraction,
        n_distinct=10.0,
        top_values=[],
        min_value=None,
        max_value=None,
    )


# ── Behavior 1: no-change → all empty lists ──────────────────────────────────

def test_no_drift_when_schema_identical() -> None:
    old = _profiling(_col("id"), _col("name", data_type="text"), _col("amount"))
    new = _profiling(_col("id"), _col("name", data_type="text"), _col("amount"))

    report = classify_drift(old, new)

    assert report == DriftReport(additive=[], modifying=[], destructive=[])


# ── Behavior 2: additive column ───────────────────────────────────────────────

def test_new_column_appears_in_additive() -> None:
    old = _profiling(_col("id"), _col("name", data_type="text"))
    new = _profiling(
        _col("id"), _col("name", data_type="text"), _col("email", data_type="text")
    )

    report = classify_drift(old, new)

    assert report.additive == ["email"]
    assert report.modifying == []
    assert report.destructive == []


# ── Behavior 3: destructive column ───────────────────────────────────────────

def test_removed_column_appears_in_destructive() -> None:
    old = _profiling(_col("id"), _col("name", data_type="text"), _col("legacy_field"))
    new = _profiling(_col("id"), _col("name", data_type="text"))

    report = classify_drift(old, new)

    assert report.additive == []
    assert report.modifying == []
    assert report.destructive == ["legacy_field"]


# ── Behavior 4: modifying — data_type changed ─────────────────────────────────

def test_type_change_appears_in_modifying() -> None:
    old = _profiling(_col("id"), _col("amount", data_type="integer"))
    new = _profiling(_col("id"), _col("amount", data_type="numeric"))

    report = classify_drift(old, new)

    assert report.additive == []
    assert report.modifying == ["amount"]
    assert report.destructive == []


# ── Behavior 5: modifying — nullable crosses zero ─────────────────────────────

def test_nullable_fraction_crossing_zero_appears_in_modifying() -> None:
    # Column had no nulls → now has nulls (NOT NULL constraint may have been removed)
    old = _profiling(
        _col("id"), _col("email", data_type="text", nullable_fraction=0.0)
    )
    new = _profiling(
        _col("id"), _col("email", data_type="text", nullable_fraction=0.15)
    )

    report = classify_drift(old, new)

    assert "email" in report.modifying

    # Reverse: column had nulls → now has none
    old2 = _profiling(
        _col("id"), _col("email", data_type="text", nullable_fraction=0.10)
    )
    new2 = _profiling(
        _col("id"), _col("email", data_type="text", nullable_fraction=0.0)
    )

    report2 = classify_drift(old2, new2)

    assert "email" in report2.modifying


def test_nullable_fraction_staying_nonzero_not_modifying() -> None:
    # Both have nulls — fraction changed but nullable status didn't cross the boundary
    old = _profiling(_col("notes", data_type="text", nullable_fraction=0.05))
    new = _profiling(_col("notes", data_type="text", nullable_fraction=0.20))

    report = classify_drift(old, new)

    assert report.modifying == []


# ── Behavior 6: mixed — all three types simultaneously ───────────────────────

def test_mixed_drift_classifies_all_three_types() -> None:
    old = _profiling(
        _col("id"),
        _col("legacy"),          # will be removed → destructive
        _col("amount", data_type="integer"),   # type changes → modifying
    )
    new = _profiling(
        _col("id"),
        _col("amount", data_type="numeric"),   # modifying
        _col("created_at", data_type="timestamp"),  # new → additive
    )

    report = classify_drift(old, new)

    assert report.additive == ["created_at"]
    assert report.modifying == ["amount"]
    assert report.destructive == ["legacy"]


def test_empty_stored_profile_is_baseline_not_additive_drift() -> None:
    old = _profiling()
    new = _profiling(
        _col("id"),
        _col("date", data_type="date"),
        _col("sessions"),
    )

    report = classify_drift(old, new)

    assert report == DriftReport(additive=[], modifying=[], destructive=[])


def test_public_drift_hides_a_summary_that_is_the_current_schema() -> None:
    from backend.drift.classifier import public_drift_report

    report = DriftReport(
        additive=["id", "date", "sessions"],
        modifying=[],
        destructive=[],
    )

    assert public_drift_report(
        report, current_column_names=["id", "date", "sessions"]
    ) == DriftReport(additive=[], modifying=[], destructive=[])
    assert public_drift_report(
        report, current_column_names=["id", "date"]
    ) == report
    assert public_drift_report(
        DriftReport(additive=["email"], modifying=[], destructive=[]),
        current_column_names=["id", "email"],
    ) == DriftReport(additive=["email"], modifying=[], destructive=[])
