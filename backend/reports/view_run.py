"""Execute a report view: the one place its SQL is filled and run (ADR 0024).

A report view's SQL carries period slots. Every surface that runs one (tile
data, hydration previews, the refresh engine, publish readiness and published
refresh, CSV export, and the answer loop's own acceptance check) goes through
`run_view`, so a view with slots can never reach the database unfilled and the
period is always resolved the same way: the window passed in, else the view's
default period on the Dataset's latest data date.

A view whose SQL has no slots runs exactly as written and reports
`period_applies=False`: the Period control does not touch it. Population filters
are passed in as predicates and injected into every SELECT that reads the Dataset
table; a column the view's own SQL already constrains is left alone and reported
in `constrained_columns`. Nothing here ever removes or rewrites a condition the
model wrote.

No model call happens here.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Literal, Protocol

from backend.imports import FILE_REPORT_VERSION
from backend.query.breakdown_slots import fill_breakdown
from backend.query.dialect import Dialect
from backend.query.period_slots import (
    FixedPeriod,
    PeriodSlotError,
    PeriodWindow,
    PresetPeriod,
    fill_slots,
    parse_period_spec,
    period_slots_in,
    resolve_window,
)
from backend.query.population_filters import apply_population_filters
from backend.query.predicate_injector import Predicate
from backend.reports.result_cache import bounded_rows, detail_limit
from backend.shared.errors import PredicateInjectionError

#: The name of a view's own SQL among its statements. Mirrors
#: `pin_refresh.widget_data_mapper.PRIMARY_STATEMENT` (a test pins the two
#: together); duplicated because importing that module here would cycle through
#: `pin_refresh`, whose engine runs views through this one.
PRIMARY_STATEMENT = "primary"

__all__ = [
    "PRIMARY_STATEMENT",
    "EditableView",
    "SupportsViewPool",
    "ReportEditToApply",
    "ViewChange",
    "ViewFilterError",
    "ViewRun",
    "ViewSource",
    "ViewToPublish",
    "anchor_date",
    "effective_window",
    "run_view",
    "view_breakdown",
    "view_has_slots",
    "view_statements",
    "window_from_label",
]


class SupportsViewPool(Protocol):
    async def execute(
        self,
        workspace_id: uuid.UUID,
        connection_id: uuid.UUID,
        sql: str,
        *,
        purpose: str,
        dataset_id: uuid.UUID | None = None,
        conversation_id: uuid.UUID | None = None,
    ) -> object: ...


class ViewSource(Protocol):
    """What `run_view` reads of a view: a `StoredPin` has all of it."""

    @property
    def sql(self) -> str: ...

    @property
    def statements(self) -> list[dict[str, object]] | None: ...

    @property
    def period_default(self) -> dict[str, object] | None: ...


@dataclass(frozen=True, slots=True)
class ViewToPublish:
    """One accepted view: SQL as the model wrote it, plus its default-period run."""

    title: str
    sql: str
    reading: str
    chart: Mapping[str, object] | None
    rows: list[dict[str, object]]
    #: The view's breakdown declaration, as stored (`BreakdownSpec.as_json`).
    breakdown: dict[str, object] | None = None
    source_id: str | None = None


@dataclass(frozen=True, slots=True)
class EditableView:
    """A view already on the report, as `edit_report` reads it."""

    view_id: str
    title: str
    sql: str
    reading: str
    #: The chart suggestion that redraws the view's current widget.
    chart: Mapping[str, object] | None = None
    #: The view's breakdown declaration, if it has one.
    breakdown: dict[str, object] | None = None


@dataclass(frozen=True, slots=True)
class ViewChange:
    """One accepted change of an edit.

    `add` carries `title`, `sql`, `reading`; `update` carries `view_id` and only
    the fields that change; `remove` carries `view_id`. `rows` are the rows of
    the run for the edit's window, present when the change ran SQL (an add, an
    update that gives `sql`, `chart` or `title`), `None` otherwise.
    """

    action: Literal["add", "update", "remove"]
    view_id: str | None = None
    title: str | None = None
    sql: str | None = None
    reading: str | None = None
    chart: Mapping[str, object] | None = None
    rows: list[dict[str, object]] | None = None
    #: The breakdown declaration an add or update gives (`None` when it gives none).
    breakdown: dict[str, object] | None = None
    source_id: str | None = None


@dataclass(frozen=True, slots=True)
class ReportEditToApply:
    """An accepted `edit_report` call, in submitted order.

    `window` is the window every run used: the new period's, else the report's
    current default period's. `period` is set only when the edit changes it.
    """

    changes: list[ViewChange]
    window: PeriodWindow
    period: FixedPeriod | PresetPeriod | None = None
    title: str | None = None


@dataclass(frozen=True, slots=True)
class ViewRun:
    rows: list[dict[str, object]]
    rows_by_statement: dict[str, list[dict[str, object]]]
    #: The SQL that actually ran, by statement name (slots filled).
    executed_statements: dict[str, str]
    #: The window the slots were filled for; `None` when the SQL has no slots.
    window: PeriodWindow | None
    period_applies: bool
    #: Population filter columns injected into the view's primary statement.
    applied_columns: tuple[str, ...] = ()
    #: Filter columns the view's own SQL already constrains (left alone).
    constrained_columns: tuple[str, ...] = ()
    #: Filter columns no SELECT of the primary statement could take.
    skipped_columns: tuple[str, ...] = ()
    #: Only a generated file detail table carries evidence of complete rows.
    detail_coverage: Literal["complete", "preview"] | None = None

    @property
    def executed_sql(self) -> str:
        return self.executed_statements[PRIMARY_STATEMENT]


class ViewFilterError(Exception):
    """A population filter could not be applied to the view's filled SQL."""

    def __init__(self, message: str, filled_sql: str):
        super().__init__(message)
        self.filled_sql = filled_sql


