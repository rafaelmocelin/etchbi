from __future__ import annotations

from decimal import Decimal

from backend.evaluation.arms.matching import match_result
from backend.evaluation.arms.schema import AcceptedReference


def test_matching_single_row_kpi() -> None:
    ref = AcceptedReference(
        label="kpi_signups_ftds",
        reference_sql="SELECT sum(signups), sum(ftd)",
        rows=[{"signups": 1000, "ftds": 250}],
        key_column=None,
        value_columns=["signups", "ftds"],
    )

    # Exact matches with different column names (aliases)
    observed = [{"total_signups": 1000, "total_ftds": 250}]
    outcome = match_result(observed, ref)
    assert outcome.passed

    # Unmatched column value
    observed_wrong = [{"total_signups": 1000, "total_ftds": 999}]
    outcome_wrong = match_result(observed_wrong, ref)
    assert not outcome_wrong.passed


def test_matching_refuses_duplicate_column_mapping() -> None:
    # If two ref columns expect 1000, but observed only has one column with 1000
    ref = AcceptedReference(
        label="two_cols",
        reference_sql="SELECT a, b",
        rows=[{"val_a": 1000, "val_b": 1000}],
        key_column=None,
        value_columns=["val_a", "val_b"],
    )
    observed = [{"single_val": 1000, "other": 500}]
    outcome = match_result(observed, ref)
    assert not outcome.passed

    # If observed has two distinct columns each having 1000, it passes
    observed_two = [{"val1": 1000, "val2": 1000}]
    outcome_two = match_result(observed_two, ref)
    assert outcome_two.passed


def test_matching_keyed_with_aliases() -> None:
    ref = AcceptedReference(
        label="by_squad",
        reference_sql="SELECT squad, sum(signups), sum(ftds)",
        rows=[
            {"squad": "Alpha", "signups": 500, "ftds": 100},
            {"squad": "Beta", "signups": 600, "ftds": 150},
        ],
        key_column="squad",
        value_columns=["signups", "ftds"],
    )

    # Observed uses different column names (squad_name, sign_ups, first_time_deposits)
    observed = [
        {"squad_name": "alpha", "sign_ups": 500, "first_time_deposits": 100},
        {"squad_name": "beta", "sign_ups": 600, "first_time_deposits": 150},
    ]
    outcome = match_result(observed, ref)
    assert outcome.passed


def test_matching_ratio_x100() -> None:
    ref = AcceptedReference(
        label="s2d_ratio",
        reference_sql="SELECT squad, s2d",
        rows=[
            {"squad": "Alpha", "s2d": 0.20},
            {"squad": "Beta", "s2d": 0.25},
        ],
        key_column="squad",
        value_columns=["s2d"],
        ratio_columns=["s2d"],
    )

    # Observed returns 20.0 and 25.0 (percentage format)
    observed = [
        {"squad": "Alpha", "conv_rate": 20.0},
        {"squad": "Beta", "conv_rate": 25.0},
    ]
    outcome = match_result(observed, ref)
    assert outcome.passed


def test_matching_month_key_normalization() -> None:
    ref = AcceptedReference(
        label="revenue_trend",
        reference_sql="SELECT month, rev",
        rows=[
            {"month": "2026-07", "revenue": 100000.0},
            {"month": "2026-08", "revenue": 120000.0},
        ],
        key_column="month",
        value_columns=["revenue"],
    )

    # Observed has date strings "2026-07-01", "2026-08-01"
    observed_dates = [
        {"period": "2026-07-01", "amount": 100000.0},
        {"period": "2026-08-01", "amount": 120000.0},
    ]
    assert match_result(observed_dates, ref).passed

    # Observed has month names "Jul 2026", "August 2026"
    observed_names = [
        {"period": "Jul 2026", "amount": Decimal("100000.00")},
        {"period": "August 2026", "amount": Decimal("120000.00")},
    ]
    assert match_result(observed_names, ref).passed


def test_matching_missing_key_fails() -> None:
    ref = AcceptedReference(
        label="missing_key_check",
        reference_sql="SELECT squad, ftds",
        rows=[
            {"squad": "Alpha", "ftds": 100},
            {"squad": "Beta", "ftds": 150},
        ],
        key_column="squad",
        value_columns=["ftds"],
    )

    # Missing Beta
    observed = [
        {"squad": "Alpha", "ftds": 100},
        {"squad": "Gamma", "ftds": 200},
    ]
    outcome = match_result(observed, ref)
    assert not outcome.passed
    assert "no column holds the keys" in outcome.evidence[0]


def test_matching_ordered_check() -> None:
    ref = AcceptedReference(
        label="ordered_check",
        reference_sql="SELECT squad, ftds ORDER BY ftds DESC",
        rows=[
            {"squad": "Beta", "ftds": 150},
            {"squad": "Alpha", "ftds": 100},
        ],
        key_column="squad",
        value_columns=["ftds"],
        ordered=True,
    )

    # Reversed order
    observed_reversed = [
        {"squad": "Alpha", "ftds": 100},
        {"squad": "Beta", "ftds": 150},
    ]
    assert not match_result(observed_reversed, ref).passed

    # Correct order
    observed_correct = [
        {"squad": "Beta", "ftds": 150},
        {"squad": "Alpha", "ftds": 100},
    ]
    assert match_result(observed_correct, ref).passed


def _squad_ref() -> AcceptedReference:
    return AcceptedReference(
        label="by_squad",
        reference_sql="SELECT squad, sum(signups), sum(ftd) GROUP BY squad",
        rows=[
            {"squad": "North", "signups": 40, "ftd": 20},
            {"squad": "South", "signups": 60, "ftd": 30},
        ],
        key_column="squad",
        value_columns=["signups", "ftd"],
        exact_keys=True,
    )


def test_exact_keys_accept_a_total_row() -> None:
    """A total row the instructions ask for is not an extra group."""
    observed = [
        {"squad": "Total", "signups": 100, "ftds": 50},
        {"squad": "North", "signups": 40, "ftds": 20},
        {"squad": "South", "signups": 60, "ftds": 30},
    ]
    assert match_result(observed, _squad_ref()).passed


def test_exact_keys_reject_an_extra_group_that_is_not_a_total() -> None:
    """A real extra group still fails exact keys, whatever it is called."""
    observed = [
        {"squad": "Total", "signups": 99, "ftds": 50},
        {"squad": "North", "signups": 40, "ftds": 20},
        {"squad": "South", "signups": 60, "ftds": 30},
    ]
    assert not match_result(observed, _squad_ref()).passed
