"""Tile-local vs report-global filter scope (UX §6.5)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

__all__ = [
    "FilterScopeDecision",
    "TileColumns",
    "incompatible_tiles",
    "resolve_filter_scope",
]


@dataclass(frozen=True, slots=True)
class TileColumns:
    tile_id: str
    title: str
    columns: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class FilterScopeDecision:
    status: Literal["tile", "report", "clarify"]
    reason: str
    column: str


def resolve_filter_scope(
    *,
    column: str,
    utterance: str = "",
    explicit_scope: Literal["tile", "report"] | None = None,
    existing_global_columns: Sequence[str] = (),
) -> FilterScopeDecision:
    """Decide whether a filter change is tile-local or report-global.

    A compatible existing global control stays global. Unclear scope is
    clarified rather than guessed — `explicit_scope` is how the caller says
    which it is, and the model supplies it as a tool argument.
    """
    if explicit_scope == "tile":
        return FilterScopeDecision("tile", "explicit_tile", column)
    if explicit_scope == "report":
        return FilterScopeDecision("report", "explicit_report", column)
    if column in existing_global_columns:
        return FilterScopeDecision("report", "existing_global", column)

    # Scope arrives as a typed argument or not at all. Reading it out of the
    # sentence needed two phrase lists ("this tile" / "the whole report"), and
    # anything phrased outside them — "just here", "everywhere" — fell through
    # to a clarifying question the user had already answered.
    del utterance
    return FilterScopeDecision("clarify", "unclear_scope", column)


def incompatible_tiles(
    column: str,
    tiles: Sequence[TileColumns],
) -> tuple[TileColumns, ...]:
    """Tiles whose result has no column the control can apply to."""
    needle = column.lower()
    return tuple(
        tile for tile in tiles if needle not in {name.lower() for name in tile.columns}
    )
