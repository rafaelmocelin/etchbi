"""Size limits shared by initial file views and saved result refreshes."""

from __future__ import annotations

import json

MAX_CACHED_ROWS = 1_000
MAX_CACHED_CELLS = 20_000
MAX_CACHED_SERIALIZED_BYTES = 1_000_000
DETAIL_ROWS = 200


class PinRefreshResultTooLargeError(ValueError):
    """The result exceeds the retained cache budget."""


def detail_limit(width: int) -> int:
    return min(DETAIL_ROWS, MAX_CACHED_CELLS // width)


def bounded_rows(
    rows: list[dict[str, object]], *, detail_preview: bool = False
) -> list[dict[str, object]]:
    """Keep whole results or fail. Only an explicit detail preview may end early.

    Count complete, compact UTF-8 JSON rows, with array brackets and commas.
    Preserve driver types for projection. The storage layer converts to JSON.
    """
    if detail_preview and rows:
        rows = rows[: detail_limit(len(rows[0]))]
    cells, size = 0, 2
    for index, row in enumerate(rows):
        cells += len(row)
        size += (1 if index else 0) + len(
            json.dumps(
                row, separators=(",", ":"), ensure_ascii=False, default=str
            ).encode()
        )
        if (
            index >= MAX_CACHED_ROWS
            or cells > MAX_CACHED_CELLS
            or size > MAX_CACHED_SERIALIZED_BYTES
        ):
            if detail_preview and index:
                return rows[:index]
            raise PinRefreshResultTooLargeError(
                "Pin refresh result exceeds the retained-cache limit "
                f"({index + 1} rows, {cells} cells, {size} bytes)."
            )
    return rows
