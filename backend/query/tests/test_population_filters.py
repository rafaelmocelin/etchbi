from __future__ import annotations

import pytest
from sqlglot import exp

from backend.query.dialect import Dialect
from backend.query.population_filters import (
    apply_population_filters,
    constrained_columns,
)
from backend.query.predicate_injector import Predicate
from backend.query.starrocks_safety import validate_select_only
from backend.shared.errors import PredicateInjectionError

NORTH = Predicate(column="squad", op="=", value="North")


def _apply(sql: str, *predicates: Predicate):
    return apply_population_filters(sql, list(predicates), table_name="daily_kpis")


def test_a_view_by_squad_gets_the_filter_before_aggregation() -> None:
    result = _apply(
        "SELECT squad, SUM(ftd) AS ftd FROM daily_kpis GROUP BY squad", NORTH
    )

    assert result.applied == ("squad",)
    assert result.constrained == ()
    assert result.skipped == ()
    assert "FROM daily_kpis WHERE squad = 'North' GROUP BY squad" in result.sql


def test_a_view_that_filters_the_column_in_where_is_left_unchanged() -> None:
    sql = "SELECT SUM(ftd) FROM daily_kpis WHERE squad IN ('North', 'South')"

    result = _apply(sql, NORTH)

    assert result.constrained == ("squad",)
    assert result.applied == ()
    assert result.sql == sql


def test_an_aggregate_filter_on_the_column_counts_as_constraining() -> None:
    sql = (
        "SELECT SUM(ftd) FILTER (WHERE squad = 'North') AS north_ftd, "
        "SUM(ftd) FILTER (WHERE squad = 'South') AS south_ftd FROM daily_kpis"
    )

    result = _apply(sql, NORTH)

    assert result.constrained == ("squad",)
    assert result.sql == sql


def test_a_column_inside_an_or_is_constrained_not_stripped_and_not_injected() -> None:
    sql = "SELECT SUM(ftd) FROM daily_kpis WHERE day >= '2026-08-01' OR squad = 'East'"

    result = _apply(sql, NORTH)

    assert result.constrained == ("squad",)
    assert result.applied == ()
    assert result.sql == sql


def test_a_having_reference_counts_as_constraining() -> None:
    sql = "SELECT squad, SUM(ftd) FROM daily_kpis GROUP BY squad HAVING squad <> 'West'"

    assert constrained_columns(sql, ["squad"], table_name="daily_kpis") == {"squad"}


def test_a_join_condition_on_the_column_counts_as_constraining() -> None:
    sql = (
        "SELECT SUM(k.ftd) FROM daily_kpis k "
        "JOIN squads s ON s.name = k.squad AND k.squad = 'North'"
    )

    assert constrained_columns(sql, ["squad"], table_name="daily_kpis") == {"squad"}


def test_a_cte_and_its_outer_query_both_reading_the_table_each_get_the_filter() -> None:
    sql = (
        "WITH base AS (SELECT squad, ftd FROM daily_kpis) "
        "SELECT (SELECT SUM(ftd) FROM daily_kpis) AS total, "
        "(SELECT SUM(ftd) FROM base) AS via_cte"
    )

    result = _apply(sql, NORTH)

    assert result.applied == ("squad",)
    assert result.sql.count("squad = 'North'") == 2


def test_a_filter_on_another_column_applies_beside_a_constrained_one() -> None:
    operator = Predicate(column="operator", op="in", values=("A",))
    sql = "SELECT SUM(ftd) FROM daily_kpis WHERE squad = 'North'"

    result = _apply(sql, NORTH, operator)

    assert result.constrained == ("squad",)
    assert result.applied == ("operator",)
    assert "WHERE squad = 'North' AND operator IN ('A')" in result.sql


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param(
            "SELECT squad, SUM(ftd) FROM daily_kpis GROUP BY squad ORDER BY squad",
            id="group_by_and_order_by",
        ),
        pytest.param(
            "SELECT CASE WHEN squad = 'North' THEN 'n' ELSE 'o' END AS grp, "
            "SUM(ftd) FROM daily_kpis GROUP BY 1",
            id="case_in_projection",
        ),
        pytest.param("SELECT SUM(ftd) FROM daily_kpis", id="never_mentioned"),
    ],
)
def test_a_mention_outside_a_condition_does_not_constrain(sql: str) -> None:
    result = _apply(sql, NORTH)

    assert result.constrained == ()
    assert result.applied == ("squad",)
    assert "squad = 'North'" in result.sql


