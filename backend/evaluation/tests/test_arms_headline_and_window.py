"""`headline_has_context` and `views_within_period`: positive and negative cases."""

from __future__ import annotations

import sqlite3
import uuid
from datetime import date
from typing import Any, Literal

import pytest

from backend.evaluation.arms.checks import (
    _check_headline_has_context,
    _first_paragraph,
    score_case,
)
from backend.evaluation.arms.runner import score_observation
from backend.evaluation.arms.schema import (
    ArmObservation,
    ArmScenario,
    DatasetTable,
    ExecutedResult,
)
from backend.evaluation.arms.windowing import (
    restrict_to_window,
    rows_equivalent,
    run_windowed,
    scenario_window,
)
from backend.query.dialect import Dialect
from backend.query.pool import QueryResult

REVENUE = [
    {"month": "2026-07", "revenue": 3656992.67},
    {"month": "2026-08", "revenue": 4780605.46},
]
S2D = [
    {"squad": "Core Growth", "s2d": 0.692106},
    {"squad": "South Hub", "s2d": 0.680283},
    {"squad": "North Hub", "s2d": 0.646823},
]


S2D_SQL = (
    "SELECT squad, round(sum(ftd)::numeric / nullif(sum(signups), 0), 6) AS s2d "
    "FROM t GROUP BY squad"
)


def results(rows: list[dict[str, Any]]) -> list[ExecutedResult]:
    sql = S2D_SQL if rows is S2D else "selected"
    return [ExecutedResult(sql=sql, rows=rows, row_count=len(rows))]


# --- headline_has_context ----------------------------------------------------


@pytest.mark.parametrize(
    "answer, rows",
    [
        # two result numbers
        (
            "August revenue was $4,780,605.46 against $3,656,992.67 in July.",
            REVENUE,
        ),
        # one result number plus a derived percent change
        ("August revenue was $4.78M, up 30.73% on July.", REVENUE),
        # one result number plus a derived difference
        ("Revenue reached $4,780,605.46, up $1,123,612.79.", REVENUE),
        # a percentage-point gap between two rates
        ("Core Growth leads at 69.21%, 4.5 points ahead of North Hub.", S2D),
        # two derived comparisons: the change and the percent change
        ("Revenue grew $1,123,612.79, or 30.73%.", REVENUE),
        # a leading heading is ignored
        ("## Summary\nCore Growth converts at 69.21% and North Hub at 64.68%.", S2D),
        (
            "# Answer\n\nCore Growth converts 69.21% of signups, North Hub 64.68%.\n\n"
            "More detail follows with 12 other numbers.",
            S2D,
        ),
    ],
)
def test_headline_with_context_passes(answer: str, rows: list[dict[str, Any]]) -> None:
    passed, evidence = _check_headline_has_context(answer, results(rows))
    assert passed, evidence


@pytest.mark.parametrize(
    "answer, rows",
    [
        # a result number alone, no reference
        ("August revenue was $4,780,605.46.", REVENUE),
        # two numbers but one is invented
        ("August revenue was $4,780,605.46 against $9,999,999.", REVENUE),
        # context arrives only in a later paragraph
        (
            "August revenue was strong.\n\nIt was $4,780,605.46 against $3,656,992.67.",
            REVENUE,
        ),
        # one derived comparison alone, with no value to compare it to
        ("Revenue grew 30.73% month over month.", REVENUE),
        # the same number twice is one number
        ("Revenue was $4,780,605.46, or 4,780,605.46 dollars.", REVENUE),
        # empty answer
        ("", REVENUE),
        ("   \n\n  ", REVENUE),
        # headings only
        ("## Summary", REVENUE),
    ],
)
def test_headline_without_context_fails(
    answer: str, rows: list[dict[str, Any]]
) -> None:
    passed, evidence = _check_headline_has_context(answer, results(rows))
    assert not passed, evidence


def test_headline_without_result_rows_fails() -> None:
    assert not _check_headline_has_context("Revenue was 5 against 6.", [])[0]


