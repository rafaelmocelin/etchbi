"""The closed MCP vocabulary and native, single-relation aggregate recipes."""

from dataclasses import replace
from datetime import date
from uuid import uuid4

import jsonschema
import pytest
from mcp import types

from backend.mcp_server import analysis
from backend.mcp_server.analysis_query import (
    Analyze,
    Source,
    aggregate,
    available_fields,
)
from backend.query.period_slots import fill_slots, resolve_window
from backend.storage.mcp_access import McpPrincipal

PERIOD = {"start": "2026-08-01", "end": "2026-08-02"}
RATIO = {"op": "ratio", "numerator": "signups", "denominator": "clicks"}
ARGS = {
    "dataset_id": str(uuid4()),
    "date_range": PERIOD,
    "group_by": ["squad"],
    "measures": [{"op": "sum", "column": "clicks"}, RATIO],
}
CATALOG: list[dict[str, object]] = [
    {"name": "day", "data_type": "date"},
    {"name": "squad", "data_type": "varchar(24)"},
    {"name": "clicks", "data_type": "integer"},
    {"name": "signups", "data_type": "decimal(18, 2)"},
]
SOURCE = Source(
    uuid4(),
    "postgresql",
    "gold",
    "daily_kpis",
    "v1",
    {"columns": [{"name": c["name"]} for c in CATALOG]},
    None,
    None,
)


def test_closed_input_shapes():
    assert {tool["name"] for tool in analysis.TOOLS} == {
        "describe_dataset",
        "analyze_dataset",
        "create_private_report",
    }
    for definition in analysis.TOOLS:
        tool = types.Tool.model_validate(definition)
        jsonschema.Draft202012Validator.check_schema(tool.input_schema)
        assert tool.input_schema["additionalProperties"] is False
        assert tool.annotations and not tool.annotations.destructive_hint
        assert tool.annotations.idempotent_hint
        assert tool.annotations.read_only_hint == (tool.name != "create_private_report")
        if tool.name == "analyze_dataset":
            jsonschema.validate(ARGS, tool.input_schema)
        elif tool.name == "create_private_report":
            view = {"title": "Signup rate", "group_by": ["squad"], "measures": [RATIO]}
            report = {
                "dataset_id": ARGS["dataset_id"],
                "title": "KPI report",
                "views": [view],
                "date_range": PERIOD,
            }
            jsonschema.validate(report, tool.input_schema)
            for forbidden in ("sql", "url", "report_id", "dataset_id", "schema_name"):
                with pytest.raises(jsonschema.ValidationError):
                    jsonschema.validate(
                        {**report, "views": [{**view, forbidden: "private"}]},
                        tool.input_schema,
                    )
            for forbidden in ("id", "link", "visibility", "publish", "created_by"):
                with pytest.raises(jsonschema.ValidationError):
                    jsonschema.validate(
                        {**report, forbidden: "private"}, tool.input_schema
                    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "invalid",
    [
        {"sql": "select private from users"},
        {"schema_name": "private"},
        {"connection_id": str(uuid4())},
        {"url": "https://example.test"},
        {"measures": [{"op": "count", "expression": "private"}]},
        {"measures": [{"op": "sum", "column": "clicks", "sql": "private"}]},
        {"measures": [{"op": "count"}] * 7},
        {"group_by": ["day"] * 3},
        {"filters": [{"column": "squad", "values": ["a"] * 21}]},
        {"date_range": {**PERIOD, "start": "private"}},
        {"private": "private"},
    ],
)
async def test_bad_arguments_rejected_before_any_access(invalid):
    async def never(*args, **kwargs):
        pytest.fail("bad arguments reached the data layer")

    schema = next(
        d["inputSchema"] for d in analysis.TOOLS if d["name"] == "analyze_dataset"
    )
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({**ARGS, **invalid}, schema)
    with pytest.raises(analysis.AnalysisError) as caught:
        await analysis.dispatch(
            McpPrincipal(uuid4(), uuid4(), uuid4()),
            "analyze_dataset",
            {**ARGS, **invalid},
            authorize=never,
        )
    assert "private" not in str(caught.value)


def test_only_approved_current_physical_columns_and_types_are_usable():
    source = replace(
        SOURCE,
        semantic_layer={
            "table": {"canonical_timestamp": "missing"},
            "columns": [
                {"name": "clicks", "approved": False},
                {"name": "clicks"},  # duplicate cannot undo a denial
                {"name": "signups", "freshness": "stale"},
                {"name": "squad", "type": "int"},
                {"name": "day"},
                {"name": "missing"},
                {"name": "notes"},
                {"name": "old", "drift_status": "destructive"},
            ],
        },
        drift_summary={"modifying": ["day"]},
    )
    fields = available_fields(
        source,
        [
            *CATALOG,
            {"name": "notes", "data_type": "integer[]"},
            {"name": "new", "data_type": "text"},
            {"name": "old", "data_type": "text"},
        ],
    )
    assert fields.kinds == {"squad": "category"}
    assert fields.reporting_date is None
    for column in ("clicks", "signups", "missing", "squad"):
        query = Analyze.model_validate(
            {**ARGS, "group_by": [], "measures": [{"op": "sum", "column": column}]}
        )
        with pytest.raises(analysis.AnalysisError, match="number"):
            aggregate(source, fields, query, query)


