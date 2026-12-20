"""StarRocks SQL. SQLGlot PostgreSQL output is only for optional annotations."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, date, datetime

from sqlglot import exp
from sqlglot.errors import ErrorLevel, SqlglotError

from backend.query import starrocks, starrocks_filters, starrocks_safety
from backend.query.adapters import starrocks_instructions
from backend.query.adapters.interface import DatabaseAdapter
from backend.query.adapters.profile import (
    SAMPLE_LIMIT,
    ColumnProfile,
    ProfilingResult,
    ReadRows,
)
from backend.query.adapters.reader import CustomerConnectionConfig, NativeReader
from backend.query.connection_health import ConnectionHealthStatus, HealthVerdict
from backend.query.connection_validator import (
    ConnectionTarget,
    ConnectionValidator,
    SupportsConnector,
    ValidationResult,
    ValidationStatus,
)
from backend.query.schema_browser import Column, Relation
from backend.shared.errors import CustomerDBQueryError, SafetyHarnessError

_PARSE_ERRORS = (SafetyHarnessError, SqlglotError, RecursionError)


class StarRocks:
    instructions = starrocks_instructions
    numeric_cast = ""
    count_cast = ""
    null_order = ""
    relations_sql = starrocks.RELATIONS_SQL
    catalog_sql = staticmethod(starrocks.catalog_sql)
    columns_sql = staticmethod(starrocks.columns_sql)
    check = staticmethod(starrocks_safety.validate_select_only)
    check_scalar = staticmethod(starrocks_safety.validate_scalar_expression)
    reads_relation = staticmethod(starrocks_safety.reads_relation)
    inject_predicates = staticmethod(starrocks_filters.inject_predicates)
    restrict_reads = staticmethod(starrocks_filters.restrict_reads)
    constrained_columns = staticmethod(starrocks_filters.constrained_columns)

    @classmethod
    def privilege_snippet(
        cls, database_name: str, role_name: str, *, existing_reader: bool
    ) -> str:
        database = cls.identifier(database_name)
        identity = f"{cls.identifier(role_name)}@'%'"
        if existing_reader:
            return (
                "-- Ask the administrator to choose an approved table and match "
                "the account's host pattern.\n"
                f"GRANT SELECT ON TABLE {database}.`your_table` TO USER {identity};\n"
            )
        return (
            "-- Run as a StarRocks administrator for a dedicated reader.\n"
            "-- Create the account first and match its host pattern below.\n"
            "-- Give the account direct SELECT grants only.\n"
            f"GRANT SELECT ON ALL TABLES IN DATABASE {database} "
            f"TO USER {identity};\n"
            f"GRANT SELECT ON ALL VIEWS IN DATABASE {database} "
            f"TO USER {identity};\n"
        )

    @staticmethod
    async def open_pool(
        config: CustomerConnectionConfig,
        *,
        factory: object,
        min_size: int,
        max_size: int,
    ) -> NativeReader:
        target = ConnectionTarget(
            host=config.host,
            port=config.port,
            database_name=config.database_name,
            username=config.username,
            password=config.password,
            engine=config.engine,
            tls=config.tls,
            tls_mode=config.tls_mode,
            tls_ca_pem=config.tls_ca_pem,
        )
        pool = starrocks.StarRocksPool(target, max_size=max_size)
        return NativeReader(pool, pool.fetch, needs_dataset_database=True)

    @staticmethod
    async def validate(
        target: ConnectionTarget, connector: SupportsConnector | None
    ) -> ValidationResult:
        verdict = await starrocks.probe(target)
        if verdict.health is ConnectionHealthStatus.READ_WRITE:
            return ValidationResult(status=ValidationStatus.READ_WRITE_ROLE)
        if verdict.health is ConnectionHealthStatus.AUTH_FAILED:
            return ValidationResult(status=ValidationStatus.AUTH_FAILED)
        if verdict.error_code == ValidationStatus.MISSING_SELECT_PRIVILEGE:
            return ValidationResult(status=ValidationStatus.MISSING_SELECT_PRIVILEGE)
        if verdict.ok and verdict.is_read_only:
            return ValidationResult(status=ValidationStatus.OK)
        return ValidationResult(
            status=ValidationStatus.NETWORK_ERROR, error_detail=verdict.error_detail
        )

    @staticmethod
    async def probe(
        target: ConnectionTarget,
        validator: ConnectionValidator,
        connector: SupportsConnector | None,
    ) -> HealthVerdict:
        return await starrocks.probe(target)

    @staticmethod
    async def list_relations(
        target: ConnectionTarget, connector: SupportsConnector | None
    ) -> list[Relation]:
        return await starrocks.list_relations(target)

    @staticmethod
    async def list_columns(
        target: ConnectionTarget,
        schema_name: str,
        table_name: str,
        connector: SupportsConnector | None,
    ) -> list[Column]:
        return await starrocks.list_columns(target, schema_name, table_name)

    @staticmethod
    def comparison_key(sql: str) -> str:
        return sql.strip()

    @staticmethod
    def mixed_filters(sql: str) -> tuple[str | None, str | None]:
        # This engine uses CASE instead of aggregate FILTER clauses.
        return None, None

    @classmethod
    async def profile(cls, schema: str, table: str, read: ReadRows) -> ProfilingResult:
        columns = await read(cls.columns_sql(schema, table))
        if not columns:
            raise CustomerDBQueryError("No readable columns for this Dataset.")
        relation = f"{cls.identifier(schema)}.{cls.identifier(table)}"
        stats = await read(_starrocks_stats_sql(relation, columns))
        sample = await read(f"SELECT * FROM {relation} LIMIT {SAMPLE_LIMIT}")
        return _starrocks_profile(columns, stats[0], sample)

    @staticmethod
    def identifier(name: str) -> str:
        return "`" + name.replace("`", "``") + "`"

    @staticmethod
    def prepare(sql: str) -> str:
        return sql

    @staticmethod
    def inspection_sql(sql: str) -> str:
        try:
            return starrocks_safety.validate_select_only(sql).sql(
                dialect="postgres", unsupported_level=ErrorLevel.RAISE
            )
        except _PARSE_ERRORS:
            return ""

    @staticmethod
    def string_constants(sql: str) -> Iterable[str]:
        try:
            query = starrocks_safety.validate_select_only(sql)
        except _PARSE_ERRORS:
            return ()
        return (node.name for node in query.find_all(exp.Literal) if node.is_string)

    @staticmethod
    def references_wall_clock(sql: str) -> bool:
        try:
            query = starrocks_safety.validate_select_only(sql)
            return any(_clock_type(node) for node in query.walk())
        except _PARSE_ERRORS:
            return False

    @staticmethod
    def anchor(sql: str, anchor_date: date) -> str | None:
        try:
            query = starrocks_safety.validate_select_only(sql)
            rewritten = False
            for node in list(query.walk()):
                if clock_type := _clock_type(node):
                    value = anchor_date.isoformat()
                    if clock_type == "DATETIME":
                        value += " 23:59:59.999999"
                    node.replace(exp.cast(exp.Literal.string(value), clock_type))
                    rewritten = True
            if rewritten:
                return starrocks_safety.render_read(query)
        except _PARSE_ERRORS:
            # Let the execution harness own unsupported SQL.
            pass
        return None


def _clock_type(node: exp.Expr) -> str | None:
    if isinstance(node, exp.CurrentDate) and not any(node.args.values()):
        return "DATE"
    if isinstance(node, (exp.CurrentTimestamp, exp.Localtimestamp)) or (
        isinstance(node, exp.Anonymous)
        and node.name.lower() == "now"
        and not node.expressions
    ):
        return "DATETIME"
    return None


# Aggregate once for all columns. Array, bitmap and other complex StarRocks
# types do not support the full set of aggregates. Keep their schema and nulls.
_ORDERED = frozenset(
    {
        "tinyint",
        "smallint",
        "int",
        "bigint",
        "largeint",
        "float",
        "double",
        "decimal",
        "decimalv2",
        "decimal32",
        "decimal64",
        "decimal128",
        "decimal256",
        "date",
        "datetime",
        "time",
    }
)


def _starrocks_stats_sql(relation: str, columns: list[dict[str, object]]) -> str:
    fields = ["COUNT(*) AS total_rows"]
    for i, col in enumerate(columns):
        name = StarRocks.identifier(str(col["name"]))
        kind = str(col["data_type"]).lower().partition("(")[0]
        fields.append(f"COUNT(IF({name} IS NULL, 1, NULL)) AS nulls_{i}")
        if kind in _ORDERED or kind in {"boolean", "char", "varchar", "string"}:
            fields.append(f"APPROX_COUNT_DISTINCT({name}) AS distinct_{i}")
        if kind in _ORDERED:
            fields.extend([f"MIN({name}) AS low_{i}", f"MAX({name}) AS high_{i}"])
    return f"SELECT {', '.join(fields)} FROM {relation} LIMIT 1"


def _starrocks_profile(
    columns: list[dict[str, object]],
    stats: dict[str, object],
    sample: list[dict[str, object]],
) -> ProfilingResult:
    count = int(str(stats["total_rows"]))
    profiles: list[ColumnProfile] = []
    for i, col in enumerate(columns):
        nulls = int(str(stats[f"nulls_{i}"]))
        low, high = stats.get(f"low_{i}"), stats.get(f"high_{i}")
        profiles.append(
            ColumnProfile(
                name=str(col["name"]),
                data_type=str(col["data_type"]),
                nullable_fraction=nulls / count if count else 0.0,
                n_distinct=float(str(stats.get(f"distinct_{i}") or 0)),
                top_values=[],
                min_value=str(low) if low is not None else None,
                max_value=str(high) if high is not None else None,
            )
        )
    return ProfilingResult(
        row_count=count,
        column_count=len(profiles),
        columns=profiles,
        sample_rows=sample,
        profiled_at=datetime.now(UTC).isoformat(),
    )


ADAPTER: DatabaseAdapter = StarRocks()