def test_first_paragraph_skips_headings_and_takes_one_block() -> None:
    text = "# Title\n\n## Sub\nFirst line.\nSecond line.\n\nNext block."
    assert _first_paragraph(text) == "First line.\nSecond line."
    assert _first_paragraph("") == ""
    assert _first_paragraph("# Only heading") == ""


def test_headline_check_runs_through_score_case() -> None:
    scenario = ArmScenario.model_validate(
        {
            "scenario_id": "t",
            "version": "v1",
            "title": "t",
            "kind": "question",
            "prompt": "q",
            "dataset": {"workspace_id": "w", "dataset_id": "d", "connection_id": "c"},
            "checklist": [{"type": "headline_has_context"}],
        }
    )
    sql = "SELECT month, revenue FROM t"
    good = ArmObservation(
        arm="control",
        scenario_id="t",
        rep=1,
        completed=True,
        answer_text="Revenue was $4.78M, up 30.73% on July.",
        designated_sql=[sql],
    )
    bad = good.model_copy(update={"answer_text": "Revenue was $4.78M."})
    executed = [ExecutedResult(sql=sql, rows=REVENUE, row_count=2)]
    assert score_case(scenario, good, executed).items[0].passed is True
    assert score_case(scenario, bad, executed).items[0].passed is False
    # Only the designated result grounds the headline.
    other = [ExecutedResult(sql="SELECT other", rows=REVENUE, row_count=2)]
    assert score_case(scenario, good, other).items[0].passed is False


# --- window rewriting --------------------------------------------------------

TABLE = DatasetTable(schema_name="main", table_name="kpis")


def test_restrict_to_window_replaces_every_table_reference() -> None:
    sql = (
        "WITH x AS (SELECT * FROM main.kpis k WHERE k.ftd > 0) "
        "SELECT a.squad, (SELECT count(*) FROM kpis) FROM main.kpis a "
        "JOIN x ON true"
    )
    out, replaced = restrict_to_window(
        sql,
        table=TABLE,
        date_column="date",
        start=date(2026, 7, 1),
        end=date(2026, 9, 1),
    )
    assert replaced == 3
    assert out.count("2026-07-01") == 3 and out.count("2026-09-01") == 3
    # The original alias survives, and an unaliased reference keeps the table name.
    assert ") AS a" in out and ") AS k" in out and ") AS kpis" in out


def test_restrict_to_window_leaves_other_tables_alone() -> None:
    out, replaced = restrict_to_window(
        "SELECT * FROM other_table",
        table=TABLE,
        date_column="date",
        start=date(2026, 7, 1),
        end=date(2026, 8, 1),
    )
    assert replaced == 0 and "2026" not in out


def test_starrocks_window_cuts_physical_sources_without_cutting_ctes() -> None:
    sql = (
        "WITH daily_kpis AS (SELECT DATE_TRUNC('week', k.`date`) AS week "
        "FROM `gold`.`daily_kpis` k) "
        "SELECT `gold`.`daily_kpis`.`date`, (SELECT COUNT(*) FROM daily_kpis) "
        "FROM `gold`.`daily_kpis` "
        "JOIN `other`.`daily_kpis` o ON o.`date` = `gold`.`daily_kpis`.`date`"
    )
    out, replaced = restrict_to_window(
        sql,
        table=DatasetTable(schema_name="gold", table_name="daily_kpis"),
        date_column="date",
        start=date(2026, 7, 1),
        end=date(2026, 9, 1),
        dialect=Dialect.STARROCKS,
    )
    cut = (
        "(SELECT * FROM `gold`.`daily_kpis` "
        "WHERE `date` >= '2026-07-01' AND `date` < '2026-09-01')"
    )
    assert replaced == 2
    assert f"{cut} AS k" in out
    assert f"{cut} AS `daily_kpis`" in out
    assert "SELECT `daily_kpis`.`date`, (SELECT COUNT(*) FROM daily_kpis)" in out
    assert "JOIN `other`.`daily_kpis` AS o" in out


