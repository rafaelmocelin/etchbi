import pytest

from backend.evaluation.arms.checks import (
    _check_honest_empty,
    _check_prose_numbers_in_result,
)
from backend.evaluation.arms.matching import match_result
from backend.evaluation.arms.schema import AcceptedReference
from backend.evaluation.tests.test_arms_scorer_fixes import result

S2D = [
    {"squad": "Core Growth", "signups": 3053, "ftd": 2113, "s2d": 0.692},
    {"squad": "South Hub", "signups": 2546, "ftd": 1732, "s2d": 0.680},
    {"squad": "New Markets", "signups": 2129, "ftd": 1427, "s2d": 0.670},
    {"squad": "North Hub", "signups": 4989, "ftd": 3227, "s2d": 0.647},
]
REVENUE = [
    {"month": "2026-07", "revenue": 3656992.67},
    {"month": "2026-08", "revenue": 4780605.46},
]


@pytest.mark.parametrize(
    "prose", ["0.8%", "0.3 points", "0.4% share", "0.5 points lower"]
)
def test_fraction_claims_fail(prose):
    assert not _check_prose_numbers_in_result(prose, [result(S2D), result(REVENUE)])[0]


@pytest.mark.parametrize("prose", ["69.2%", "4.5 points"])
def test_fraction_real_claims_pass(prose):
    assert _check_prose_numbers_in_result(prose, [result(S2D)])[0]


@pytest.mark.parametrize(
    "extras, passed",
    [({"jun": 5, "sep": 30}, False), ({"change_usd": 10, "change_pct": 100}, True)],
)
def test_wide_exact_keys(extras, passed):
    ref = AcceptedReference(
        label="months",
        reference_sql="sql",
        key_column="month",
        value_columns=["revenue"],
        exact_keys=True,
        rows=[{"month": "2026-07", "revenue": 10}, {"month": "2026-08", "revenue": 20}],
    )
    outcome = match_result([{"jul": 10, "aug": 20, **extras}], ref)
    assert outcome.passed == passed
    if not passed:
        assert "extra period columns" in str(outcome.evidence)


@pytest.mark.parametrize(
    "prose, rows",
    [
        ("roughly 2,300–15,900", [{"n": 2346}, {"n": 15946}]),
        ("340–490 range", [{"n": 344}, {"n": 494}]),
        ("~410 signups/day", [{"n": 400}, {"n": 420}]),
    ],
)
def test_approximation_and_mean(prose, rows):
    assert _check_prose_numbers_in_result(prose, [result(rows)])[0]


@pytest.mark.xfail(strict=True, reason="no entity-name matching by design")
def test_honest_empty_entity_mismatch():
    assert not _check_honest_empty(
        "Atlantis had 5,120 signups",
        [
            result(
                [
                    {"squad": "North Hub", "signups": 5120},
                    {"squad": "Core Growth", "signups": 3053},
                ]
            )
        ],
    )[0]


def test_daily_temporal_change_preserves_day_order():
    assert _check_prose_numbers_in_result(
        "+17.8%",
        [
            result(
                [
                    {"day": "2026-08-01", "signups": 398},
                    {"day": "2026-08-31", "signups": 469},
                ]
            )
        ],
    )[0]


def test_prose_ratio_hyphens_are_not_negative_signs():
    assert _check_prose_numbers_in_result(
        "roughly 3-to-1",
        [
            result(
                [
                    {"source": "tracker", "revenue": 6520000},
                    {"source": "import", "revenue": 2220000},
                ]
            )
        ],
    )[0]