def view_statements(view: ViewSource) -> list[tuple[str, str]]:
    """The named SQL a view re-runs, as `(name, sql)` in execution order.

    A view with no recorded recipe is a single statement over `sql`; a recorded
    recipe always keeps `sql` as its primary.
    """
    recorded = view.statements
    if not recorded:
        return [(PRIMARY_STATEMENT, view.sql)]
    resolved: list[tuple[str, str]] = [(PRIMARY_STATEMENT, view.sql)]
    for statement in recorded:
        name = statement.get("name")
        sql = statement.get("sql")
        if isinstance(name, str) and isinstance(sql, str) and name != PRIMARY_STATEMENT:
            resolved.append((name, sql))
    return resolved


def view_has_slots(view: ViewSource) -> bool:
    """Whether the view follows the Period control (has a period slot)."""
    return any(period_slots_in(sql) for _name, sql in view_statements(view))


def view_breakdown(view: object) -> dict[str, object] | None:
    """The view's breakdown declaration, if it has one (see `breakdown_slots`)."""
    raw = getattr(view, "breakdown", None)
    return raw if isinstance(raw, dict) else None


def view_compares_periods(view: ViewSource) -> bool:
    """Whether the view's SQL reads the previous period.

    That is, it uses `previous_start` or `previous_end`.

    A view with period slots only, or none at all, does not compare: what the
    Period control shows beside the selected period is the view's own choice.
    """
    compared = {"previous_start", "previous_end"}
    return any(period_slots_in(sql) & compared for _name, sql in view_statements(view))


def anchor_date(latest_data_date: datetime | date | None) -> date | None:
    """The Dataset's latest data date as a calendar date (UTC), or `None`."""
    if latest_data_date is None:
        return None
    if isinstance(latest_data_date, datetime):
        return latest_data_date.astimezone(UTC).date()
    return latest_data_date


def effective_window(
    view: ViewSource,
    *,
    anchor: date | None,
    window: PeriodWindow | None = None,
) -> PeriodWindow:
    """The window to fill: the one given, else the view's default period."""
    if window is not None:
        return window
    if view.period_default is None:
        raise PeriodSlotError(
            "This view's SQL uses period slots but it has no period to fill them with."
        )
    spec = parse_period_spec(view.period_default)
    if spec.kind == "preset" and anchor is None:
        raise PeriodSlotError(
            "A relative period needs the Dataset's latest data date, which is "
            "not known yet. Use a fixed period."
        )
    return resolve_window(spec, anchor or date.min)


