"""Re-anchor a Pin's relative time window to the data instead of the clock.

An agent asked for "the last 30 days" writes
``WHERE date >= CURRENT_DATE - INTERVAL '30 days'``. That is correct on the day
it is written and quietly wrong forever after: a Pin re-executes it months
later, the warehouse has not moved, and the window now sits entirely past the
end of the data. The query returns nothing, and the tile reports a failure for
an answer that was never broken.

The product already resolved this everywhere else. Dashboard date presets
anchor to ``datasets.latest_data_date`` rather than the wall clock, precisely
so "last 30 days" means the last 30 days *of data*. Pins were the one surface
still asking Postgres what today is.

This module rewrites `CURRENT_DATE`, `CURRENT_TIMESTAMP`, `LOCALTIMESTAMP` and
`now()` to a literal anchored on the dataset's latest data date, through the
AST rather than the text, so a `CURRENT_DATE` inside a string literal or a
column name is untouched.

It deliberately does **not** guess: with no anchor recorded for the dataset the
SQL is returned exactly as written, and the caller behaves as it always has.

Pure: no I/O, no database, no model calls.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from backend.query.dialect import Dialect


@dataclass(frozen=True, slots=True)
class AnchorResult:
    sql: str
    anchored: bool
    """Whether any wall-clock reference was actually rewritten."""


def references_wall_clock(sql: str, *, dialect: Dialect = Dialect.POSTGRESQL) -> bool:
    """Whether this SQL asks the database what "now" is."""
    return dialect.adapter.references_wall_clock(sql)


def anchor_sql(
    sql: str, anchor: date | datetime | None, *, dialect: Dialect = Dialect.POSTGRESQL
) -> AnchorResult:
    """Rewrite wall-clock references against `anchor`, or return the SQL unchanged.

    A `None` anchor means the dataset has no known latest data date, so there is
    nothing truthful to anchor to and the SQL is left exactly as written.
    """
    if anchor is None:
        return AnchorResult(sql=sql, anchored=False)
    anchor_date = anchor.date() if isinstance(anchor, datetime) else anchor
    rewritten = dialect.adapter.anchor(sql, anchor_date)
    return AnchorResult(sql=rewritten or sql, anchored=rewritten is not None)
