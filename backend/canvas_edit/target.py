"""Deterministic artifact targeting for conversational report edits.

Precedence (do not reorder — UX §6.4; approved target flow in
`tasks/conversational-canvas-completion-plan.md` §P3/§3). Each step's
``reason`` code is stable and read by `apply.py` and telemetry:

1. ``explicit_ref`` that is a known tile id        -> "explicit_ref"
2. ``explicit_ref`` that isn't a raw id, resolved  -> a `_unique_name_match` reason
   by name (an ``@ref`` or free text the caller       (below), else "unknown_ref"
   already knows is an explicit reference)
3. ``selected_tile_id``                            -> "selected_tile"
4. an ``@ref`` found inside ``query``              -> a `_unique_name_match` reason
5. a unique title/metric/label match in ``query``  -> a `_unique_name_match` reason
6. the sole "recent" artifact                      -> "recent_artifact"
7. more than one "recent" artifact                 -> ambiguous, "multiple_recent"
8. the sole remaining artifact                     -> "sole_artifact"
9. more than one remaining artifact                -> ambiguous, "multiple_candidates"
10. nothing left to offer                          -> none, "no_artifacts"

`_unique_name_match` itself reports one of: "unique_match" (resolved),
"multiple_matches" (ambiguous), "no_match" or "empty_query" (none).

Steps 4-9 are computed over the *compatible* subset of ``artifacts`` when a
``compatible_with`` predicate is supplied. With no predicate this subset is
``artifacts`` itself, so passing nothing reproduces the exact behaviour from
before ``compatible_with`` existed. Steps 1-3 — an explicit reference or a
selected tile — are never compatibility-filtered: a user who clicked or
named one specific thing meant that thing. If it turns out to be
incompatible with the requested edit, that is the caller's finding to
report; the resolver never silently retargets onto something else instead.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal

__all__ = [
    "ArtifactCandidate",
    "TargetResolution",
    "resolve_target",
]


@dataclass(frozen=True, slots=True)
class ArtifactCandidate:
    tile_id: str
    title: str
    metrics: tuple[str, ...] = ()
    labels: tuple[str, ...] = ()
    widget_type: str = ""
    recent: bool = False


@dataclass(frozen=True, slots=True)
class TargetResolution:
    status: Literal["resolved", "ambiguous", "none"]
    tile_id: str | None
    reason: str
    candidates: tuple[str, ...] = ()


_AT_REF = re.compile(r"@([A-Za-z0-9][\w-]{0,80})")


def resolve_target(
    *,
    explicit_ref: str | None = None,
    selected_tile_id: str | None = None,
    query: str = "",
    artifacts: Sequence[ArtifactCandidate] = (),
    compatible_with: Callable[[ArtifactCandidate], bool] | None = None,
) -> TargetResolution:
    """Return at most one tile, or ask when more than one remains plausible.

    ``compatible_with``, when given, is a predicate over ``ArtifactCandidate``
    that the caller uses to express things like "only tiles that are real
    pins, not decorations" (``lambda c: c.widget_type != "section_heading"``)
    or "only tiles whose widget can become a bar chart". It narrows the pool
    considered by the name-match, recent-artifact and sole-artifact steps
    only — never the explicit-reference or selected-tile steps. See the
    module docstring for the full precedence and reason codes.
    """
    by_id = {item.tile_id: item for item in artifacts}

    clicked = (explicit_ref or "").strip()
    if clicked:
        if clicked in by_id:
            return TargetResolution("resolved", clicked, "explicit_ref", (clicked,))
        at_match = _AT_REF.search(clicked)
        token = at_match.group(1) if at_match else clicked.lstrip("@")
        named = _unique_name_match(token, artifacts)
        if named.status != "none":
            return named
        return TargetResolution("none", None, "unknown_ref")

    if selected_tile_id and selected_tile_id in by_id:
        return TargetResolution(
            "resolved", selected_tile_id, "selected_tile", (selected_tile_id,)
        )

    # Compatibility only gates what happens from here on: the model/user
    # named nothing explicit yet, so a match found here may legitimately be
    # skipped in favour of the next step rather than resolved.
    pool = (
        artifacts
        if compatible_with is None
        else tuple(item for item in artifacts if compatible_with(item))
    )

    at_in_query = _AT_REF.search(query)
    if at_match := at_in_query:
        named = _unique_name_match(at_match.group(1), pool)
        if named.status != "none":
            return named

    named = _unique_name_match(query, pool)
    if named.status != "none":
        return named

    recent = [item for item in pool if item.recent]
    if len(recent) == 1:
        only = recent[0]
        return TargetResolution(
            "resolved", only.tile_id, "recent_artifact", (only.tile_id,)
        )
    if len(recent) > 1:
        ids = tuple(item.tile_id for item in recent)
        return TargetResolution("ambiguous", None, "multiple_recent", ids)
    if len(pool) == 1:
        only = pool[0]
        return TargetResolution(
            "resolved", only.tile_id, "sole_artifact", (only.tile_id,)
        )
    if pool:
        return TargetResolution(
            "ambiguous",
            None,
            "multiple_candidates",
            tuple(item.tile_id for item in pool),
        )
    return TargetResolution("none", None, "no_artifacts")


def _unique_name_match(
    needle: str, artifacts: Sequence[ArtifactCandidate]
) -> TargetResolution:
    text = needle.strip().lower()
    if not text:
        return TargetResolution("none", None, "empty_query")
    hits: list[str] = []
    for item in artifacts:
        haystacks = (
            item.title.lower(),
            item.tile_id.lower(),
            *(metric.lower() for metric in item.metrics),
            *(label.lower() for label in item.labels),
        )
        # Both directions. Matching only "query inside title" resolved a bare
        # "Order Count" but never "rename the Order Count tile to X" — the
        # sentence is longer than the title, so a tile named *within* a request
        # was invisible and the edit fell through to the whole report. The
        # reverse test needs a floor: a one- or two-character name would match
        # almost any sentence by accident.
        if any(
            text == value or text in value or (len(value) >= 3 and value in text)
            for value in haystacks
        ):
            hits.append(item.tile_id)
    if len(hits) == 1:
        return TargetResolution("resolved", hits[0], "unique_match", (hits[0],))
    if len(hits) > 1:
        return TargetResolution("ambiguous", None, "multiple_matches", tuple(hits))
    return TargetResolution("none", None, "no_match")