def test_a_qualified_reference_counts_through_an_alias_of_the_table() -> None:
    sql = "SELECT SUM(k.ftd) FROM daily_kpis AS k WHERE k.squad = 'North'"

    assert constrained_columns(sql, ["squad"], table_name="daily_kpis") == {"squad"}


def test_a_reference_qualified_by_another_table_does_not_constrain() -> None:
    sql = (
        "SELECT SUM(k.ftd) FROM daily_kpis AS k JOIN targets t ON t.day = k.day "
        "WHERE t.squad = 'North'"
    )

    result = _apply(sql, NORTH)

    assert result.constrained == ()
    assert result.applied == ("squad",)
    assert "k.squad = 'North'" in result.sql


def test_a_self_join_is_constrained_through_either_alias_or_filtered_on_both() -> None:
    constrained = (
        "SELECT a.ftd, b.ftd FROM daily_kpis a JOIN daily_kpis b "
        "ON a.day = b.day + 7 AND b.squad = 'South'"
    )
    open_view = (
        "SELECT a.ftd, b.ftd FROM daily_kpis a JOIN daily_kpis b ON a.day = b.day + 7"
    )

    assert _apply(constrained, NORTH).constrained == ("squad",)
    result = _apply(open_view, NORTH)
    assert result.applied == ("squad",)
    assert "a.squad = 'North'" in result.sql
    assert "b.squad = 'North'" in result.sql


def test_a_filter_skips_when_no_select_reads_the_table() -> None:
    result = _apply("SELECT 1 AS one FROM other_table", NORTH)

    assert result.skipped == ("squad",)
    assert result.applied == ()
    assert result.sql == "SELECT 1 AS one FROM other_table"


def test_no_predicates_returns_the_sql_as_written() -> None:
    result = apply_population_filters(
        "SELECT SUM(ftd) FROM daily_kpis;", [], table_name="daily_kpis"
    )

    assert result.sql == "SELECT SUM(ftd) FROM daily_kpis"
    assert (result.applied, result.constrained, result.skipped) == ((), (), ())


def test_two_predicates_on_one_constrained_column_report_it_once() -> None:
    low = Predicate(column="day", op=">=", value="2026-08-01")
    high = Predicate(column="day", op="<", value="2026-09-01")
    sql = "SELECT SUM(ftd) FROM daily_kpis WHERE day >= '2026-07-01'"

    result = _apply(sql, low, high)

    assert result.constrained == ("day",)
    assert result.sql == sql


def test_unparseable_sql_raises_a_typed_error() -> None:
    with pytest.raises(PredicateInjectionError):
        _apply("SELEC nonsense FROM", NORTH)


def _apply_starrocks(sql: str, *predicates: Predicate):
    return apply_population_filters(
        sql,
        predicates,
        table_name="daily_kpis",
        schema_name="gold",
        dialect=Dialect.STARROCKS,
    )


def test_starrocks_filters_physical_reads_across_union_and_shadowed_ctes() -> None:
    sql = (
        "WITH daily_kpis AS (SELECT * FROM gold.daily_kpis AS base), "
        "shadow AS (WITH daily_kpis AS (SELECT 1) SELECT * FROM daily_kpis), "
        "unused AS (SELECT * FROM gold.daily_kpis WHERE squad = 'West') "
        "SELECT * FROM daily_kpis UNION ALL SELECT * FROM shadow "
        "UNION ALL SELECT * FROM gold.daily_kpis AS direct "
        "UNION ALL SELECT * FROM other.daily_kpis AS foreign_read"
    )
    result = _apply_starrocks(sql, NORTH)

    assert result.applied == ("squad",)
    assert result.constrained == ()
    assert result.sql.count("`squad` = 'North'") == 2
    assert "`base`.`squad` = 'North'" in result.sql
    assert "`direct`.`squad` = 'North'" in result.sql


