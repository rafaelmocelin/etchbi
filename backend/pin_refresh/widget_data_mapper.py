"""Re-project a pinned widget over fresh results.

Everything this module used to do — decide which column was the KPI, which was
the x axis, which numeric column a series meant — now lives in
`backend.widgets.projection.project`, which reads the keys the spec declares
and nothing else. What is left here is the one thing that is genuinely about
*pins* rather than about widgets: a pin may have been frozen as two statements,
a primary and a comparison, and its baseline then lives in the second result.

Kept as a named seam because five stages call it (build paint, persist,
refresh, tile-data/filter, compare) and they all mean "rebuild this pin from
these rows".
"""

from __future__ import annotations

from backend.widgets.projection import project

type Row = dict[str, object]

PRIMARY_STATEMENT = "primary"
COMPARISON_STATEMENT = "comparison"


def remap_widget(spec: dict[str, object], rows: list[Row]) -> dict[str, object]:
    """Re-project a widget over one result set — the single-statement pin."""
    return project(spec, rows)


def remap_widget_bundle(
    spec: dict[str, object],
    rows_by_statement: dict[str, list[Row]],
) -> dict[str, object]:
    """Re-project a widget over the results of every statement in its recipe.

    A two-statement pin runs its comparison period as its own query, so the
    baseline lives in that result rather than beside the value. The keys still
    say which columns to read; only *which result* to read the baseline from
    differs, and that is the one thing this function tells the projection.
    """
    return project(
        spec,
        rows_by_statement.get(PRIMARY_STATEMENT, []),
        comparison_rows=rows_by_statement.get(COMPARISON_STATEMENT),
    )
