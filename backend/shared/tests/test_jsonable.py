from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal

from backend.shared.jsonable import json_safe, json_safe_rows

# ---------------------------------------------------------------------------
# json_safe
# ---------------------------------------------------------------------------


def test_json_safe_decimal_becomes_serializable() -> None:
    result = json_safe(Decimal("1234.56"))
    json.dumps(result)  # must not raise


def test_json_safe_datetime_becomes_serializable() -> None:
    result = json_safe(datetime(2024, 1, 15, 12, 0, 0, tzinfo=UTC))
    json.dumps(result)  # must not raise


def test_json_safe_plain_dict_is_unchanged() -> None:
    value = {"key": "value", "count": 42}
    assert json_safe(value) == value


def test_json_safe_nested_decimal_and_datetime() -> None:
    value = {
        "revenue": Decimal("9999.99"),
        "ordered_at": datetime(2024, 3, 1, tzinfo=UTC),
        "label": "Q1",
    }
    result = json_safe(value)
    json.dumps(result)  # must not raise
    assert isinstance(result, dict)
    assert result["label"] == "Q1"


# ---------------------------------------------------------------------------
# json_safe_rows
# ---------------------------------------------------------------------------


def test_json_safe_rows_coerces_list_of_dicts() -> None:
    rows = [
        {"revenue": Decimal("1234.56"), "ordered_at": datetime(2024, 1, 1, tzinfo=UTC)},
        {"revenue": Decimal("999.00"), "ordered_at": datetime(2024, 2, 1, tzinfo=UTC)},
    ]
    result = json_safe_rows(rows)
    json.dumps(result)  # must not raise
    assert len(result) == 2
    # coerced, not original Decimal
    assert result[0]["revenue"] is not rows[0]["revenue"]


def test_json_safe_rows_empty_list() -> None:
    assert json_safe_rows([]) == []