def test_starrocks_filters_nested_joins_and_preserves_outer_join_rows() -> None:
    sql = (
        "SELECT a.ftd, b.ftd FROM (gold.daily_kpis a JOIN dates d ON a.day = d.day) "
        "LEFT JOIN (SELECT * FROM gold.daily_kpis) b ON a.day = b.day "
        "LEFT JOIN gold.daily_kpis AS c ON a.day = c.day"
    )
    result = _apply_starrocks(sql, NORTH)
    query = validate_select_only(result.sql)
    assert result.applied == ("squad",)
    assert "`a`.`squad` = 'North'" in result.sql
    left_joins = [join for join in query.find_all(exp.Join) if join.side == "LEFT"]
    assert len(left_joins) == 2
    assert all(
        isinstance(join.this, exp.Subquery) and join.this.this.args.get("where")
        for join in left_joins
    )


def test_starrocks_filters_a_semi_join_source_before_the_join() -> None:
    result = _apply_starrocks(
        "SELECT d.day FROM dates d LEFT SEMI JOIN gold.daily_kpis k ON d.day = k.day",
        NORTH,
    )
    assert result.applied == ("squad",)
    assert "LEFT SEMI JOIN (SELECT * FROM gold.daily_kpis WHERE " in result.sql
    assert "AS k ON d.day = k.day" in result.sql


def test_starrocks_injects_once_in_a_recursive_cte_base_arm() -> None:
    sql = (
        "WITH RECURSIVE r AS (SELECT id FROM daily_kpis UNION ALL "
        "SELECT id + 1 FROM r WHERE id < 5) SELECT * FROM r"
    )
    result = _apply_starrocks(sql, NORTH)
    assert result.applied == ("squad",)
    assert result.sql.count("`squad` = 'North'") == 1


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM gold.daily_kpis k WHERE k.SQUAD = 'West'",
        "SELECT squad FROM gold.daily_kpis GROUP BY squad HAVING squad = 'West'",
        "SELECT * FROM (daily_kpis k JOIN other x ON k.squad = x.squad)",
        "SELECT * FROM (daily_kpis k JOIN dates d ON k.day = d.day) g "
        "WHERE g.squad = 'West'",
        "SELECT SUM(ftd) FILTER (WHERE squad = 'West') FROM daily_kpis",
        "WITH base AS (SELECT * FROM gold.daily_kpis) "
        "SELECT SUM(ftd) FROM base WHERE squad = 'West'",
        "SELECT SUM(d.ftd) FROM (SELECT squad, ftd FROM gold.daily_kpis) d "
        "WHERE d.squad = 'West'",
        "WITH base AS (SELECT k.* FROM gold.daily_kpis k), "
        "teams AS (SELECT b.SQUAD AS team FROM base b) "
        "SELECT * FROM (SELECT t.* FROM teams t) d WHERE d.TEAM = 'West'",
        "WITH base(team, total) AS (SELECT squad, SUM(ftd) FROM daily_kpis "
        "GROUP BY squad) SELECT 1 WHERE EXISTS "
        "(SELECT 1 FROM base b WHERE b.team = 'West')",
        "WITH base AS (SELECT squad AS team, day FROM daily_kpis) "
        "SELECT * FROM base b WHERE EXISTS "
        "(SELECT 1 FROM targets t WHERE t.day = b.day AND b.team = 'West')",
        "SELECT d.team, SUM(d.ftd) FROM (SELECT k.squad AS team, k.ftd "
        "FROM daily_kpis k) d GROUP BY d.team HAVING d.team = 'West'",
        "WITH base AS (SELECT squad AS team FROM daily_kpis) "
        "SELECT * FROM targets t JOIN base b ON b.team = t.name",
        "SELECT SUM(ftd) FROM (SELECT * FROM daily_kpis UNION ALL "
        "SELECT * FROM gold.daily_kpis) d WHERE d.squad = 'West'",
    ],
)
def test_starrocks_keeps_the_model_condition_and_reports_its_column(sql: str) -> None:
    result = _apply_starrocks(sql, NORTH)
    assert result.constrained == ("squad",)
    assert result.applied == ()
    assert result.sql == sql


