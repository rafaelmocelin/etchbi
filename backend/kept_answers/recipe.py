"""What it means for a Kept Answer's meaning to change.

ANS-002 (P8): refreshing a compatible recipe may replace its cached result,
but *any meaning change creates a new immutable version*. That sentence is
only enforceable if "meaning" is a decision this codebase makes in one place,
deterministically, from stored fields. This is that place.

A recipe's meaning is the SQL it re-runs and the semantic-layer version it was
written against (ADR 0023, rewritten by ADR 0024): EtchBI keeps no analytical
contract beyond the SQL. Deliberately excluded:

* **`widget_spec`** -- `backend/pin_refresh/engine.py` rewrites the spec on
  every successful refresh, re-projecting it onto the fresh rows. If the spec
  were meaning-bearing, every refresh would mint a version and the history
  would be noise instead of a record of decisions.
* **`title`, `prose`, column order, `origin`, `refresh_paused`** -- naming,
  wording, presentation and scheduling. None of them changes what number the
  answer claims.

The fingerprint is **derived and never stored**. Nothing persists it, so it
cannot drift from the recipe it names, and a later change to this rule
re-derives both sides of a comparison under the same rule rather than leaving
old rows incomparable.

Where the rule is uncertain it errs toward *declaring* a change: an extra
immutable version row costs a row, while a missed one publishes a different
analysis under an unchanged record. That is why SQL is compared on collapsed
whitespace rather than a parsed canonical form, and why list order is
significant.

Pure: no I/O, no database, no model calls.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

# The primary statement is always the Pin's own `sql` column, whatever the
# recorded recipe says -- `backend.pin_refresh.engine.pin_statements` resolves
# it that way, and this module has to compare what refresh will actually
# execute, not a second opinion about it.
_PRIMARY_STATEMENT = "primary"

MEANING_FIELDS: tuple[str, ...] = (
    "sql",
    "semantic_layer_version",
)


@dataclass(frozen=True, slots=True)
class RecipeMeaning:
    """The meaning-bearing projection of a Kept Answer's recipe."""

    sql_statements: tuple[str, ...]
    semantic_layer_version: str | None


def meaning_from_fields(
    *,
    sql: str,
    statements: Sequence[Mapping[str, object]] | None,
    semantic_layer_version: str | None,
) -> RecipeMeaning:
    """Read a recipe's meaning out of the fields a Pin or a version row holds."""

    return RecipeMeaning(
        sql_statements=_statements(sql, statements),
        semantic_layer_version=semantic_layer_version,
    )


def recipe_fingerprint(meaning: RecipeMeaning) -> str:
    """A stable name for one meaning. Equal fingerprints are the same analysis."""

    payload = json.dumps(
        {
            "sql": list(meaning.sql_statements),
            "semantic_layer_version": meaning.semantic_layer_version,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def meaning_changes(before: RecipeMeaning, after: RecipeMeaning) -> tuple[str, ...]:
    """Which meaning-bearing fields differ, in `MEANING_FIELDS` order.

    Empty means the two recipes make the same analytical claim, so no new
    version is owed. The names are shown to people -- in a version's
    `changed_fields` and in the receipt for an edit -- so they are
    stable field names rather than storage column names.
    """

    changed: set[str] = set()
    if before.sql_statements != after.sql_statements:
        changed.add("sql")
    if before.semantic_layer_version != after.semantic_layer_version:
        changed.add("semantic_layer_version")
    return tuple(field for field in MEANING_FIELDS if field in changed)


def _statements(
    sql: str, statements: Sequence[Mapping[str, object]] | None
) -> tuple[str, ...]:
    resolved = [_normalized_sql(sql)]
    for statement in statements or ():
        name = statement.get("name")
        statement_sql = statement.get("sql")
        if (
            isinstance(name, str)
            and isinstance(statement_sql, str)
            and name != _PRIMARY_STATEMENT
        ):
            resolved.append(f"{name}:{_normalized_sql(statement_sql)}")
    return tuple(resolved)


def _normalized_sql(sql: str) -> str:
    """Collapse formatting, keep everything else.

    Not a parse. Re-indenting a query is not a new analysis, but an alias or a
    literal that differs by one character might be, and no cheap textual rule
    can tell those apart -- so only whitespace is forgiven. Case is preserved
    because a quoted identifier's case is load-bearing in Postgres.
    """

    return " ".join(sql.split())
