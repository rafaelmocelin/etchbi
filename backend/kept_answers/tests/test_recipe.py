"""P8: the one rule that decides whether a Kept Answer's meaning changed.

Every assertion here is a statement about what the product promises — that a
refresh never mints a version, and that a genuine change of analysis always
does. Nothing in this file touches a database.
"""

from __future__ import annotations

from backend.kept_answers.recipe import (
    MEANING_FIELDS,
    meaning_changes,
    meaning_from_fields,
    recipe_fingerprint,
)

SQL = "SELECT count(*) AS orders\nFROM public.orders\nWHERE month = 7"


def _meaning(**overrides: object):
    fields: dict[str, object] = {
        "sql": SQL,
        "statements": None,
        "semantic_layer_version": "etag-1",
    }
    fields.update(overrides)
    return meaning_from_fields(**fields)  # type: ignore[arg-type]


def test_the_same_recipe_read_twice_has_no_changes() -> None:
    assert meaning_changes(_meaning(), _meaning()) == ()
    assert recipe_fingerprint(_meaning()) == recipe_fingerprint(_meaning())


def test_reformatting_the_sql_is_not_a_change_of_meaning() -> None:
    """A re-indented query asks the same question of the same data."""
    reformatted = "SELECT count(*) AS orders   FROM public.orders WHERE month = 7"
    assert meaning_changes(_meaning(), _meaning(sql=reformatted)) == ()


def test_a_different_column_in_the_sql_is_a_change_of_meaning() -> None:
    changed = "SELECT sum(net_total) AS orders_net FROM public.orders"
    assert meaning_changes(_meaning(), _meaning(sql=changed)) == ("sql",)


def test_sql_case_is_preserved_because_quoted_identifiers_depend_on_it() -> None:
    lowered = SQL.replace("public.orders", 'public."Orders"')
    assert meaning_changes(_meaning(), _meaning(sql=lowered)) == ("sql",)


def test_a_rewritten_widget_spec_cannot_be_a_change_of_meaning() -> None:
    """The guard on the whole feature.

    `pin_refresh.engine` re-projects and rewrites `widget_spec` on every
    successful refresh. The spec is not an input to this module at all, so a
    refresh has no way to mint a version.
    """
    assert "widget_spec" not in MEANING_FIELDS
    assert "widget_spec" not in meaning_from_fields.__annotations__


def test_changes_are_reported_in_a_stable_order() -> None:
    changed = meaning_changes(
        _meaning(),
        _meaning(sql="SELECT 1", semantic_layer_version="etag-2"),
    )
    assert changed == ("sql", "semantic_layer_version")
    assert changed == tuple(field for field in MEANING_FIELDS if field in set(changed))


def test_the_meaning_is_the_sql_and_the_semantic_layer_version() -> None:
    assert MEANING_FIELDS == ("sql", "semantic_layer_version")


def test_a_second_statement_is_part_of_the_meaning() -> None:
    """A comparison baseline is a query whose absence changes the claim."""
    with_baseline = _meaning(
        statements=[
            {"name": "primary", "sql": SQL},
            {"name": "comparison", "sql": "SELECT count(*) FROM public.orders"},
        ]
    )
    assert meaning_changes(_meaning(), with_baseline) == ("sql",)


def test_a_recorded_primary_statement_never_displaces_the_pin_sql() -> None:
    """`pin_statements` always executes `sql` as primary; this must agree."""
    recorded = _meaning(statements=[{"name": "primary", "sql": "SELECT 999"}])
    assert meaning_changes(_meaning(), recorded) == ()


def test_rebuilding_against_a_new_semantic_layer_is_a_change_of_meaning() -> None:
    assert meaning_changes(_meaning(), _meaning(semantic_layer_version="etag-2")) == (
        "semantic_layer_version",
    )


def test_different_meanings_never_share_a_fingerprint() -> None:
    fingerprints = {
        recipe_fingerprint(_meaning()),
        recipe_fingerprint(_meaning(sql="SELECT 1")),
        recipe_fingerprint(_meaning(semantic_layer_version="etag-2")),
    }
    assert len(fingerprints) == 3
