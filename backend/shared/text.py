"""Pure copy helpers for user-visible strings.

Anything that reaches a user's screen agrees in number: "1 tile", "2 tiles" —
never "2 tile(s)". Machine shorthand in shipped copy is a product defect, so
counted nouns go through here rather than through inline ternaries scattered
across the API and agent layers.
"""

from __future__ import annotations

import json
from collections.abc import Sequence

__all__ = ["category_label", "count_noun", "join_names", "plural"]


def category_label(value: str | None) -> str:
    """Keep text distinct from missing data and the labels for empty cells."""
    if value is None:
        return "Missing"
    if value == "":
        return "Empty text"
    if (
        value in {"Missing", "Empty text", "(All)"}
        or value.startswith('"')
        or value.strip() != value
    ):
        return json.dumps(value, ensure_ascii=False)
    return value


def join_names(names: Sequence[str]) -> str:
    """Join names the way a sentence does — "A", "A and B", "A, B and C".

    Copy that lists things reads them out; a bare ``", ".join`` produces "Signups,
    FTDs" in the middle of a sentence, which parses as a truncated list rather
    than a complete one.
    """

    kept = [name for name in names if name]
    if not kept:
        return ""
    if len(kept) == 1:
        return kept[0]
    return f"{', '.join(kept[:-1])} and {kept[-1]}"


def plural(noun: str, count: int) -> str:
    """Return ``noun`` in the form that agrees with ``count``, without the number.

    Regular ``-s`` pluralisation only; irregular nouns pass their own plural
    through :func:`count_noun`'s caller rather than growing a dictionary here.
    """

    return noun if count == 1 else f"{noun}s"


def count_noun(count: int, noun: str) -> str:
    """Return ``count`` and ``noun`` agreeing in number — ``"1 tile"``/``"2 tiles"``."""

    return f"{count} {plural(noun, count)}"