async def run_view(
    view: ViewSource,
    *,
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    dataset_id: uuid.UUID | None,
    pool: SupportsViewPool,
    anchor: date | None,
    purpose: str,
    window: PeriodWindow | None = None,
    table_name: str | None = None,
    schema_name: str | None = None,
    filter_predicates: Sequence[Predicate] = (),
    conversation_id: uuid.UUID | None = None,
    transform: Callable[[str], str] | None = None,
    breakdown: str | None = None,
    dialect: Dialect = Dialect.POSTGRESQL,
) -> ViewRun:
    """Fill the slots for `window` and run every statement of the view.

    `window` defaults to the view's `period_default` resolved on `anchor` (the
    Dataset's latest data date). Raises `PeriodSlotError` for an unknown slot or
    an unresolvable period, and whatever the pool raises for unsafe or failing
    SQL; `ViewFilterError` when a population filter cannot be injected.
    `transform` is applied to each statement after its slots are filled (the
    answer loop uses it for the date/interval cast it gives every query).
    `breakdown` is the column the reader chose for the view's `{{breakdown}}`
    slot; `None` fills the declared default. A choice that is not declared
    raises `BreakdownSlotError` (a `PeriodSlotError`).
    `schema_name` identifies the Dataset database when applying StarRocks filters.
    """
    declared = view_breakdown(view)
    statements = [
        (name, fill_breakdown(sql, declared, breakdown, dialect=dialect))
        for name, sql in view_statements(view)
    ]
    has_slots = any(period_slots_in(sql) for _name, sql in statements)
    resolved: PeriodWindow | None = None
    if has_slots:
        resolved = effective_window(view, anchor=anchor, window=window)

    rows_by_statement: dict[str, list[dict[str, object]]] = {}
    executed: dict[str, str] = {}
    applied: tuple[str, ...] = ()
    constrained: tuple[str, ...] = ()
    skipped: tuple[str, ...] = ()
    coverage: Literal["complete", "preview"] | None = None
    for name, sql in statements:
        filled = fill_slots(sql, resolved) if resolved is not None else sql
        if transform is not None:
            filled = transform(filled)
        if filter_predicates:
            if table_name is None:
                raise ValueError("run_view needs `table_name` to apply filters.")
            try:
                application = apply_population_filters(
                    filled,
                    filter_predicates,
                    table_name=table_name,
                    schema_name=schema_name,
                    dialect=dialect,
                )
            except PredicateInjectionError as exc:
                raise ViewFilterError(str(exc), filled) from exc
            executed[name] = application.sql
            if name == PRIMARY_STATEMENT:
                applied = application.applied
                constrained = application.constrained
                skipped = application.skipped
        else:
            executed[name] = filled.strip().removesuffix(";").strip()
        result = await pool.execute(
            workspace_id,
            connection_id,
            executed[name],
            purpose=purpose,
            dataset_id=dataset_id,
            conversation_id=conversation_id,
        )
        raw_rows = getattr(result, "rows", [])
        rows = [dict(row) for row in raw_rows]
        if (
            name == PRIMARY_STATEMENT
            and getattr(view, "skill_version", None) == FILE_REPORT_VERSION
        ):
            widget = getattr(view, "widget_spec", {})
            if widget.get("source_values"):
                detail = widget.get("widget") == "tabular"
                before = len(rows)
                rows = bounded_rows(rows, detail_preview=detail)
                if detail and rows:
                    # There is no lookahead beyond the stored LIMIT. A result
                    # exactly at that limit or shortened by the cache is a
                    # preview. Unknown or older SQL shapes stay conservative.
                    cap = detail_limit(len(rows[0]))
                    complete = (
                        before == len(rows) < cap
                        and sql.endswith(f" ORDER BY ctid LIMIT {cap}")
                    )
                    coverage = "complete" if complete else "preview"
        rows_by_statement[name] = rows
    return ViewRun(
        rows=rows_by_statement[PRIMARY_STATEMENT],
        rows_by_statement=rows_by_statement,
        executed_statements=executed,
        window=resolved,
        period_applies=resolved is not None,
        applied_columns=applied,
        constrained_columns=constrained,
        skipped_columns=skipped,
        detail_coverage=coverage,
    )


def window_from_label(label: Mapping[str, object] | None) -> PeriodWindow | None:
    """The window a Reading was written for, from a pin's `reading_label`."""
    if not isinstance(label, Mapping):
        return None
    try:
        return PeriodWindow(
            start=date.fromisoformat(str(label["period_start"])),
            end=date.fromisoformat(str(label["period_end"])),
            previous_start=date.fromisoformat(str(label["previous_start"])),
            previous_end=date.fromisoformat(str(label["previous_end"])),
        )
    except (KeyError, ValueError):
        return None
