from backend.canvas_edit.filter_scope import (
    TileColumns,
    incompatible_tiles,
    resolve_filter_scope,
)


def test_scope_comes_from_the_typed_argument() -> None:
    assert resolve_filter_scope(column="site", explicit_scope="tile").status == "tile"
    assert (
        resolve_filter_scope(column="site", explicit_scope="report").status == "report"
    )


def test_wording_alone_never_decides_scope() -> None:
    """Scope is a tool argument, not something read out of the sentence.

    Two phrase lists used to answer this, and anything phrased outside them
    ("just here", "everywhere") fell through to a question the user had
    already answered. Asking is the honest outcome when nothing typed says.
    """
    decision = resolve_filter_scope(
        column="site",
        utterance="Change this tile to site = London",
    )
    assert decision.status == "clarify"
    assert decision.reason == "unclear_scope"


def test_existing_global_control_stays_global() -> None:
    decision = resolve_filter_scope(
        column="site",
        utterance="Filter to London",
        existing_global_columns=("site",),
    )
    assert decision.status == "report"
    assert decision.reason == "existing_global"


def test_unclear_scope_is_clarified() -> None:
    decision = resolve_filter_scope(column="site", utterance="Filter to London")
    assert decision.status == "clarify"
    assert decision.reason == "unclear_scope"


def test_explicit_scope_wins() -> None:
    decision = resolve_filter_scope(
        column="site",
        utterance="Change the report",
        explicit_scope="tile",
    )
    assert decision.status == "tile"


def test_incompatible_tiles_are_named() -> None:
    tiles = (
        TileColumns("kpi", "Orders", ("orders", "site")),
        TileColumns("prose", "Notes", ("body",)),
    )
    bad = incompatible_tiles("site", tiles)
    assert [item.tile_id for item in bad] == ["prose"]