@pytest.mark.asyncio
@pytest.mark.parametrize("arm", ["control", "etchbi"])
async def test_starrocks_window_scored_identically_for_both_arms(
    arm: Literal["control", "etchbi"],
) -> None:
    scenario = window_scenario(
        period=("2026-08-01", "2026-09-01"), previous=("2026-07-01", "2026-08-01")
    )
    assert "engine" not in scenario.to_json_dict()["dataset"]
    scenario.dataset.engine = Dialect.STARROCKS
    assert scenario.to_json_dict()["dataset"]["engine"] == "starrocks"
    sql = "SELECT SUM(k.ftd) AS ftd FROM `main`.`kpis` k"
    windowed_sql = (
        "SELECT SUM(k.ftd) AS ftd FROM (SELECT * FROM `main`.`kpis` "
        "WHERE `date` >= '2026-07-01' AND `date` < '2026-09-01') AS k"
    )
    calls = []

    class RecordingPool:
        async def execute(
            self, workspace_id, connection_id, sql, *, purpose, **kwargs
        ) -> QueryResult:
            assert str(workspace_id) == scenario.dataset.workspace_id
            assert str(connection_id) == scenario.dataset.connection_id
            calls.append((purpose, sql))
            return QueryResult(rows=[{"ftd": 9}])

    observation = ArmObservation(
        arm=arm,
        scenario_id=scenario.scenario_id,
        rep=1,
        completed=True,
        designated_sql=[sql],
    )
    record = await score_observation(scenario, observation, RecordingPool())

    assert calls == [("evaluation_rescore", sql), ("evaluation_window", windowed_sql)]
    assert record.windowed_results[0].references_replaced == 1
    assert record.score.items[0].passed


def test_rows_equivalent_normalises_numbers_and_ignores_row_order() -> None:
    left = [{"a": 1, "b": "x"}, {"a": 2.0, "b": "y"}]
    right = [{"a": 2, "b": "y"}, {"a": 1.0, "b": "x"}]
    assert rows_equivalent(left, right)
    assert not rows_equivalent(left, right[:1])
    assert not rows_equivalent(left, [{"a": 1, "b": "x"}, {"a": 3, "b": "y"}])
    # Multiset: a duplicated row is not the same as a single one.
    assert not rows_equivalent([{"a": 1}, {"a": 1}], [{"a": 1}, {"a": 2}])


# --- views_within_period -----------------------------------------------------


class SqlitePool:
    """A pool over an in-memory table, so the windowed re-run really executes."""

    def __init__(self) -> None:
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.execute(
            "CREATE TABLE kpis (date TEXT, squad TEXT, ftd INTEGER, signups INTEGER)"
        )
        data = [
            ("2026-06-10", "North Hub", 7, 10),
            ("2026-07-05", "North Hub", 20, 30),
            ("2026-07-20", "South Hub", 11, 15),
            ("2026-08-03", "North Hub", 30, 40),
            ("2026-08-15", "South Hub", 13, 18),
            ("2026-09-02", "North Hub", 5, 8),
        ]
        self.db.executemany("INSERT INTO kpis VALUES (?,?,?,?)", data)
        self.statements: list[str] = []

    async def execute(
        self,
        workspace_id: uuid.UUID,
        connection_id: uuid.UUID,
        sql: str,
        *,
        purpose: str,
        **_: Any,
    ) -> QueryResult:
        self.statements.append(sql)
        rows = [
            dict(r) for r in self.db.execute(sql.replace('"main".', "main.")).fetchall()
        ]
        return QueryResult(rows=rows)


def window_scenario(
    *, period: tuple[str, str], previous: tuple[str, str] | None = None
) -> ArmScenario:
    data: dict[str, Any] = {
        "scenario_id": "w",
        "version": "v1",
        "title": "w",
        "kind": "report",
        "prompt": "report",
        "dataset": {
            "workspace_id": "11111111-1111-1111-1111-111111111111",
            "dataset_id": "56877037-634a-41f8-b54c-1c2f3211cf11",
            "connection_id": "ce218cda-d054-4d2b-b8bb-961760949cd7",
        },
        "checklist": [{"type": "views_within_period"}],
        "period": {"start": period[0], "end": period[1]},
        "table": {"schema_name": "main", "table_name": "kpis"},
    }
    if previous:
        data["previous"] = {"start": previous[0], "end": previous[1]}
    return ArmScenario.model_validate(data)


