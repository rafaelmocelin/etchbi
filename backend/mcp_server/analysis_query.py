"""Data-only MCP requests and their single-Dataset, refreshable SELECTs."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from backend.drift.classifier import public_drift_from_summary
from backend.query.dialect import Dialect
from backend.query.period_slots import FixedPeriod, resolve_window, slots_in
from backend.query.predicate_injector import Predicate


class AnalysisError(ValueError):
    """A mechanical error whose message is safe to send to the caller."""


class _Input(BaseModel, extra="forbid"):
    pass


_Name = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[^\x00]+$")]
_Day = Annotated[str, Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")]


class Describe(_Input):
    dataset_id: UUID = Field(description="Use the dataset_id from list_datasets.")


class _DateRange(_Input):
    start: _Day
    end: _Day

    def period(self) -> dict[str, object]:
        try:
            start = date.fromisoformat(self.start)
            end = date.fromisoformat(self.end) + timedelta(days=1)
            period = FixedPeriod(start=start, end=end)
            resolve_window(period, end)  # Also needs a representable previous period.
        except (ValueError, OverflowError):
            raise AnalysisError(
                "Use valid dates in order, including both days."
            ) from None
        if (end - start).days > 366:
            raise AnalysisError("Choose a date range of at most 366 days.")
        return period.model_dump(mode="json")


class _Filter(_Input):
    column: _Name
    values: list[_Name] = Field(min_length=1, max_length=20)


class Selection(Describe):
    date_range: _DateRange | None = Field(
        default=None,
        description="Required when there is a reporting_date. Both dates are "
        "inclusive (YYYY-MM-DD), up to 366 days.",
    )
    filters: list[_Filter] = Field(
        default_factory=list,
        max_length=3,
        description="Exact category values. Match any listed value per column, "
        "and all selected columns. Omit for all categories.",
    )


class _Count(_Input):
    op: Literal["count"]


class _Sum(_Input):
    op: Literal["sum"]
    column: _Name


class _Ratio(_Input):
    op: Literal["ratio"]
    numerator: _Name
    denominator: _Name


class Query(_Input):
    measures: list[_Count | _Sum | _Ratio] = Field(
        min_length=1,
        max_length=6,
        description="Count rows, sum a number column, or divide two sums "
        "(numerator / denominator, null for a zero denominator or missing input).",
    )
    group_by: list[_Name] = Field(
        default_factory=list,
        max_length=2,
        description="Category or date columns. Dates group by day. Omit for totals.",
    )


class Analyze(Selection, Query):
    pass


@dataclass(frozen=True)
class Source:
    """Only the current, workspace-scoped Dataset can supply these facts."""

    connection_id: UUID
    engine: str
    schema_name: str
    table_name: str
    schema_version: str
    semantic_layer: dict[str, object]
    drift_summary: dict[str, object] | None
    file_revision: str | None

    @property
    def dialect(self) -> Dialect:
        return Dialect.of(self)

    @property
    def relation(self) -> str:
        return self.dialect.relation(self.schema_name, self.table_name)


def _kind(data_type: str) -> str | None:
    # Catalog types can include a precision, scale or character limit.
    name = re.sub(r"\(\d+(?:,\s*\d+)?\)", "", data_type.lower())
    if name in {
        "smallint",
        "integer",
        "bigint",
        "numeric",
        "decimal",
        "real",
        "double precision",
        "tinyint",
        "int",
        "largeint",
        "float",
        "double",
    }:
        return "number"
    if name in {"text", "character varying", "character", "varchar", "char", "string"}:
        return "category"
    if name in {
        "date",
        "datetime",
        "timestamp",
        "timestamp with time zone",
        "timestamp without time zone",
    }:
        return "date"
    return None


@dataclass(frozen=True)
class Fields:
    kinds: dict[str, str]
    reporting_date: str | None

    def require(self, name: str, *allowed: str) -> None:
        if self.kinds.get(name) not in allowed:
            raise AnalysisError(
                f"Choose a {' or '.join(allowed)} column from describe_dataset."
            )


def available_fields(source: Source, catalog: list[dict[str, object]]) -> Fields:
    """Intersect actual readable columns with approved, non-stale definitions."""
    layer = source.semantic_layer
    drift = public_drift_from_summary(source.drift_summary, current_column_names=[])
    excluded = set(drift.destructive + drift.modifying)
    approved: set[str] = set()
    columns = layer.get("columns")
    for column in columns if isinstance(columns, list) else []:
        if not isinstance(column, dict) or not isinstance(
            name := column.get("name"), str
        ):
            continue
        if (
            column.get("approved", True) is not True
            or column.get("freshness") == "stale"
            or column.get("drift_status")
        ):
            excluded.add(name)
        else:
            approved.add(name)
    kinds = {
        name: kind
        for row in catalog
        if isinstance(name := row.get("name"), str)
        and name in approved
        and name not in excluded
        and 0 < len(name) <= 128
        and not slots_in(name)
        and (kind := _kind(str(row.get("data_type"))))
    }
    if not kinds:
        raise AnalysisError("Ask an admin to review the Dataset's approved columns.")
    table = layer.get("table")
    main = table.get("canonical_timestamp") if isinstance(table, dict) else None
    main = main or layer.get("default_time_dimension")
    dates = [name for name, kind in kinds.items() if kind == "date"]
    if not main and len(dates) == 1:
        main = dates[0]
    return Fields(kinds, main if isinstance(main, str) and main in dates else None)


@dataclass(frozen=True)
class Recipe:
    sql: str
    period_default: dict[str, object] | None = None
    statements: None = None
    # Extra sums and their private aliases exist only for interactive analysis.
    rate_columns: tuple[tuple[str, str], ...] = ()


def date_bounds(source: Source, column: str) -> Recipe:
    day = source.dialect.identifier(column)
    return Recipe(
        f"SELECT CAST(MIN({day}) AS DATE) AS first_day, "
        f"CAST(MAX({day}) AS DATE) AS last_day FROM {source.relation}"
    )


def measure_keys(query: Query) -> dict[str, str]:
    """Result keys and formats, shared by the SQL, response and saved widgets."""
    formats: dict[str, str] = {}
    for measure in query.measures:
        if isinstance(measure, _Count):
            key = "row_count"
        elif isinstance(measure, _Sum):
            key = measure.column
        else:
            key = f"{measure.numerator}_per_{measure.denominator}"
            if len(key.encode()) > 63:  # PostgreSQL truncates longer aliases.
                key = f"ratio_{len(formats) + 1}"
        if key in formats or key in query.group_by:
            raise AnalysisError("Choose distinct measures and grouping columns.")
        formats[key] = "percent" if isinstance(measure, _Ratio) else "number"
    return formats


def aggregate(
    source: Source, fields: Fields, selection: Selection, query: Query
) -> Recipe:
    dialect = source.dialect
    quote = dialect.identifier
    if len(set(query.group_by)) != len(query.group_by):
        raise AnalysisError("Choose distinct grouping columns.")
    groups = []
    for name in query.group_by:
        fields.require(name, "category", "date")
        expr = quote(name)
        if fields.kinds[name] == "date":
            expr = f"CAST({expr} AS DATE)"
        groups.append(f"{expr} AS {quote(name)}")

    def total(name: str) -> str:
        fields.require(name, "number")
        return f"SUM({quote(name)})"

    def complete_sum(name: str) -> str:
        # Never divide totals drawn from different populations when SUM skips NULLs.
        return f"CASE WHEN COUNT({quote(name)}) = COUNT(*) THEN {total(name)} END"

    columns = groups.copy()
    formats = measure_keys(query)
    for key, measure in zip(formats, query.measures, strict=True):
        if isinstance(measure, _Count):
            expr = "COUNT(*)"
        elif isinstance(measure, _Sum):
            expr = total(measure.column)
        else:
            expr = (
                f"{complete_sum(measure.numerator)}{dialect.adapter.numeric_cast} "
                f"/ NULLIF({complete_sum(measure.denominator)}, 0)"
            )
        columns.append(f"{expr} AS {quote(key)}")

    # Take both components from the same snapshot and grouping as the ratio.
    components: dict[str, str] = {}
    if isinstance(query, Analyze):
        used = {k.casefold() for k in [*query.group_by, *formats]}
        for measure in query.measures:
            if not isinstance(measure, _Ratio):
                continue
            for name in (measure.numerator, measure.denominator):
                if name in components:
                    continue
                alias = f"__rate_{len(components)}"
                while alias in used:
                    alias += "_"
                components[name] = alias
                columns.append(f"{complete_sum(name)} AS {quote(alias)}")
    sql = f"SELECT {', '.join(columns)} FROM {source.relation}"
    predicates = []
    for item in selection.filters:
        fields.require(item.column, "category")
        predicates.append(Predicate(item.column, "in", values=tuple(item.values)))
    if predicates:
        # The adapter writes typed literal nodes. Only append the server's date
        # slots after rendering the closed SELECT through its native parser.
        filtered = dialect.adapter.inject_predicates(
            sql,
            predicates,
            schema_name=source.schema_name,
            table_name=source.table_name,
        )
        if filtered.skipped_columns:
            raise AnalysisError("Choose category filters from describe_dataset.")
        sql = filtered.rewritten_sql
    if slots_in(sql):
        raise AnalysisError("Choose categories without reserved period placeholders.")
    period = None
    if fields.reporting_date:
        if selection.date_range is None:
            raise AnalysisError("Supply date_range with inclusive start and end dates.")
        period = selection.date_range.period()
        day = quote(fields.reporting_date)
        sql += " AND " if predicates else " WHERE "
        sql += f"{day} >= {{{{period_start}}}} AND {day} < {{{{period_end}}}}"
    elif selection.date_range:
        raise AnalysisError("This Dataset has no available reporting date.")
    if groups:
        positions = "1" if len(groups) == 1 else "1, 2"
        order = positions
        if len(groups) == 1 and fields.kinds[query.group_by[0]] == "category":
            order = f"2 DESC{dialect.adapter.null_order}, 1"
        sql += f" GROUP BY {positions} ORDER BY {order}"
    else:
        # An empty period has no result, even for COUNT or an ungrouped SUM.
        sql += " HAVING COUNT(*) > 0"
    return Recipe(sql, period, rate_columns=tuple(components.items()))
