"""Rate evidence comes from an explicit request and the exact visible rows."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from backend.mcp_server.rates import Rate, RateUnavailable, from_report, summarize


def _request(**options: Any) -> Rate:
    return Rate(numerator="late", denominator="parcels", group_by="site", **options)


def _view(rows: list[dict[str, Any]], **changes: Any) -> dict[str, Any]:
    return {
        "visual_id": "deliveries",
        "status": "current",
        "detail_coverage": "complete",
        "rows": rows,
        "rows_truncated": False,
        "widget_spec": {
            "columns": [
                {"key": "site", "type": "string"},
                {"key": "late", "type": "number"},
                {"key": "parcels", "type": "number"},
            ]
        },
        **changes,
    }


def test_weighted_rate_groups_exactly_and_ranks_before_rounding() -> None:
    rows: list[dict[str, Any]] = [
        {"site": "A", "day": "First", "late": 1, "parcels": 2},
        {"site": "A", "day": "Next", "late": 0, "parcels": 30},
        {"site": "B", "day": "Next", "late": 2, "parcels": 64},
        {"site": "C", "day": "First", "late": 31_251, "parcels": 1_000_000},
    ]
    result = summarize(rows, _request(split_by="day"))
    total = result["overall"]
    assert total["numerator"] == 31_254 and total["denominator"] == 1_000_096
    assert total["highest_rate"] == ["C"]
    assert [r["percent"] for r in total["groups"]] == ["3.13%"] * 3
    first, second = result["splits"]
    assert first["split"] == "First"
    assert first["highest_numerator"] == ["C"] and first["highest_rate"] == ["A"]
    assert second["highest_rate"] == ["B"]
    assert summarize(rows[:3], _request())["overall"]["highest_rate"] == ["A", "B"]


def test_missing_and_zero_are_distinct_and_decimal_inputs_stay_precise() -> None:
    rows: list[dict[str, Any]] = [
        {"site": None, "late": 0, "parcels": 0},
        {"site": "", "late": None, "parcels": 3},
        {"site": "A ", "late": Decimal("0.2"), "parcels": "0.5"},
        {"site": "A", "late": "0.1", "parcels": 1},
    ]
    answer = from_report([_view(rows)], _request())
    scope = answer["overall"]
    assert scope["percent"] is None and scope["numerator"] is None
    assert scope["denominator"] == "4.5"
    assert scope["highest_numerator"] is None and scope["highest_rate"] is None
    assert [row["group"] for row in scope["groups"]] == [None, "", "A ", "A"]
    assert [row["percent"] for row in scope["groups"]] == [
        None,
        None,
        "40.00%",
        "10.00%",
    ]
    assert scope["groups"][0]["reason"] == "zero_denominator"
    assert scope["groups"][1]["reason"] == "missing_value"
    assert summarize(rows[2:], _request())["overall"]["numerator"] == "0.3"


@pytest.mark.parametrize(
    "changes",
    [
        {"status": "failed"},
        {"status": "superseded"},
        {"status": "unavailable"},
        {"detail_coverage": "preview"},
        {"detail_coverage": None},
        {"rows_truncated": True},
        {"rows": []},
        {"widget_spec": {"columns": [{"key": "late", "type": "string"}]}},
    ],
)
def test_only_current_complete_numeric_rows_support_a_rate(changes) -> None:
    view = _view([{"site": "C", "late": 5, "parcels": 110}]) | changes
    with pytest.raises(RateUnavailable):
        from_report([view], _request())


def test_no_ambiguous_view_implicit_columns_or_unknown_selections() -> None:
    view = _view([{"site": "A", "late": 2, "parcels": 4}])
    other = {**view, "visual_id": "other"}
    with pytest.raises(RateUnavailable):
        from_report([view, other], _request())
    result = from_report([view, other], _request(visual_id="other"))
    assert result["visual_id"] == "other"
    assert result["overall"]["percent"] == "50.00%"
    for args in [{"visual_id": "private"}, {"split_by": "site"}, {"split_by": "x"}]:
        with pytest.raises(RateUnavailable):
            from_report([view], _request(**args))


def test_large_source_totals_keep_their_digits_without_overflow() -> None:
    big = "9" * 1_000
    rows = [
        {"site": "A", "late": big, "parcels": big},
        {"site": "A", "late": "1", "parcels": "1"},
    ]
    total = summarize(rows, _request())["overall"]
    assert total["numerator"] == total["denominator"] == "1" + "0" * 1_000
    assert total["percent"] == "100.00%"
    for invalid in ["1e999999999", "NaN", True, "not a number"]:
        with pytest.raises(RateUnavailable):
            summarize([dict(rows[0], late=invalid)], _request())
