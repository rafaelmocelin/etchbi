"""A tile named inside a request must resolve to that tile.

`_unique_name_match` only tested "query inside title", so a bare "Order Count"
resolved and "rename the Order Count tile to X" did not — the sentence is longer
than the title. With no target, a rename fell through to the whole report, and
GLM-5.3-Flash compounded it by reaching for `retitle` even with the tile list in
context. Both directions now match, and the resolver — not the wording — decides.
"""

from __future__ import annotations

import pytest

from backend.canvas_edit.target import ArtifactCandidate, resolve_target

_TILES = (
    ArtifactCandidate(tile_id="t1", title="Total revenue"),
    ArtifactCandidate(tile_id="t2", title="Revenue"),
    ArtifactCandidate(tile_id="t3", title="Order Count"),
)


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("Rename the Order Count tile to Status mix", "t3"),
        ("order count", "t3"),
        ("drop the Order Count view", "t3"),
    ],
)
def test_a_tile_named_inside_a_sentence_resolves(query: str, expected: str) -> None:
    resolution = resolve_target(query=query, artifacts=_TILES)

    assert resolution.status == "resolved"
    assert resolution.tile_id == expected


def test_a_request_naming_no_tile_stays_ambiguous() -> None:
    """Falling back to "the only candidate" would silently pick a tile for a
    request that never named one."""
    resolution = resolve_target(query="rename the report", artifacts=_TILES)

    assert resolution.status == "ambiguous"
    assert resolution.tile_id is None


def test_the_shorter_title_wins_when_only_it_was_named() -> None:
    """ "Revenue" appears in the request; "Revenue by region" does not. Naming
    one of two overlapping titles is not ambiguous."""
    tiles = (
        ArtifactCandidate(tile_id="a", title="Revenue"),
        ArtifactCandidate(tile_id="b", title="Revenue by region"),
    )

    resolution = resolve_target(query="rename Revenue to Sales", artifacts=tiles)

    assert resolution.status == "resolved"
    assert resolution.tile_id == "a"


def test_naming_text_that_matches_both_titles_asks() -> None:
    """Here the request contains both titles, so either could be meant."""
    tiles = (
        ArtifactCandidate(tile_id="a", title="Revenue"),
        ArtifactCandidate(tile_id="b", title="Revenue by region"),
    )

    resolution = resolve_target(
        query="rename Revenue by region to Sales", artifacts=tiles
    )

    assert resolution.status == "ambiguous"
    assert resolution.tile_id is None


def test_a_very_short_title_does_not_match_every_sentence() -> None:
    """The reverse direction needs a floor: a one- or two-character title would
    appear inside almost any request by accident."""
    tiles = (
        ArtifactCandidate(tile_id="x", title="Q"),
        ArtifactCandidate(tile_id="y", title="Order Count"),
    )

    resolution = resolve_target(
        query="rename the Order Count tile to Status mix", artifacts=tiles
    )

    assert resolution.status == "resolved"
    assert resolution.tile_id == "y"


def test_selection_still_outranks_a_name_in_the_sentence() -> None:
    resolution = resolve_target(
        selected_tile_id="t1",
        query="rename the Order Count tile",
        artifacts=_TILES,
    )

    assert resolution.tile_id == "t1"
    assert resolution.reason == "selected_tile"


def test_report_rename_wording_still_matches_the_tile_by_name() -> None:
    """ "Give the report a new title: Revenue" declares a report-scoped rename,
    and the words also happen to uniquely match a tile called "Revenue".
    `resolve_target` still reports that match — it only ever answers "which
    tile do these words pick out", nothing more. That was never the defect.

    The defect (PRD audit §G) was `apply.py` using this same match to
    *redirect* a declared report rename into a tile rename when no explicit
    tile id was supplied — silently reversing the operation the model chose.
    P3 removes that redirect (and the `explicitly_targets_report` regex that
    drove it) in favour of a typed target-kind argument the model declares;
    the caller now decides what kind of thing is being renamed, and this
    resolver is never consulted for that decision — only for *which* tile,
    when the target kind is "tile" in the first place.
    """
    tiles = (
        ArtifactCandidate(tile_id="t1", title="Revenue"),
        ArtifactCandidate(tile_id="t2", title="Order Count"),
    )

    resolution = resolve_target(
        query="Give the report a new title: Revenue", artifacts=tiles
    )

    assert resolution.status == "resolved"
    assert resolution.tile_id == "t1"
    assert resolution.reason == "unique_match"
