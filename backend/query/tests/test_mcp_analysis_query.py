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
    catalog = [*CATALOG, {"name": "__rate_0", "data_type": "integer"}]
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