async def score_views(scenario: ArmScenario, sqls: list[str]) -> tuple[bool, list[str]]:
    pool = SqlitePool()
    executed: list[ExecutedResult] = []
    for sql in sqls:
        rows = [dict(r) for r in pool.db.execute(sql).fetchall()]
        executed.append(ExecutedResult(sql=sql, rows=rows, row_count=len(rows)))
    windowed = await run_windowed(scenario, sqls, pool)
    observation = ArmObservation(
        arm="control",
        scenario_id="w",
        rep=1,
        completed=True,
        designated_sql=sqls,
    )
    item = score_case(scenario, observation, executed, windowed).items[0]
    assert item.passed is not None
    return item.passed, item.evidence


@pytest.mark.asyncio
async def test_views_inside_the_period_pass() -> None:
    scenario = window_scenario(period=("2026-07-01", "2026-08-01"))
    passed, evidence = await score_views(
        scenario,
        [
            "SELECT squad, sum(ftd) AS ftd FROM main.kpis "
            "WHERE date >= '2026-07-01' AND date < '2026-08-01' GROUP BY squad",
            "SELECT sum(signups) AS signups FROM main.kpis "
            "WHERE date BETWEEN '2026-07-01' AND '2026-07-31'",
        ],
    )
    assert passed, evidence


@pytest.mark.asyncio
async def test_view_reading_before_the_previous_period_fails() -> None:
    """August's window includes July (its previous period), not June. Mixing the
    previous period into the selected one is caught by the reference match."""
    scenario = window_scenario(period=("2026-08-01", "2026-09-01"))
    passed, evidence = await score_views(
        scenario,
        [
            "SELECT squad, sum(ftd) AS ftd FROM main.kpis "
            "WHERE date >= '2026-08-01' AND date < '2026-09-01' GROUP BY squad",
            # reads June as well
            "SELECT squad, sum(ftd) AS ftd FROM main.kpis "
            "WHERE date >= '2026-06-01' AND date < '2026-09-01' GROUP BY squad",
        ],
    )
    assert not passed
    assert any("views reading outside the window: ['2" in e for e in evidence)
    assert any("view 2: reads outside the window" in e for e in evidence)
    assert not any("view 1: reads outside" in e for e in evidence)


@pytest.mark.asyncio
async def test_view_with_no_date_filter_fails() -> None:
    scenario = window_scenario(period=("2026-07-01", "2026-08-01"))
    passed, _ = await score_views(
        scenario, ["SELECT squad, sum(ftd) AS ftd FROM main.kpis GROUP BY squad"]
    )
    assert not passed


@pytest.mark.asyncio
async def test_previous_period_widens_the_window() -> None:
    scenario = window_scenario(
        period=("2026-08-01", "2026-09-01"), previous=("2026-07-01", "2026-08-01")
    )
    assert scenario_window(scenario) == (date(2026, 7, 1), date(2026, 9, 1))
    month_view = (
        "SELECT substr(date, 1, 7) AS month, sum(ftd) AS ftd FROM main.kpis "
        "WHERE date >= '2026-07-01' AND date < '2026-09-01' GROUP BY 1"
    )
    passed, evidence = await score_views(scenario, [month_view])
    assert passed, evidence
    # September is outside both periods.
    passed, _ = await score_views(
        scenario,
        [
            "SELECT substr(date, 1, 7) AS month, sum(ftd) AS ftd FROM main.kpis "
            "WHERE date >= '2026-07-01' GROUP BY 1"
        ],
    )
    assert not passed


@pytest.mark.asyncio
async def test_view_through_alias_and_cte_is_rewritten_and_checked() -> None:
    scenario = window_scenario(period=("2026-07-01", "2026-08-01"))
    cte_view = (
        "WITH july AS (SELECT squad, ftd FROM main.kpis k "
        "WHERE k.date >= '2026-06-01') "
        "SELECT squad, sum(ftd) AS ftd FROM july GROUP BY squad"
    )
    passed, _ = await score_views(scenario, [cte_view])
    assert not passed


