"""Where an answer's visuals sit in its markdown (`[[visual:<id>]]`).

The model writes a marker alone on its own line wherever a visual goes. A marker
inside a line of text is not a placement. The frontend parses the same marker
(`frontend/src/lib/answerParts.ts`); keep the two in step.

Pure: no I/O.
"""

from __future__ import annotations

import re
from typing import Literal

__all__ = ["PLACEMENT", "placed_ids", "split_placements", "strip_placements"]

#: `[[visual:<id>]]` alone on its line.
PLACEMENT = re.compile(r"^[ \t]*\[\[visual:([^\]\s]+)\]\][ \t]*$", re.MULTILINE)

_BLANK_RUN = re.compile(r"\n{3,}")


def split_placements(markdown: str) -> list[tuple[Literal["md", "visual"], str]]:
    """The markdown as `("md", text)` and `("visual", id)` parts, in order.

    Text parts are stripped and empty ones dropped.
    """
    parts: list[tuple[Literal["md", "visual"], str]] = []
    cursor = 0
    for match in PLACEMENT.finditer(markdown):
        text = markdown[cursor : match.start()].strip()
        if text:
            parts.append(("md", text))
        parts.append(("visual", match.group(1)))
        cursor = match.end()
    tail = markdown[cursor:].strip()
    if tail:
        parts.append(("md", tail))
    return parts


def placed_ids(markdown: str) -> list[str]:
    """The ids placed in the markdown, in order, duplicates kept."""
    return [match.group(1) for match in PLACEMENT.finditer(markdown)]


def strip_placements(markdown: str) -> str:
    """The markdown without its marker lines, blank runs collapsed and trimmed."""
    without = PLACEMENT.sub("", markdown)
    return _BLANK_RUN.sub("\n\n", without).strip()
