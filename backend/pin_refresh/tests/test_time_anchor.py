from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from sqlglot import exp

from backend.pin_refresh.time_anchor import (
    anchor_sql,
    references_wall_clock,
)
from backend.query.dialect import Dialect
from backend.query.starrocks_safety import validate_select_only as validate_starrocks

ANCHOR = date(2026, 6, 10)


def test_anchors_a_relative_window_to_the_data() -> None:
    """The defect that failed twelve pins at once.

    The agent wrote "last 30 days" as `CURRENT_DATE - INTERVAL '30 days'`. Data
    ended 2026-06-10, the clock reached 2026-08-15, and the window moved
    entirely past the end of the data — so a valid query returned nothing and
    the tile reported a failure.
    """
    result = anchor_sql(
        "SELECT date, SUM(ftds) FROM t "
        "WHERE date >= CURRENT_DATE - INTERVAL '30 days' GROUP BY date",
        ANCHOR,
    )

    assert result.anchored is True
    assert "2026-06-10" in result.sql
    assert "CURRENT_DATE" not in result.sql.upper()


def test_anchors_now_and_current_timestamp() -> None:
    for sql in (
        "SELECT x FROM t WHERE e < now()",
        "SELECT x FROM t WHERE e < CURRENT_TIMESTAMP",
        "SELECT x FROM t WHERE e < LOCALTIMESTAMP",
    ):
        result = anchor_sql(sql, ANCHOR)
        assert result.anchored is True, sql
        # End of the anchor day, so `< now()` still includes that day's rows.
        assert "2026-06-10 23:59:59.999999" in result.sql


def test_leaves_a_wall_clock_lookalike_inside_a_string_alone() -> None:
    """Rewriting through the AST is the whole reason this is safe.

    A textual substitution would corrupt this literal, and the query would
    silently start filtering on something else.
    """
    sql = "SELECT x FROM t WHERE label = 'CURRENT_DATE'"

    result = anchor_sql(sql, ANCHOR)

    assert result.anchored is False
    assert result.sql == sql


def test_leaves_an_absolute_window_untouched() -> None:
    """A query that never asked what today is has nothing to re-anchor."""
    sql = "SELECT SUM(ftds) FROM t WHERE date >= '2026-05-01'"

    result = anchor_sql(sql, ANCHOR)

    assert result.anchored is False
    assert result.sql == sql


def test_returns_the_sql_unchanged_without_an_anchor() -> None:
    """No known latest data date means nothing truthful to anchor to.

    Guessing — falling back to the wall clock, or to "today" — would reintroduce
    the defect while claiming to have fixed it.
    """
    sql = "SELECT x FROM t WHERE d >= CURRENT_DATE"

    result = anchor_sql(sql, None)

    assert result.anchored is False
    assert result.sql == sql


def test_accepts_a_timestamp_anchor() -> None:
    """`datasets.latest_data_date` is stored as a timestamp."""
    result = anchor_sql(
        "SELECT x FROM t WHERE d >= CURRENT_DATE",
        datetime(2026, 6, 10, 12, 30, tzinfo=UTC),
    )

    assert result.anchored is True
    assert "2026-06-10" in result.sql


def test_unparseable_sql_is_left_to_the_safety_harness() -> None:
    result = anchor_sql("NOT SQL AT ALL", ANCHOR)

    assert result.anchored is False
    assert result.sql == "NOT SQL AT ALL"


def test_detects_whether_sql_asks_the_database_for_today() -> None:
    assert references_wall_clock("SELECT x FROM t WHERE d >= CURRENT_DATE") is True
    assert references_wall_clock("SELECT x FROM t WHERE d >= now()") is True
    assert references_wall_clock("SELECT x FROM t WHERE d >= '2026-05-01'") is False
    assert references_wall_clock("SELECT x FROM t WHERE l = 'now()'") is False


def test_the_anchored_sql_is_still_select_only() -> None:
    """The rewrite must not open a hole in the harness."""
    from backend.query.safety import validate_select_only

    result = anchor_sql(
        "SELECT date FROM t WHERE date >= CURRENT_DATE - INTERVAL '30 days'",
        ANCHOR,
    )

    validate_select_only(result.sql)


@pytest.mark.parametrize("clock", ["CURRENT_DATE", "CURRENT_DATE()", "CURDATE()"])
def test_starrocks_anchors_a_native_relative_window(clock: str) -> None:
    sql = (
        "SELECT `current_date`, 'CURDATE()' FROM `daily_kpis` "
        f"WHERE day >= DATE_SUB({clock}, INTERVAL 30 DAY)"
    )
    assert references_wall_clock(sql, dialect=Dialect.STARROCKS)
    anchored = anchor_sql(sql, ANCHOR, dialect=Dialect.STARROCKS)
    assert anchored.anchored
    assert not references_wall_clock(anchored.sql, dialect=Dialect.STARROCKS)
    query = validate_starrocks(anchored.sql)
    assert query.expressions[0].name == "current_date"
    assert query.expressions[1].name == "CURDATE()"
    assert any(
        cast.this.name == "2026-06-10" and cast.to.is_type(exp.DType.DATE)
        for cast in query.find_all(exp.Cast)
    )


def test_starrocks_anchors_now_as_a_datetime_at_the_end_of_the_day() -> None:
    sql = "SELECT NOW(), CURRENT_TIMESTAMP()"
    assert references_wall_clock(sql, dialect=Dialect.STARROCKS)
    anchored = anchor_sql(sql, ANCHOR, dialect=Dialect.STARROCKS)
    assert anchored.anchored
    assert anchored.sql.count("CAST('2026-06-10 23:59:59.999999' AS DATETIME)") == 2


def test_starrocks_keeps_clock_lookalikes_and_unsafe_statements_unchanged() -> None:
    queries = (
        "SELECT `current_date`, 'NOW()' FROM t",
        "SELECT CURRENT_DATE; DELETE FROM t",
    )
    for sql in queries:
        assert not references_wall_clock(sql, dialect=Dialect.STARROCKS)
        anchored = anchor_sql(sql, ANCHOR, dialect=Dialect.STARROCKS)
        assert not anchored.anchored
        assert anchored.sql == sql