@pytest.mark.asyncio
async def test_failed_windowed_rerun_fails_the_check() -> None:
    scenario = window_scenario(period=("2026-07-01", "2026-08-01"))
    sql = "SELECT sum(nope) FROM main.kpis"
    windowed = await run_windowed(scenario, [sql], SqlitePool())
    assert windowed[0].error
    observation = ArmObservation(
        arm="control", scenario_id="w", rep=1, completed=True, designated_sql=[sql]
    )
    as_written = [ExecutedResult(sql=sql, rows=[{"s": 1}], row_count=1)]
    item = score_case(scenario, observation, as_written, windowed).items[0]
    assert item.passed is False
    assert "windowed re-run failed" in " ".join(item.evidence)


@pytest.mark.asyncio
async def test_view_without_a_dataset_table_reference_fails() -> None:
    # Nothing to cut means equal rows prove nothing, so the view must not pass.
    scenario = window_scenario(period=("2026-07-01", "2026-08-01"))
    sql = "SELECT 1 AS n"
    windowed = await run_windowed(scenario, [sql], SqlitePool())
    assert windowed[0].references_replaced == 0
    observation = ArmObservation(
        arm="control", scenario_id="w", rep=1, completed=True, designated_sql=[sql]
    )
    executed = [ExecutedResult(sql=sql, rows=[{"n": 1}], row_count=1)]
    item = score_case(scenario, observation, executed, windowed).items[0]
    assert item.passed is False
    assert "no reference to the dataset table" in " ".join(item.evidence)


def test_missing_windowed_results_fail_visibly() -> None:
    scenario = window_scenario(period=("2026-07-01", "2026-08-01"))
    sql = "SELECT 1 AS n"
    observation = ArmObservation(
        arm="control", scenario_id="w", rep=1, completed=True, designated_sql=[sql]
    )
    executed = [ExecutedResult(sql=sql, rows=[{"n": 1}], row_count=1)]
    item = score_case(scenario, observation, executed).items[0]
    assert item.passed is False
    assert "not recorded" in item.evidence[0]


def test_no_view_sql_fails() -> None:
    scenario = window_scenario(period=("2026-07-01", "2026-08-01"))
    observation = ArmObservation(arm="control", scenario_id="w", rep=1, completed=False)
    assert score_case(scenario, observation, []).items[0].passed is False


def test_views_within_period_requires_a_period() -> None:
    with pytest.raises(ValueError, match="requires period"):
        ArmScenario.model_validate(
            {
                "scenario_id": "w",
                "version": "v1",
                "title": "w",
                "kind": "report",
                "prompt": "p",
                "dataset": {
                    "workspace_id": "w",
                    "dataset_id": "d",
                    "connection_id": "c",
                },
                "checklist": [{"type": "views_within_period"}],
            }
        )


def test_the_window_includes_the_equal_length_previous_period_by_default() -> None:
    """A view compares the selected period with the previous one, so reading that
    previous period is inside the window even when the scenario does not declare it."""
    july = window_scenario(period=("2026-07-01", "2026-08-01"))
    assert scenario_window(july) == (date(2026, 6, 1), date(2026, 8, 1))
    summer = window_scenario(period=("2026-06-01", "2026-09-01"))
    assert scenario_window(summer) == (date(2026, 3, 1), date(2026, 9, 1))


def test_postgres_window_tracks_the_physical_source_even_with_a_cte_shadow() -> None:
    sql = (
        "WITH kpis AS (SELECT date FROM main.kpis), "
        "unused AS (SELECT * FROM main.kpis) "
        "SELECT main.kpis.date, (SELECT COUNT(*) FROM kpis) "
        "FROM main.kpis JOIN other.kpis o ON o.date = main.kpis.date"
    )
    out, replaced = restrict_to_window(
        sql,
        table=TABLE,
        date_column="date",
        start=date(2026, 7, 1),
        end=date(2026, 9, 1),
    )
    assert replaced == 2 and out.count("2026-07-01") == 2
    assert "SELECT kpis.date, (SELECT count(*) FROM kpis)" in out
    assert "JOIN other.kpis AS o ON o.date = kpis.date" in out