@pytest.mark.parametrize("engine", ["postgresql", "file", "starrocks"])
@pytest.mark.parametrize("groups", [[], ["squad"], ["day", "squad"]])
def test_native_quoting_literals_and_half_open_period(engine, groups):
    source = replace(SOURCE, engine=engine, table_name='daily."kpi`s')
    fields = available_fields(source, CATALOG)
    hostile = r"North \' OR TRUE --"
    args = Analyze.model_validate(
        {
            **ARGS,
            "group_by": groups,
            "filters": [{"column": "squad", "values": [hostile]}],
        }
    )
    recipe = aggregate(source, fields, args, args)
    assert recipe.period_default
    window = resolve_window(recipe.period_default, date.min)
    assert (window.start, window.end) == (date(2026, 8, 1), date(2026, 8, 3))
    sql = fill_slots(recipe.sql, window)
    source.dialect.check(sql)
    assert source.dialect.reads_relation(
        sql,
        schema_name=source.schema_name,
        table_name=source.table_name,
    )
    assert set(source.dialect.adapter.string_constants(sql)) == {
        hostile,
        "2026-08-01",
        "2026-08-03",
    }


@pytest.mark.parametrize(
    "change",
    [
        {"date_range": None},
        {"date_range": {**PERIOD, "start": "2026-08-03"}},
        {"date_range": {**PERIOD, "start": "2026-02-29"}},
        {"date_range": {**PERIOD, "end": "2027-09-01"}},
        {"date_range": {**PERIOD, "end": "9999-12-31"}},
        {"group_by": ['squad" FROM private --']},
        {"measures": [{**RATIO, "numerator": "signups + private"}]},
        {"measures": [{**RATIO, "denominator": "squad"}]},
        {"filters": [{"column": "squad", "values": ["{{period_end}}"]}]},
        {"filters": [{"column": "private", "values": ["test"]}]},
    ],
)
def test_no_guessed_dates_or_unbound_expressions(change):
    args = Analyze.model_validate({**ARGS, **change})
    with pytest.raises(analysis.AnalysisError) as caught:
        aggregate(SOURCE, available_fields(SOURCE, CATALOG), args, args)
    assert "private" not in str(caught.value)


@pytest.mark.parametrize("engine", ["postgresql", "file", "starrocks"])
def test_private_sums_share_inputs_without_clobbering_a_requested_column(engine):
    catalog: list[dict[str, object]] = [
        *CATALOG,
        {"name": "__rate_0", "data_type": "integer"},
    ]
    source = replace(SOURCE, engine=engine, semantic_layer={"columns": catalog})
    args = Analyze.model_validate(
        {
            **ARGS,
            "measures": [
                {"op": "sum", "column": "__rate_0"},
                RATIO,
                {"op": "ratio", "numerator": "clicks", "denominator": "signups"},
            ],
        }
    )
    recipe = aggregate(source, available_fields(source, catalog), args, args)
    assert dict(recipe.rate_columns) == {"signups": "__rate_0_", "clicks": "__rate_1"}
    assert recipe.period_default
    source.dialect.check(
        fill_slots(recipe.sql, resolve_window(recipe.period_default, date.min))
    )


@pytest.mark.parametrize("engine", ["postgresql", "starrocks"])
def test_approved_metrics_and_conditional_aggregates(engine):
    from backend.mcp_server.analysis_report import View

    metrics = [
        {
            "name": "revenue",
            "expression_sql": "SUM(clicks)+SUM(signups)",
            "unit": "USD",
            "format": "integer",
        },
        {
            "name": "rate",
            "expression_sql": "SUM(signups)/NULLIF(SUM(clicks),0)",
            "format": "percent",
        },
        {"name": "counts", "expression_sql": "COUNT(*) + COUNT(clicks)"},
        {"name": "distinct", "expression_sql": "COUNT(DISTINCT clicks)"},
        {"name": "old", "expression_sql": "SUM(clicks)", "freshness": "stale"},
        {"name": "draft", "expression_sql": "SUM(clicks)", "approved": False},
        *[
            {"name": f"invalid{i}", "expression_sql": sql}
            for i, sql in enumerate(
                [
                    "SUM(hidden)",
                    "SUM(t.clicks)",
                    "(SELECT SUM(clicks))",
                    "{{period_start}}",
                    "SUM(clicks); DELETE FROM t",
                ]
            )
        ],
    ]
    source = replace(
        SOURCE, engine=engine, semantic_layer={"columns": CATALOG, "metrics": metrics}
    )
    fields = available_fields(source, CATALOG)
    assert set(fields.metrics) == {"revenue", "rate", "counts", "distinct"}
    args = Analyze.model_validate(
        {**ARGS, "filters": [{"column": "squad", "values": ["A"]}]}
    )
    for measure in [
        {"op": "count"},
        {"op": "sum", "column": "clicks"},
        RATIO,
        *[{"op": "metric", "name": name} for name in ("revenue", "rate", "counts")],
    ]:
        view = View.model_validate(
            {"title": "Headline", "measures": [measure], "compare_previous": True}
        )
        recipe = aggregate(source, fields, args, view)
        assert "CASE WHEN" in recipe.sql and "FILTER" not in recipe.sql
        assert "AS previous" in recipe.sql
        assert recipe.period_default
        source.dialect.check(
            fill_slots(recipe.sql, resolve_window(recipe.period_default, date.min))
        )
    invalid: list[dict[str, object]] = [
        {"group_by": ["squad"]},
        {"measures": [RATIO, {"op": "count"}]},
        {"measures": [{"op": "metric", "name": "distinct"}]},
        {"measures": [{"op": "metric", "name": "draft"}]},
        {"limit": 1},
    ]
    for changes in invalid:
        view = View.model_validate(
            {
                "title": "Headline",
                "measures": [RATIO],
                "compare_previous": True,
                **changes,
            }
        )
        with pytest.raises(analysis.AnalysisError):
            aggregate(source, fields, args, view)


