"""Data-only MCP requests and their single-Dataset, refreshable SELECTs."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Annotated, Literal
from uuid import UUID

import sqlglot
from pydantic import BaseModel, Field
from sqlglot import exp
from sqlglot.errors import SqlglotError

from backend.drift.classifier import public_drift_from_summary
from backend.query.dialect import Dialect
from backend.query.period_slots import FixedPeriod, resolve_window, slots_in
from backend.query.predicate_injector import Predicate
from backend.shared.errors import ParameterInjectionError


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


class _Metric(_Input):
    op: Literal["metric"]
    name: _Name


class Query(_Input):
    limit: int | None = Field(default=None, ge=1, le=200)
    measures: list[_Count | _Sum | _Ratio | _Metric] = Field(
        min_length=1,
        max_length=6,
        description="Use a metric, count rows, sum a column, or divide sums "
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


def _units(item: dict[str, object]) -> dict[str, str]:
    units = {
        k: v
        for k, v in item.items()
        if k in ("currency", "unit") and isinstance(v, str)
    }
    fmt = item.get("format")
    if "USD" in units.values() or fmt == "currency":
        fmt = "currency"
    elif fmt not in ("integer", "percent"):
        fmt = "number"
    return {**units, "format": str(fmt)}


def _parser(source: Source) -> str:
    return "postgres" if source.dialect == Dialect.POSTGRESQL else source.dialect.value


@dataclass(frozen=True)
class Metric:
    expression: exp.Expr
    units: dict[str, str]
    description: str
    aggregation: str | None


def _resolve_metric_column(
    source: Source,
    column: exp.Column,
    kinds: dict[str, str],
    folded: dict[str, str | None],
) -> str | None:
    ident = column.this
    if not isinstance(ident, exp.Identifier) or len(column.parts) != 1:
        return None
    name = column.name
    if ident.quoted:
        if source.dialect == Dialect.STARROCKS:
            return folded.get(name.casefold())
        return name if name in kinds else None
    if source.dialect == Dialect.POSTGRESQL:
        lower = name.lower()
        return lower if lower in kinds else None
    return folded.get(name.casefold())


def _metric(
    source: Source, item: dict[str, object], kinds: dict[str, str]
) -> Metric | None:
    sql = item.get("expression_sql")
    if (
        item.get("approved") is False
        or item.get("freshness") == "stale"
        or not isinstance(sql, str)
        or not sql.strip()
        or "{{" in sql
    ):
        return None
    folded: dict[str, str | None] = {}
    for key in kinds:
        cf = key.casefold()
        folded[cf] = None if cf in folded else key
    try:
        source.dialect.adapter.check_scalar(sql)
        tree = sqlglot.parse_one(sql, read=_parser(source))
        if tree.find(
            exp.Query, exp.Table, exp.CTE, exp.DDL, exp.DML, exp.Command, exp.Window
        ):
            return None
        aggs = list(tree.find_all(exp.AggFunc))
        if not aggs or any(agg.find_ancestor(exp.AggFunc) is not None for agg in aggs):
            return None
        for col in tree.find_all(exp.Column):
            if col.find_ancestor(exp.AggFunc) is None:
                return None
            canonical = _resolve_metric_column(source, col, kinds, folded)
            if canonical is None:
                return None
            col.set("this", exp.to_identifier(canonical, quoted=True))
        if any(
            not isinstance(star.parent, exp.Count) for star in tree.find_all(exp.Star)
        ):
            return None
        source.dialect.adapter.check_scalar(
            tree.sql(dialect=_parser(source), identify=True, comments=False)
        )
    except (ParameterInjectionError, SqlglotError, RecursionError, ValueError):
        return None
    description = item.get("description")
    aggregation = item.get("aggregation_behavior")
    if not isinstance(aggregation, str):
        aggregation = item.get("aggregation")
    return Metric(
        tree,
        _units(item),
        description if isinstance(description, str) else "",
        aggregation if isinstance(aggregation, str) else None,
    )


@dataclass(frozen=True)
class Fields:
    kinds: dict[str, str]
    reporting_date: str | None
    units: dict[str, dict[str, str]] = field(default_factory=dict)
    metrics: dict[str, Metric] = field(default_factory=dict)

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
    approved: dict[str, dict[str, str]] = {}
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
            approved[name] = _units(column)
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
    metrics = {}
    definitions = layer.get("metrics")
    for item in definitions if isinstance(definitions, list) else []:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        if (
            not isinstance(name, str)
            or not name.strip()
            or len(name.encode()) > 63
            or "{{" in name
            or "\x00" in name
        ):
            continue
        metric = _metric(source, item, kinds)
        if metric:
            metrics[name] = metric
    return Fields(
        kinds,
        main if isinstance(main, str) and main in dates else None,
        {k: approved[k] for k in kinds},
        metrics,
    )


@dataclass(frozen=True)
class Recipe:
    sql: str
    period_default: dict[str, object] | None = None
    statements: None = None
    limited: bool = False
    # Extra sums and their private aliases exist only for interactive analysis.
    rate_columns: tuple[tuple[str, str], ...] = ()


def date_bounds(source: Source, column: str) -> Recipe:
    day = source.dialect.identifier(column)
    return Recipe(
        f"SELECT CAST(MIN({day}) AS DATE) AS first_day, "
        f"CAST(MAX({day}) AS DATE) AS last_day FROM {source.relation}"
    )


def measure_keys(query: Query, fields: Fields) -> dict[str, str]:
    """Result keys and formats, shared by the SQL, response and saved widgets."""
    formats: dict[str, str] = {}
    for measure in query.measures:
        fmt = "number"
        if isinstance(measure, _Count):
            key = "row_count"
        elif isinstance(measure, _Sum):
            key = measure.column
            fmt = fields.units.get(key, {}).get("format", "number")
        elif isinstance(measure, _Metric):
            key = measure.name
            if key not in fields.metrics:
                raise AnalysisError("Choose an approved metric from describe_dataset.")
            fmt = fields.metrics[key].units["format"]
        else:
            key = f"{measure.numerator}_per_{measure.denominator}"
            if len(key.encode()) > 63:  # PostgreSQL truncates longer aliases.
                key = f"ratio_{len(formats) + 1}"
        if key in formats or key in query.group_by:
            raise AnalysisError("Choose distinct measures and grouping columns.")
        formats[key] = "percent" if isinstance(measure, _Ratio) else fmt
    return formats


def _metric_sql(source: Source, metric: Metric, condition: str | None) -> str:
    tree = metric.expression.copy()
    if condition:
        error = AnalysisError(
            "compare_previous supports simple SUM, COUNT, AVG, MIN or MAX."
        )
        aggregates = list(tree.find_all(exp.AggFunc))
        if (
            not aggregates
            or tree.find(exp.Filter, exp.WithinGroup)
            or any(not c.find_ancestor(exp.AggFunc) for c in tree.find_all(exp.Column))
        ):
            raise error
        for agg in aggregates:
            arg = agg.this
            if (
                not isinstance(agg, (exp.Sum, exp.Count, exp.Avg, exp.Min, exp.Max))
                or agg.expressions
                or not isinstance(arg, exp.Expression)
                or isinstance(arg, (exp.Distinct, exp.Order))
                or agg.find_ancestor(exp.AggFunc)
            ):
                raise error
            if isinstance(arg, exp.Star):
                arg = exp.Literal.number(1)
            agg.set("this", exp.Case().when(exp.Var(this=condition), arg))
    return "(" + tree.sql(dialect=_parser(source), identify=True, comments=False) + ")"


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

    if query.limit is not None and not groups:
        raise AnalysisError("limit only applies when group_by is set.")
    compare = getattr(query, "compare_previous", False)
    current = previous = None
    if compare:
        if (
            groups
            or len(query.measures) != 1
            or not fields.reporting_date
            or not selection.date_range
        ):
            raise AnalysisError(
                "compare_previous needs one ungrouped measure, "
                "a reporting date and date_range."
            )
        day = quote(fields.reporting_date)
        current = f"{day} >= {{{{period_start}}}} AND {day} < {{{{period_end}}}}"
        previous = f"{day} >= {{{{previous_start}}}} AND {day} < {{{{previous_end}}}}"

    def argument(value: str, condition: str | None) -> str:
        return f"CASE WHEN {condition} THEN {value} END" if condition else value

    def count(condition: str | None) -> str:
        return "COUNT(" + argument("1" if condition else "*", condition) + ")"

    def total(name: str, condition: str | None) -> str:
        fields.require(name, "number")
        return f"SUM({argument(quote(name), condition)})"

    def complete_sum(name: str, condition: str | None = None) -> str:
        # Never divide totals drawn from different populations when SUM skips NULLs.
        return (
            f"CASE WHEN COUNT({argument(quote(name), condition)}) = {count(condition)} "
            f"THEN {total(name, condition)} END"
        )

    def expression(
        measure: _Count | _Metric | _Sum | _Ratio, condition: str | None
    ) -> str:
        if isinstance(measure, _Metric):
            return _metric_sql(source, fields.metrics[measure.name], condition)
        if isinstance(measure, _Count):
            return count(condition)
        if isinstance(measure, _Sum):
            return total(measure.column, condition)
        return (
            f"{complete_sum(measure.numerator, condition)}"
            f"{dialect.adapter.numeric_cast} "
            f"/ NULLIF({complete_sum(measure.denominator, condition)}, 0)"
        )

    columns = groups.copy()
    formats = measure_keys(query, fields)
    for key, measure in zip(formats, query.measures, strict=True):
        columns.append(f"{expression(measure, current)} AS {quote(key)}")
        if previous:
            if key.casefold() == "previous":
                raise AnalysisError("The comparison column previous is reserved.")
            columns.append(f"{expression(measure, previous)} AS previous")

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
    # Inject filters before adding the period-dependent projection.
    sql = f"SELECT 1 FROM {source.relation}"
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
    if not sql.startswith("SELECT 1 FROM "):
        raise AnalysisError("Could not apply Dataset filters.")
    sql = "SELECT " + ", ".join(columns) + sql.removeprefix("SELECT 1")
    period = None
    if fields.reporting_date:
        if selection.date_range is None:
            raise AnalysisError("Supply date_range with inclusive start and end dates.")
        period = selection.date_range.period()
        day = quote(fields.reporting_date)
        sql += " AND " if predicates else " WHERE "
        start = "{{previous_start}}" if compare else "{{period_start}}"
        sql += f"{day} >= {start} AND {day} < {{{{period_end}}}}"
    elif selection.date_range:
        raise AnalysisError("This Dataset has no available reporting date.")
    if groups:
        positions = "1" if len(groups) == 1 else "1, 2"
        order = positions
        if len(groups) == 1 and fields.kinds[query.group_by[0]] == "category":
            order = f"2 DESC{dialect.adapter.null_order}, 1"
        sql += f" GROUP BY {positions} ORDER BY {order}"
        if query.limit:
            sql += f" LIMIT {query.limit}"
    else:
        # An empty period has no result, even for COUNT or an ungrouped SUM.
        sql += f" HAVING {count(current)} > 0"
    return Recipe(
        sql,
        period,
        limited=query.limit is not None,
        rate_columns=tuple(components.items()),
    )