def test_starrocks_only_skips_the_filter_on_the_original_column() -> None:
    sql = (
        "WITH base AS (SELECT k.squad AS operator, k.ftd FROM gold.daily_kpis k "
        "WHERE k.ftd > 0) SELECT SUM(b.ftd) FROM base b WHERE b.operator = 'West'"
    )
    result = _apply_starrocks(sql, NORTH, Predicate("operator", "=", "A"))

    assert result.constrained == ("squad",)
    assert result.applied == ("operator",)
    assert "WHERE k.ftd > 0 AND `k`.`operator` = 'A'" in result.sql
    assert "WHERE b.operator = 'West'" in result.sql
    assert "'North'" not in result.sql


@pytest.mark.parametrize(
    "sql",
    [
        "WITH base AS (SELECT UPPER(k.squad) AS squad FROM gold.daily_kpis k) "
        "SELECT * FROM base WHERE squad = 'WEST'",
        "SELECT * FROM (SELECT k.* EXCEPT (squad), UPPER(k.squad) AS squad "
        "FROM daily_kpis k) d WHERE d.squad = 'WEST'",
        "SELECT * FROM (SELECT t.* FROM gold.daily_kpis k "
        "JOIN other.daily_kpis t ON t.day = k.day) d WHERE d.squad = 'West'",
        "SELECT * FROM (SELECT * FROM targets t LEFT SEMI JOIN daily_kpis k "
        "ON t.day = k.day) d WHERE d.squad = 'West'",
        "WITH base AS (SELECT k.* FROM daily_kpis k) "
        "SELECT * FROM base b JOIN targets t ON t.day = b.day WHERE t.squad = 'West'",
        "WITH base AS (SELECT * FROM daily_kpis k), "
        "unused AS (SELECT * FROM base WHERE squad = 'West') "
        "SELECT squad, SUM(ftd) FROM base GROUP BY squad ORDER BY squad",
        "WITH base AS (SELECT * FROM daily_kpis k) SELECT * FROM base b "
        "WHERE EXISTS (WITH base AS (SELECT * FROM other.daily_kpis) "
        "SELECT 1 FROM base b WHERE b.squad = 'West')",
    ],
)
def test_starrocks_ignores_unrelated_or_computed_columns(sql: str) -> None:
    result = _apply_starrocks(sql, NORTH)

    assert result.constrained == ()
    assert result.applied == ("squad",)
    assert result.sql.count("`squad` = 'North'") == 1


def test_starrocks_preserves_or_precedence_and_nested_alias_scope() -> None:
    sql = (
        "SELECT * FROM daily_kpis AS k WHERE ftd > 0 OR "
        "EXISTS (SELECT 1 FROM targets AS k WHERE k.squad = 'West')"
    )
    result = _apply_starrocks(sql, NORTH)

    assert result.applied == ("squad",)
    condition = validate_select_only(result.sql).args["where"].this
    assert isinstance(condition, exp.And)
    assert isinstance(condition.this.unnest(), exp.Or)
    assert condition.expression.this.table == "k"


