from backend.canvas_edit.target import ArtifactCandidate, resolve_target


def _tile(
    tile_id: str,
    title: str,
    *,
    metrics: tuple[str, ...] = (),
    recent: bool = False,
) -> ArtifactCandidate:
    return ArtifactCandidate(
        tile_id=tile_id,
        title=title,
        metrics=metrics,
        labels=(title,),
        recent=recent,
    )


def test_explicit_ref_wins_over_selection() -> None:
    tiles = (_tile("a", "Orders"), _tile("b", "Revenue"))
    resolved = resolve_target(
        explicit_ref="b",
        selected_tile_id="a",
        query="Orders",
        artifacts=tiles,
    )
    assert resolved.status == "resolved"
    assert resolved.tile_id == "b"
    assert resolved.reason == "explicit_ref"


def test_at_mention_in_query_resolves_unique_title() -> None:
    tiles = (_tile("a", "Orders"), _tile("b", "Revenue"))
    resolved = resolve_target(query="rename @Orders", artifacts=tiles)
    assert resolved.status == "resolved"
    assert resolved.tile_id == "a"
    assert resolved.reason == "unique_match"


def test_selected_tile_used_when_no_explicit_ref() -> None:
    tiles = (_tile("a", "Orders"), _tile("b", "Revenue"))
    resolved = resolve_target(
        selected_tile_id="b", query="make it a table", artifacts=tiles
    )
    assert resolved.tile_id == "b"
    assert resolved.reason == "selected_tile"


def test_unique_metric_match() -> None:
    tiles = (
        _tile("a", "Headline", metrics=("conversion_rate",)),
        _tile("b", "Volume", metrics=("sessions",)),
    )
    resolved = resolve_target(query="conversion_rate", artifacts=tiles)
    assert resolved.tile_id == "a"
    assert resolved.reason == "unique_match"


def test_ambiguous_title_requires_clarification() -> None:
    tiles = (_tile("a", "Orders this week"), _tile("b", "Orders last week"))
    resolved = resolve_target(query="Orders", artifacts=tiles)
    assert resolved.status == "ambiguous"
    assert resolved.tile_id is None
    assert set(resolved.candidates) == {"a", "b"}


def test_sole_recent_artifact_is_used() -> None:
    tiles = (
        _tile("a", "Orders", recent=True),
        _tile("b", "Revenue", recent=False),
    )
    resolved = resolve_target(query="change it", artifacts=tiles)
    assert resolved.tile_id == "a"
    assert resolved.reason == "recent_artifact"


def test_multiple_recent_artifacts_are_ambiguous() -> None:
    tiles = (
        _tile("a", "Orders", recent=True),
        _tile("b", "Revenue", recent=True),
    )
    resolved = resolve_target(query="change it", artifacts=tiles)
    assert resolved.status == "ambiguous"
    assert resolved.reason == "multiple_recent"


# --- compatible_with -------------------------------------------------------
#
# The approved precedence is "unique *compatible* match" and "singular recent
# *compatible* artifact" (P3 completion plan, §3). `compatible_with` narrows
# the name-match/recent/sole-artifact steps to a caller-chosen subset of
# `artifacts` — e.g. "only tiles that are real pins, not decorations", or
# "only tiles whose widget can become a bar chart" — without ever letting an
# explicit reference or a selected tile be overridden by it.


def test_incompatible_unique_match_falls_through_to_ambiguous() -> None:
    """ "a" uniquely matches the query text but is declared incompatible. That
    must not resolve to "a" — it falls through, here landing on "ambiguous"
    between the two remaining (compatible) candidates. The same request with
    the filter removed resolves cleanly, proving the filter is what changed
    the outcome."""
    tiles = (_tile("a", "Revenue"), _tile("b", "Orders"), _tile("c", "Sessions"))

    without_filter = resolve_target(query="Revenue", artifacts=tiles)
    assert without_filter.status == "resolved"
    assert without_filter.tile_id == "a"
    assert without_filter.reason == "unique_match"

    with_filter = resolve_target(
        query="Revenue",
        artifacts=tiles,
        compatible_with=lambda item: item.tile_id != "a",
    )
    assert with_filter.status == "ambiguous"
    assert with_filter.reason == "multiple_candidates"
    assert set(with_filter.candidates) == {"b", "c"}


def test_explicit_ref_is_returned_even_when_incompatible() -> None:
    """The caller decides what to do with an incompatible explicit reference
    — the resolver must not silently pick something else instead."""
    tiles = (_tile("a", "Orders"),)
    resolved = resolve_target(
        explicit_ref="a", artifacts=tiles, compatible_with=lambda _: False
    )
    assert resolved.status == "resolved"
    assert resolved.tile_id == "a"
    assert resolved.reason == "explicit_ref"


def test_selected_tile_is_returned_even_when_incompatible() -> None:
    tiles = (_tile("a", "Orders"),)
    resolved = resolve_target(
        selected_tile_id="a",
        query="make it a table",
        artifacts=tiles,
        compatible_with=lambda _: False,
    )
    assert resolved.status == "resolved"
    assert resolved.tile_id == "a"
    assert resolved.reason == "selected_tile"


def test_recent_artifact_fallback_respects_compatibility() -> None:
    """Without a filter, two recent tiles are ambiguous. Filtering out the
    incompatible one leaves a single recent, compatible artifact."""
    tiles = (
        _tile("a", "Orders", recent=True),
        _tile("b", "Revenue", recent=True),
    )

    without_filter = resolve_target(query="change it", artifacts=tiles)
    assert without_filter.status == "ambiguous"
    assert without_filter.reason == "multiple_recent"

    with_filter = resolve_target(
        query="change it",
        artifacts=tiles,
        compatible_with=lambda item: item.tile_id != "a",
    )
    assert with_filter.status == "resolved"
    assert with_filter.tile_id == "b"
    assert with_filter.reason == "recent_artifact"


def test_sole_artifact_fallback_respects_compatibility() -> None:
    """Without a filter the single artifact resolves. Filtering it out as
    incompatible leaves nothing to offer."""
    tiles = (_tile("a", "Orders"),)

    without_filter = resolve_target(query="change it", artifacts=tiles)
    assert without_filter.status == "resolved"
    assert without_filter.tile_id == "a"
    assert without_filter.reason == "sole_artifact"

    with_filter = resolve_target(
        query="change it", artifacts=tiles, compatible_with=lambda _: False
    )
    assert with_filter.status == "none"
    assert with_filter.tile_id is None
    assert with_filter.reason == "no_artifacts"


def test_no_filter_matches_prior_behaviour_exactly() -> None:
    """`compatible_with=None` (the default) must reproduce today's resolution
    for a case that exercises every compatibility-gated step."""
    tiles = (
        _tile("a", "Orders", recent=True),
        _tile("b", "Revenue", recent=True),
    )
    resolved = resolve_target(query="change it", artifacts=tiles)
    assert resolved == resolve_target(
        query="change it", artifacts=tiles, compatible_with=None
    )
