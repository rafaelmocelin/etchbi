"""Exact retained size, independent of the input row types."""

from datetime import date
from decimal import Decimal

import pytest

from backend.reports import result_cache as cache


def test_prefix_counts_escaped_bytes_and_array_overhead(monkeypatch) -> None:
    # [{"a":"é"},{"a":"\\""}] in compact UTF-8 is 23 bytes.
    rows: list[dict[str, object]] = [{"a": "é"}, {"a": '"'}]
    monkeypatch.setattr(cache, "MAX_CACHED_SERIALIZED_BYTES", 23)
    assert cache.bounded_rows(rows, detail_preview=True) == rows
    monkeypatch.setattr(cache, "MAX_CACHED_SERIALIZED_BYTES", 22)
    assert cache.bounded_rows(rows, detail_preview=True) == rows[:1]
    with pytest.raises(cache.PinRefreshResultTooLargeError):
        cache.bounded_rows(rows)
    monkeypatch.setattr(cache, "MAX_CACHED_SERIALIZED_BYTES", 11)
    with pytest.raises(cache.PinRefreshResultTooLargeError):
        cache.bounded_rows(rows, detail_preview=True)


def test_only_previews_can_end_early_and_types_are_kept() -> None:
    rows: list[dict[str, object]] = [
        {"day": date(2026, 1, 1), "ratio": Decimal("0.123456789")} for _ in range(1001)
    ]
    with pytest.raises(cache.PinRefreshResultTooLargeError):
        cache.bounded_rows(rows)
    assert cache.bounded_rows(rows[:1000]) == rows[:1000]
    assert cache.bounded_rows(rows, detail_preview=True) == rows[:200]
    assert cache.bounded_rows([], detail_preview=True) == []