def test_starrocks_skips_when_only_a_shadow_or_different_database_matches() -> None:
    sql = (
        "WITH daily_kpis AS (SELECT 1) SELECT * FROM daily_kpis "
        "UNION ALL SELECT * FROM other.daily_kpis"
    )
    result = _apply_starrocks(sql, NORTH)
    assert result.skipped == ("squad",)
    assert result.sql == sql


@pytest.mark.parametrize(
    "sql", ["SELECT * FROM daily_kpis; SELECT 1", "SELECT SLEEP(1) FROM daily_kpis"]
)
def test_starrocks_keeps_the_read_only_checks(sql: str) -> None:
    with pytest.raises(PredicateInjectionError):
        _apply_starrocks(sql, NORTH)


@pytest.mark.parametrize("dialect", list(Dialect))
@pytest.mark.parametrize(
    "sql",
    [
        "WITH base AS (SELECT squad, ftd FROM gold.daily_kpis) "
        "SELECT SUM(ftd) FROM base WHERE squad = 'West'",
        "WITH base AS (SELECT k.* FROM gold.daily_kpis k), "
        "teams AS (SELECT b.squad AS team FROM base b) "
        "SELECT * FROM (SELECT t.* FROM teams t) d WHERE d.team = 'West'",
        "WITH base(team, total) AS (SELECT squad, SUM(ftd) FROM daily_kpis "
        "GROUP BY squad) SELECT 1 WHERE EXISTS "
        "(SELECT 1 FROM base b WHERE b.team = 'West')",
        "SELECT d.team, SUM(d.ftd) FROM (SELECT k.squad AS team, k.ftd "
        "FROM daily_kpis k) d GROUP BY d.team HAVING d.team = 'West'",
        "SELECT SUM(ftd) FROM (SELECT * FROM daily_kpis UNION ALL "
        "SELECT * FROM gold.daily_kpis) d WHERE d.squad = 'West'",
    ],
)
def test_both_engines_preserve_outer_constraints(dialect: Dialect, sql: str) -> None:
    result = apply_population_filters(
        sql,
        [NORTH, Predicate("operator", "=", "A")],
        table_name="daily_kpis",
        schema_name="gold",
        dialect=dialect,
    )
    assert result.constrained == ("squad",)
    assert result.applied == ("operator",)
    assert "'West'" in result.sql and "'North'" not in result.sql
    dialect.check(result.sql)


@pytest.mark.parametrize("dialect", list(Dialect))
@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM other.daily_kpis",
        "WITH daily_kpis AS (SELECT * FROM targets) SELECT * FROM daily_kpis",
        "WITH unused AS (SELECT * FROM gold.daily_kpis) SELECT * FROM targets",
    ],
)
def test_only_an_active_dataset_read_is_filtered(dialect: Dialect, sql: str) -> None:
    result = apply_population_filters(
        sql,
        [NORTH],
        table_name="daily_kpis",
        schema_name="gold",
        dialect=dialect,
    )
    assert result.skipped == ("squad",)
    assert result.sql == sql


@pytest.mark.parametrize("dialect", list(Dialect))
def test_an_unrelated_schema_with_the_same_table_does_not_constrain(
    dialect: Dialect,
) -> None:
    sql = (
        "SELECT squad FROM other.daily_kpis WHERE squad = 'West' UNION ALL "
        "SELECT squad FROM gold.daily_kpis"
    )
    result = apply_population_filters(
        sql,
        [NORTH],
        table_name="daily_kpis",
        schema_name="gold",
        dialect=dialect,
    )
    assert result.applied == ("squad",)
    assert result.sql.count("'North'") == 1
    assert result.sql.index("'North'") > result.sql.index("UNION ALL")


def test_postgres_preserves_quoted_case_and_ignores_computed_renames() -> None:
    sql = (
        'WITH base AS (SELECT k."Squad", UPPER(k.squad) AS squad FROM daily_kpis k) '
        "SELECT * FROM base WHERE squad = 'WEST'"
    )
    result = _apply(sql, NORTH, Predicate("Squad", "=", "East"))
    assert result.constrained == ()
    assert result.applied == ("squad", "Squad")


