from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from backend.reports.reading_result import public_reading_label, with_reading_result
from backend.shared.jsonable import json_safe_rows

WRITTEN = datetime(2026, 8, 19, tzinfo=UTC)
LATER = WRITTEN + timedelta(days=1)
SCOPE: dict[str, object] = {"written_at": WRITTEN.isoformat(), "breakdown": "squad"}


def test_result_follows_values_across_storage_and_back_to_the_original() -> None:
    rows: list[dict[str, object]] = [
        {"n": Decimal("3.14"), "day": date(2026, 8, 1)},
        {"n": None, "day": date(2026, 8, 2)},
    ]
    label = with_reading_result(SCOPE, rows)
    stored = json_safe_rows(rows)
    stored[0] = dict(reversed(list(stored[0].items())))
    assert public_reading_label(label, stored, refreshed_at=LATER) == SCOPE
    cases: list[list[dict[str, object]]] = [
        [],
        stored[::-1],
        stored[:1],
        [*stored, *stored],
        [{"n": 0}],
    ]
    for different in cases:
        assert public_reading_label(label, different, refreshed_at=LATER) == {
            **SCOPE,
            "result_status": "changed",
        }
    assert public_reading_label(label, rows, refreshed_at=None, live=True) == SCOPE
    assert public_reading_label(label, None, refreshed_at=None) == SCOPE
    assert "result_sha256_v1" in label and "result_sha256_v1" not in SCOPE


def test_legacy_labels_only_say_what_the_timestamps_establish() -> None:
    earlier = {**SCOPE, "result_status": "unverified"}
    assert public_reading_label(SCOPE, [], refreshed_at=WRITTEN) == SCOPE
    assert public_reading_label(SCOPE, [], refreshed_at=LATER) == earlier
    assert public_reading_label(SCOPE, [], refreshed_at=None, live=True) == earlier
    assert public_reading_label(None, [], refreshed_at=LATER) is None
    file = {**SCOPE, "file_snapshot": True}
    assert public_reading_label(file, [], refreshed_at=LATER) == file
    for malformed in ("bad date", "2026-08-01"):
        scope: dict[str, object] = {"written_at": malformed}
        assert public_reading_label(scope, [], refreshed_at=LATER) == {
            **scope,
            "result_status": "unverified",
        }