@pytest.mark.parametrize("engine", ["postgresql", "starrocks"])
def test_metric_requires_aggregate_and_normalizes_identifiers(engine):
    from uuid import UUID, uuid5

    from backend.mcp_server.analysis_report import CreateReport, View, _widget

    layer = {
        "columns": [
            {"name": "clicks", "approved": True},
            {"name": "signups", "approved": True},
        ],
        "metrics": [
            {
                "name": "bare_col",
                "expression_sql": "clicks",
                "aggregation_behavior": "sum",
            },
            {
                "name": "mixed_nonagg",
                "expression_sql": "SUM(clicks) + signups",
                "aggregation_behavior": "sum",
            },
            {
                "name": "nested_agg",
                "expression_sql": "SUM(SUM(clicks))",
                "aggregation_behavior": "sum",
            },
            {
                "name": "upper_unquoted",
                "expression_sql": "SUM(CLICKS)",
                "aggregation_behavior": "sum",
                "unit": "USD",
            },
            {
                "name": "upper_quoted",
                "expression_sql": 'SUM("CLICKS")'
                if engine == "postgresql"
                else "SUM(`CLICKS`)",
                "aggregation_behavior": "sum",
            },
        ],
    }
    catalog: list[dict[str, object]] = [
        {"name": "clicks", "data_type": "integer"},
        {"name": "signups", "data_type": "integer"},
    ]
    source = replace(SOURCE, engine=engine, semantic_layer=layer)
    fields = available_fields(source, catalog)
    assert "bare_col" not in fields.metrics
    assert "mixed_nonagg" not in fields.metrics
    assert "nested_agg" not in fields.metrics
    assert "upper_unquoted" in fields.metrics
    assert fields.metrics["upper_unquoted"].aggregation == "sum"
    if engine == "postgresql":
        assert "upper_quoted" not in fields.metrics
    else:
        assert "upper_quoted" in fields.metrics
    query = Analyze.model_validate(
        {
            "dataset_id": ARGS["dataset_id"],
            "measures": [{"op": "metric", "name": "upper_unquoted"}],
        }
    )
    recipe = aggregate(source, fields, query, query)
    assert ('"clicks"' if engine == "postgresql" else "`clicks`") in recipe.sql

    if engine == "postgresql":
        ws = UUID("11111111-1111-1111-1111-111111111111")
        uid = UUID("22222222-2222-2222-2222-222222222222")
        principal = McpPrincipal(uid, ws, uid, "draft")
        req = CreateReport.model_validate(
            {
                "dataset_id": ARGS["dataset_id"],
                "title": "Legacy report",
                "views": [{"title": "Total", "measures": [{"op": "count"}]}],
            }
        )
        legacy_json = (
            f'{{"dataset_id":"{ARGS["dataset_id"]}","date_range":null,"filters":[],'
            '"title":"Legacy report","views":[{"measures":[{"op":"count"}],'
            '"group_by":[],"title":"Total"}]}'
        )
        assert req.report_id(principal) == uuid5(ws, f"mcp-report:{uid}:{legacy_json}")

        cmp_view = View.model_validate(
            {
                "title": "Total",
                "measures": [{"op": "count"}],
                "compare_previous": True,
            }
        )
        zero_widget = _widget(cmp_view, fields, [{"row_count": 3, "previous": 0}])
        assert zero_widget["widget"] == "single_number"
        assert zero_widget["comparison"]["baseline_key"] == "previous"
        assert zero_widget["comparison"]["baseline"] == 0
        assert "%" not in str(zero_widget["comparison"]["delta"])

        null_widget = _widget(cmp_view, fields, [{"row_count": 3, "previous": None}])
        assert null_widget["widget"] == "single_number"
        assert null_widget["comparison"]["baseline_key"] == "previous"
        assert null_widget["comparison"]["delta"] == ""