@pytest.mark.parametrize("dialect", list(Dialect))
def test_only_a_visible_cte_contributes_constraints(dialect: Dialect) -> None:
    sql = (
        "WITH base AS (SELECT * FROM gold.daily_kpis), "
        "unused AS (SELECT * FROM base WHERE squad = 'West') "
        "SELECT * FROM base b WHERE EXISTS "
        "(SELECT 1 FROM targets b WHERE b.squad = 'East')"
    )
    result = apply_population_filters(
        sql, [NORTH], table_name="daily_kpis", schema_name="gold", dialect=dialect
    )
    assert result.applied == ("squad",)
    assert result.sql.count("'North'") == 1


@pytest.mark.parametrize("dialect", list(Dialect))
def test_shared_cte_and_correlated_outer_filter(dialect: Dialect) -> None:
    sql = (
        "WITH base AS (SELECT squad AS team, day FROM gold.daily_kpis) "
        "SELECT * FROM base b WHERE EXISTS "
        "(SELECT 1 FROM base a WHERE a.day = b.day AND b.team = 'West')"
    )
    result = apply_population_filters(
        sql,
        [NORTH, Predicate("operator", "=", "A")],
        table_name="daily_kpis",
        schema_name="gold",
        dialect=dialect,
    )
    assert result.constrained == ("squad",)
    assert result.sql.count("'A'") == 1


def test_postgres_recursive_cte_visits_its_base_once() -> None:
    result = _apply(
        "WITH RECURSIVE r AS (SELECT id FROM daily_kpis UNION ALL "
        "SELECT id + 1 FROM r WHERE id < 5) SELECT * FROM r",
        NORTH,
    )
    assert result.applied == ("squad",)
    assert result.sql.count("'North'") == 1


@pytest.mark.parametrize(
    "relation",
    [
        "dates d LEFT JOIN gold.daily_kpis k ON k.day = d.day",
        "gold.daily_kpis k RIGHT JOIN dates d ON k.day = d.day",
        "dates d FULL JOIN gold.daily_kpis k ON k.day = d.day",
        "dates d LEFT JOIN (gold.daily_kpis k JOIN targets t ON k.day = t.day) "
        "ON k.day = d.day",
    ],
)
def test_postgres_filters_before_outer_joins(relation: str) -> None:
    result = _apply(f"SELECT d.day, k.ftd FROM {relation}", NORTH)
    assert result.applied == ("squad",)
    assert "(SELECT * FROM gold.daily_kpis WHERE squad = 'North') AS k" in result.sql
    Dialect.POSTGRESQL.check(result.sql)


def test_postgres_wrapped_read_preserves_qualified_references() -> None:
    result = _apply(
        "SELECT gold.daily_kpis.*, d.day FROM dates d LEFT JOIN "
        "gold.daily_kpis ON gold.daily_kpis.day = d.day",
        NORTH,
    )
    assert "SELECT daily_kpis.*, d.day" in result.sql
    assert "AS daily_kpis ON daily_kpis.day = d.day" in result.sql


@pytest.mark.parametrize("dialect", list(Dialect))
@pytest.mark.parametrize("values", [(None,), (None, "", " A ", "Missing", "O'Reilly")])
def test_missing_value_selection_is_separate_from_ordinary_text(
    dialect: Dialect, values: tuple[str | None, ...]
) -> None:
    result = apply_population_filters(
        "SELECT squad FROM gold.daily_kpis WHERE ftd > 0",
        [Predicate("squad", "in", values=values)],
        table_name="daily_kpis",
        schema_name="gold",
        dialect=dialect,
    )
    assert result.applied == ("squad",)
    dialect.check(result.sql)
    assert " IS NULL" in result.sql
    if len(values) > 1:
        assert " OR " in result.sql and "' A '" in result.sql
        assert "'Missing'" in result.sql and "''" in result.sql
    else:
        assert " IN " not in result.sql
