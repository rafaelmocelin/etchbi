"""Remember the result a Reading describes without copying it into the label."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from datetime import datetime

_ROWS = "result_sha256_v1"
type Rows = Sequence[Mapping[str, object]]


def _digest(rows: Rows) -> str:
    # Same conversions as json_safe_rows. JSONB can reorder keys, but a
    # ranking's row order is significant to the author of the Reading.
    encoded = json.dumps(rows, default=str, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def with_reading_result(
    label: dict[str, object], rows: Rows | None
) -> dict[str, object]:
    """Call only when writing the Reading, never when refreshing its data."""
    return {**label, _ROWS: _digest(rows)} if rows is not None else label


def public_reading_label(
    label: Mapping[str, object] | None,
    rows: Rows | None,
    *,
    refreshed_at: datetime | None,
    live: bool = False,
) -> dict[str, object] | None:
    """Expose provenance, never the result digest or a judgment of the prose."""
    if label is None:
        return None
    scope = dict(label)
    original = scope.pop(_ROWS, None)
    if rows is None or scope.get("file_snapshot"):
        return scope
    if original is not None:
        if original != _digest(rows):
            scope["result_status"] = "changed"
        return scope

    # Older Readings only have a timestamp. Another read may have returned
    # exactly the same data, so avoid claiming it definitely changed.
    written = scope.get("written_at")
    if isinstance(written, str):
        try:
            if live or (
                refreshed_at and refreshed_at > datetime.fromisoformat(written)
            ):
                scope["result_status"] = "unverified"
        except (ValueError, TypeError):
            scope["result_status"] = "unverified"
    return scope
