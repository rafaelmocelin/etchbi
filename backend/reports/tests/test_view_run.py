"""run_view: slots filled for the window, views without slots run as written."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime

import pytest

from backend.query.dialect import Dialect
from backend.query.period_slots import PeriodSlotError, PeriodWindow, resolve_window
from backend.query.predicate_injector import Predicate
from backend.reports.view_run import (
    ViewSource,
    anchor_date,
    effective_window,
    run_view,
    view_compares_periods,
    view_has_slots,
    window_from_label,
)

WS = uuid.uuid4()
CONN = uuid.uuid4()
DATASET = uuid.uuid4()

SLOT_SQL = (
    "SELECT SUM(x) FILTER (WHERE d >= {{period_start}} AND d < {{period_end}}) AS cur, "
    "SUM(x) FILTER (WHERE d >= {{previous_start}} AND d < {{previous_end}}) AS prev "
    'FROM "public"."t"'
)


@dataclass
class View:
    sql: str
    statements: list[dict[str, object]] | None = None
    period_default: dict[str, object] | None = None


@dataclass
class Result:
    rows: list[dict[str, object]]


@dataclass
class FakePool:
    executed: list[str] = field(default_factory=list)

    async def execute(self, workspace_id, connection_id, sql, **kwargs):  # noqa: ANN001
        self.executed.append(sql)
        return Result(rows=[{"cur": 2, "prev": 1}])


def run(coro):  # noqa: ANN001
    return asyncio.run(coro)


def make_run(view: ViewSource, pool: FakePool, **kwargs):  # noqa: ANN003
    return run(
        run_view(
            view,
            workspace_id=WS,
            connection_id=CONN,
            dataset_id=DATASET,
            pool=pool,
            anchor=kwargs.pop("anchor", date(2026, 9, 14)),
            purpose="test",
            **kwargs,
        )
    )


def test_default_period_is_resolved_on_the_anchor_and_filled() -> None:
    pool = FakePool()
    view = View(SLOT_SQL, period_default={"kind": "preset", "preset": "last_month"})
    result = make_run(view, pool)
    assert result.period_applies is True
    assert result.window == PeriodWindow(
        date(2026, 8, 1), date(2026, 9, 1), date(2026, 7, 1), date(2026, 8, 1)
    )
    assert "DATE '2026-08-01'" in pool.executed[0]
    assert "DATE '2026-07-01'" in pool.executed[0]
    assert "{{" not in pool.executed[0]
    assert result.executed_sql == pool.executed[0]
    assert result.rows == [{"cur": 2, "prev": 1}]


def test_a_given_window_wins_over_the_default() -> None:
    pool = FakePool()
    view = View(SLOT_SQL, period_default={"kind": "preset", "preset": "last_month"})
    window = resolve_window(
        {"kind": "fixed", "start": "2026-03-01", "end": "2026-04-01"},
        date(2026, 9, 14),
    )
    result = make_run(view, pool, window=window)
    assert result.window == window
    assert "DATE '2026-03-01'" in pool.executed[0]
    assert "DATE '2026-02-01'" in pool.executed[0]


def test_a_view_without_slots_runs_as_written() -> None:
    pool = FakePool()
    sql = 'SELECT operator, COUNT(*) FROM "public"."t" GROUP BY 1'
    view = View(sql, period_default={"kind": "preset", "preset": "last_month"})
    assert view_has_slots(view) is False
    result = make_run(view, pool)
    assert result.period_applies is False
    assert result.window is None
    assert pool.executed == [sql]


def test_a_view_without_slots_does_not_need_an_anchor() -> None:
    pool = FakePool()
    result = make_run(View("SELECT 1 FROM t"), pool, anchor=None)
    assert result.period_applies is False


def test_an_unknown_slot_is_an_error_naming_it() -> None:
    pool = FakePool()
    view = View(
        "SELECT {{period_begin}} FROM t",
        period_default={"kind": "fixed", "start": "2026-08-01", "end": "2026-09-01"},
    )
    with pytest.raises(PeriodSlotError, match="period_begin"):
        make_run(view, pool)
    assert pool.executed == []


def test_a_preset_without_an_anchor_is_an_error_not_a_guess() -> None:
    view = View(SLOT_SQL, period_default={"kind": "preset", "preset": "last_month"})
    with pytest.raises(PeriodSlotError, match="latest data date"):
        make_run(view, FakePool(), anchor=None)


def test_a_fixed_period_does_not_need_an_anchor() -> None:
    pool = FakePool()
    view = View(
        SLOT_SQL,
        period_default={"kind": "fixed", "start": "2026-08-01", "end": "2026-09-01"},
    )
    assert make_run(view, pool, anchor=None).period_applies is True


def test_slots_without_any_period_are_an_error() -> None:
    with pytest.raises(PeriodSlotError, match="no period"):
        effective_window(View(SLOT_SQL), anchor=date(2026, 9, 14))


def test_every_statement_of_a_recipe_is_filled() -> None:
    pool = FakePool()
    view = View(
        SLOT_SQL,
        statements=[
            {"name": "comparison", "sql": "SELECT {{previous_start}}::date AS d"}
        ],
        period_default={"kind": "fixed", "start": "2026-08-01", "end": "2026-09-01"},
    )
    result = make_run(view, pool)
    assert set(result.rows_by_statement) == {"primary", "comparison"}
    assert pool.executed[1] == "SELECT DATE '2026-07-01'::date AS d"


def test_anchor_date_is_the_utc_calendar_day() -> None:
    assert anchor_date(datetime(2026, 9, 14, 23, 30, tzinfo=UTC)) == date(2026, 9, 14)
    assert anchor_date(None) is None


def test_window_from_a_reading_label() -> None:
    label = {
        "written_at": "2026-09-20T10:00:00+00:00",
        "period_start": "2026-08-01",
        "period_end": "2026-09-01",
        "previous_start": "2026-07-01",
        "previous_end": "2026-08-01",
        "filters": [],
    }
    assert window_from_label(label) == PeriodWindow(
        date(2026, 8, 1), date(2026, 9, 1), date(2026, 7, 1), date(2026, 8, 1)
    )
    assert window_from_label(None) is None
    assert window_from_label({"period_start": "bad"}) is None


def test_a_view_compares_only_when_its_sql_reads_the_previous_period() -> None:
    period_only = (
        'SELECT SUM(x) FROM "public"."t" '
        "WHERE d >= {{period_start}} AND d < {{period_end}}"
    )
    previous_only_end = "SELECT 1 WHERE d < {{previous_end}}"
    recipe: list[dict[str, object]] = [
        {"name": "prior", "sql": "SELECT 1 WHERE d >= {{previous_start}}"}
    ]

    assert view_compares_periods(View(SLOT_SQL)) is True
    assert view_compares_periods(View(previous_only_end)) is True
    assert view_compares_periods(View(period_only)) is False
    assert view_compares_periods(View("SELECT 1")) is False
    # A later statement of the recipe counts too.
    assert view_compares_periods(View(period_only, statements=recipe)) is True


@dataclass
class BreakdownView:
    sql: str
    breakdown: dict[str, object] | None
    statements: list[dict[str, object]] | None = None
    period_default: dict[str, object] | None = None


BREAKDOWN: dict[str, object] = {
    "options": [{"column": "region"}, {"column": "operator"}],
    "default": "region",
}


def test_the_breakdown_default_is_filled_when_no_choice_is_given() -> None:
    pool = FakePool()
    view = BreakdownView(
        "SELECT {{breakdown}}, COUNT(*) FROM t GROUP BY {{breakdown}}", BREAKDOWN
    )
    result = make_run(view, pool)
    assert pool.executed == ['SELECT "region", COUNT(*) FROM t GROUP BY "region"']
    # A breakdown alone does not make a view follow the period.
    assert result.period_applies is False
    assert view_has_slots(view) is False


def test_the_chosen_breakdown_is_filled_alongside_the_period() -> None:
    pool = FakePool()
    view = BreakdownView(
        "SELECT {{breakdown}}, SUM(x) FROM t WHERE d >= {{period_start}} "
        "AND d < {{period_end}} GROUP BY 1",
        BREAKDOWN,
        period_default={"kind": "fixed", "start": "2026-08-01", "end": "2026-09-01"},
    )
    result = make_run(view, pool, breakdown="operator")
    assert result.period_applies is True
    assert '"operator"' in pool.executed[0]
    assert "DATE '2026-08-01'" in pool.executed[0]


def test_a_breakdown_choice_that_is_not_declared_is_a_slot_error() -> None:
    view = BreakdownView("SELECT {{breakdown}} FROM t", BREAKDOWN)
    with pytest.raises(PeriodSlotError):
        make_run(view, FakePool(), breakdown="brand")


def test_starrocks_view_fills_slots_and_filters_each_statement() -> None:
    pool = FakePool()
    sql = (
        "SELECT {{breakdown}}, COUNT(*) FROM `gold`.`t` AS k "
        "WHERE day >= {{period_start}} AND day < {{period_end}} GROUP BY 1"
    )
    view = BreakdownView(
        sql,
        BREAKDOWN,
        statements=[
            {"name": "comparison", "sql": "SELECT COUNT(*) FROM `gold`.`t` AS c"}
        ],
        period_default={"kind": "preset", "preset": "last_month"},
    )
    result = make_run(
        view,
        pool,
        breakdown="operator",
        table_name="t",
        schema_name="gold",
        dialect=Dialect.STARROCKS,
        filter_predicates=[Predicate(column="region", op="=", value="North")],
    )

    assert result.period_applies
    assert result.applied_columns == ("region",)
    assert result.window and result.window.start == date(2026, 8, 1)
    assert "`operator`" in pool.executed[0]
    assert "2026-08-01" in pool.executed[0]
    assert "`k`.`region` = 'North'" in pool.executed[0]
    assert "`c`.`region` = 'North'" in pool.executed[1]
    assert view.sql == sql
    for statement in pool.executed:
        Dialect.STARROCKS.check(statement)


@pytest.mark.parametrize(
    ("rows", "limit", "expected", "retained"),
    [
        ([], 200, None, 0),
        ([{"amount": 1}], 200, "complete", 1),
        ([{"amount": 1}] * 200, 200, "preview", 200),
        ([{"amount": 1}] * 3, 3, "preview", 3),
        ([{"amount": 1}, {"amount": "a" * 999_999}], 200, "preview", 1),
        ([dict.fromkeys(map(str, range(200)), 1)] * 100, 100, "preview", 100),
    ],
    ids=["empty", "complete", "at-cap", "older-limit", "byte-cap", "wide"],
)
def test_only_complete_generated_tables_can_support_detail_totals(
    rows, limit, expected, retained
) -> None:
    from backend.imports import FILE_REPORT_VERSION

    class Detail(View):
        skill_version = FILE_REPORT_VERSION
        widget_spec = {"source_values": True, "widget": "tabular"}

    class Pool(FakePool):
        async def execute(self, *args, **kwargs):
            return Result(rows=rows)

    sql = f"SELECT * FROM facts ORDER BY ctid LIMIT {limit}"
    result = make_run(Detail(sql), Pool())
    assert result.detail_coverage == expected
    assert len(result.rows) == retained
    assert make_run(View(sql), Pool()).detail_coverage is None
