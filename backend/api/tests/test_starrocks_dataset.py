"""An actual StarRocks view through the admin API, profiler and date cache."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal

import httpx
import pytest

from backend.api.app import create_app
from backend.api.tests.test_datasets_api import (
    _auth_headers,
    _cleanup_workspace_member,
    _seed_workspace_member,
)
from backend.context.answer_context import answer_dataset_knowledge
from backend.context.knowledge import compile_dataset_knowledge
from backend.query.adapters.starrocks import _starrocks_profile, _starrocks_stats_sql
from backend.query.dialect import Dialect
from backend.query.pool import CustomerPool
from backend.query.relation_preview import catalog_sql, columns_sql, sample_rows_sql
from backend.query.tests.test_starrocks import (
    _target,
)
from backend.query.tests.test_starrocks import (
    local_starrocks as local_starrocks,
)
from backend.semantic.analysis_gate import decide_ordinary_analysis
from backend.semantic.evidence_probe import CustomerMetricEvidenceProbe
from backend.semantic.latest_data_date import (
    latest_data_date_sql,
    refresh_latest_data_date,
)
from backend.semantic.profiler import profile
from backend.semantic.schema import SemanticLayerV1
from backend.semantic.validation import (
    ScalarExpressionSafetyValidator,
    validate_representative_metric,
)
from backend.storage import connections, datasets


def test_native_reads_escape_names_and_keep_complex_types() -> None:
    dialect = Dialect.STARROCKS
    table = "a`b"
    schema = "a\\'b"
    for builder in (catalog_sql, columns_sql, sample_rows_sql):
        sql = builder(schema, table, dialect=dialect)
        dialect.check(sql)
        assert "pg_catalog" not in sql
    latest = latest_data_date_sql("select", "d.t", table, dialect=dialect)
    assert (
        latest == "SELECT MAX(`a``b`) AS latest_data_date FROM `select`.`d.t` LIMIT 1"
    )
    columns: list[dict[str, object]] = [
        {"name": "date", "data_type": "date"},
        {"name": "complex", "data_type": "array<int>"},
    ]
    stats = _starrocks_stats_sql("`gold`.`table`", columns)
    dialect.check(stats)
    assert "MIN(`date`)" in stats and "MIN(`complex`)" not in stats
    empty = _starrocks_profile(
        columns, {"total_rows": 0, "nulls_0": 0, "nulls_1": 0}, []
    )
    assert empty.row_count == 0 and empty.column_count == 2
    assert all(c.nullable_fraction == 0 and c.max_value is None for c in empty.columns)


@pytest.mark.asyncio
async def test_starrocks_dataset_end_to_end(
    local_starrocks: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace, actor = uuid.uuid4(), uuid.uuid4()
    pool = CustomerPool()
    monkeypatch.setattr("backend.api.routes.datasets.build_customer_pool", lambda: pool)
    await _seed_workspace_member(workspace, actor, role="admin")
    target = _target("live_read")
    try:
        conn = await connections.create(
            workspace,
            connections.ConnectionDraft(
                "Reports",
                target.host,
                target.port,
                target.database_name,
                target.username,
                target.password,
                engine="starrocks",
                tls=False,
            ),
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app()),
            base_url=f"http://test/api/workspaces/{workspace}/connections/{conn.id}/",
            headers=_auth_headers(actor, workspace),
        ) as client:
            tables = await client.post("list-tables")
            assert tables.status_code == 200, tables.text
            assert [(r["table_name"], r["kind"]) for r in tables.json()] == [
                ("live_numbers", "table"),
                ("live_view", "view"),
            ]
            params = {"schema_name": target.database_name, "table_name": "live_view"}
            preview = await client.post("preview-relation", json=params)
            assert preview.status_code == 200, preview.text
            data = preview.json()
            assert data["kind"] == "view"
            assert [c["name"] for c in data["columns"]] == [
                "id",
                "amount",
                "site",
                "day",
            ]
            assert len(data["sample_rows"]) == 2
            assert {row["day"] for row in data["sample_rows"]} == {
                "2026-11-02",
                "2026-11-03",
            }
            unavailable = await client.post(
                "preview-relation",
                json={
                    **params,
                    "table_name": "a missing view with ' and \\",
                },
            )
            assert unavailable.status_code == 404, unavailable.text
            created = await client.post(
                f"http://test/api/workspaces/{workspace}/datasets",
                json={**params, "connection_id": str(conn.id), "kind": "view"},
            )
            assert created.status_code == 201, created.text
            dataset_id = uuid.UUID(created.json()["id"])
            assert created.json()["engine"] == "starrocks"
            linked = (await client.post("list-tables")).json()[1]
            assert linked["existing_dataset_id"] == str(dataset_id)
            assert linked["existing_configurator_state"] == "pending"

        info = await profile(workspace, dataset_id, pool=pool)
        assert info.row_count == 2 and info.column_count == 4
        assert info.columns[1].max_value == "12.25"
        assert info.columns[2].nullable_fraction == 0.5
        assert info.columns[3].max_value == "2026-11-03"
        stored = await datasets.get(workspace, dataset_id)
        assert stored and stored.profiling["row_count"] == 2
        await datasets.update_semantic_layer(
            workspace,
            dataset_id,
            {
                "table": {"canonical_timestamp": "day"},
                "metrics": [
                    {
                        "name": "total",
                        "format": "integer",
                        "expression_sql": "SUM(`amount`)",
                    },
                    {
                        "name": "sites",
                        "format": "integer",
                        "expression_sql": "COUNT(DISTINCT `site`)",
                    },
                    {
                        "name": "per id",
                        "format": "ratio",
                        "expression_sql": (
                            "SUM(`amount`) / NULLIF(COUNT(DISTINCT `id`), 0)"
                        ),
                        "aggregation_behavior": "ratio",
                        "numerator": {
                            "expression_sql": "`amount`",
                            "aggregation": "sum",
                        },
                        "denominator": {
                            "expression_sql": "`id`",
                            "aggregation": "count_distinct",
                        },
                    },
                    {
                        "name": "yield",
                        "format": "ratio",
                        "expression_sql": "SUM(`amount`) / NULLIF(SUM(`id`), 0)",
                        "aggregation_behavior": "ratio",
                        "numerator": {
                            "expression_sql": "`amount`",
                            "aggregation": "sum",
                        },
                        "denominator": {"expression_sql": "`id`", "aggregation": "sum"},
                    },
                ],
                "columns": [
                    {"name": "site", "type": "string"},
                    {"name": "day", "type": "date"},
                    {"name": "amount", "type": "numeric"},
                ],
            },
            if_match=datasets.build_semantic_layer_etag(
                schema_version=stored.schema_version,
                semantic_layer=stored.semantic_layer,
            ),
        )
        latest = await refresh_latest_data_date(workspace, dataset_id, pool=pool)
        assert latest == datetime(2026, 11, 3, tzinfo=UTC)
        refreshed = await datasets.get(workspace, dataset_id)
        assert refreshed and refreshed.latest_data_date == latest
        await _exercise_native_metrics(refreshed, pool)
        await _exercise_outer_conditions(refreshed, pool)
        monkeypatch.setattr(
            "backend.api.routes.dashboards.build_customer_pool", lambda: pool
        )
        await _exercise_saved_reads(workspace, actor, dataset_id, pool)
    finally:
        await pool.close()
        await _cleanup_workspace_member(workspace, actor)


async def _exercise_native_metrics(
    dataset: datasets.StoredDataset, pool: CustomerPool
) -> None:
    dialect = Dialect.of(dataset)
    layer = dataset.semantic_layer
    assert (
        decide_ordinary_analysis(layer, is_admin=False, dialect=dialect).decision
        == "allow"
    )
    knowledge = answer_dataset_knowledge(dataset.workspace_id, dataset, "1")
    capsule = compile_dataset_knowledge("yield", knowledge)
    assert "`sr_driver_test`.`live_view`" in capsule.content
    assert "SUM(`amount`) / NULLIF(SUM(`id`), 0)" in capsule.content
    probe = CustomerMetricEvidenceProbe(
        executor=pool,
        workspace_id=dataset.workspace_id,
        connection_id=dataset.connection_id,
        dataset_id=dataset.id,
        relation=knowledge.relation_ref,
        dialect=dialect,
    )
    semantic = SemanticLayerV1.model_validate(layer, context=dialect)
    for name, expected in (
        ("total", "15.75"),
        ("yield", "5.25"),
        ("sites", "1"),
        ("per id", "7.875"),
    ):
        result = await validate_representative_metric(
            semantic,
            metric_name=name,
            validation_scope="full-dataset",
            safety_validator=ScalarExpressionSafetyValidator(dialect),
            evidence_probe=probe,
        )
        assert result.status == "passed", result
        assert result.formula_value == result.reference_value == Decimal(expected)
        assert result.evaluated_row_count == 2


async def _exercise_outer_conditions(
    dataset: datasets.StoredDataset, pool: CustomerPool
) -> None:
    from backend.query.population_filters import apply_population_filters
    from backend.query.predicate_injector import Predicate

    for sql in (
        "WITH picked AS (SELECT site, amount FROM live_view) "
        "SELECT SUM(amount) AS total FROM picked WHERE site='first'",
        "SELECT SUM(d.amount) AS total FROM "
        "(SELECT site AS branch, amount FROM live_view) d WHERE d.branch='first'",
    ):
        filtered = apply_population_filters(
            sql,
            [Predicate("site", "=", "absent"), Predicate("id", "=", "1")],
            table_name=dataset.table_name,
            schema_name=dataset.schema_name,
            dialect=Dialect.of(dataset),
        )
        assert filtered.constrained == ("site",)
        assert filtered.applied == ("id",)
        rows = await pool.execute(
            dataset.workspace_id,
            dataset.connection_id,
            filtered.sql,
            purpose="dashboard_tile",
            dataset_id=dataset.id,
        )
        assert rows.rows == [{"total": Decimal("12.25")}]


async def _exercise_saved_reads(
    workspace: uuid.UUID, actor: uuid.UUID, dataset_id: uuid.UUID, pool: CustomerPool
) -> None:
    from datetime import date

    from backend.pin_refresh.engine import refresh_pin
    from backend.query.period_slots import FixedPeriod, resolve_window
    from backend.reports.build import ViewToPublish, build_report
    from backend.storage import conversations, dashboards, pins, report_versions
    from backend.widgets.from_result import widget_from_result

    chat = await conversations.create_conversation(workspace, dataset_id)
    period = FixedPeriod(start=date(2026, 11, 2), end=date(2026, 11, 4))
    sql = (
        "SELECT {{breakdown}}, SUM(amount) AS total FROM `sr_driver_test`.`live_view` "
        "WHERE `day` >= {{period_start}} AND `day` < {{period_end}} GROUP BY 1"
    )
    built = await build_report(
        workspace,
        user_id=actor,
        conversation_id=chat.id,
        dataset_id=dataset_id,
        question="Totals by day",
        title="Totals",
        period=period,
        window=resolve_window(period, period.end),
        views=[
            ViewToPublish(
                title="Daily totals",
                sql=sql,
                reading="Two days.",
                chart={"type": "table"},
                rows=[
                    {"day": "2026-11-02", "total": 12.25},
                    {"day": "2026-11-03", "total": 3.5},
                ],
                breakdown={
                    "default": "day",
                    "options": [{"column": "day"}, {"column": "site"}],
                },
            )
        ],
    )
    report = built.dashboard
    pin = built.pins[0]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app()),
        base_url=f"http://test/api/workspaces/{workspace}/dashboards/{report.id}/",
        headers=_auth_headers(actor, workspace),
    ) as client:
        choices = await client.get("filter-values", params={"column": "site"})
        assert choices.status_code == 200, choices.text
        assert choices.json()["values"] == ["first"]
        path = f"tiles/{pin.id}/data"
        cached = await client.get(path)
        assert cached.status_code == 200, cached.text
        assert "SELECT `day`" in cached.json()["executed_sql"]
        tile = await client.get(
            path, params={"filters": "site:first", "breakdown": "site"}
        )
        assert tile.status_code == 200, tile.text
        data = tile.json()
        assert data["applied_columns"] == ["site"], data
        assert data["period_applies"] and data["breakdown"] == "site"
        assert "`site`" in data["executed_sql"]
        assert "12.25" in str(data["widget_spec"]) and "3.50" not in str(
            data["widget_spec"]
        )

    updated = await refresh_pin(workspace, pin.id, pool=pool)
    assert updated.status == "refreshed", updated.error
    assert updated.pin and updated.pin.sql == sql
    accepted = await dashboards.update_dashboard(
        workspace,
        report.id,
        title=report.title,
        accept_title=True,
        expected_version=report.version,
    )
    assert isinstance(accepted, dashboards.StoredDashboard)
    await report_versions.publish_report(
        workspace,
        report.id,
        expected_dashboard_version=accepted.version,
        published_by=actor,
    )
    refreshed = await report_versions.refresh_published_report(
        workspace, report.id, pool=pool, requested_by=actor
    )
    assert refreshed.status == "refreshed", refreshed.error
    assert len(refreshed.executions[str(pin.id)].rows) == 2

    # A standalone Kept Answer follows the data's latest day, not today's clock.
    original = "SELECT SUM(amount) AS total FROM `live_view` WHERE `day` = CURDATE()"
    widget = widget_from_result(
        [{"total": 3.5}], {"type": "number", "y": ["total"]}, "Latest day"
    )
    assert widget
    kept = await pins.create_pin(
        workspace,
        pins.PinDraft(
            dataset_id=dataset_id,
            conversation_id=None,
            turn_id=None,
            title="Latest day",
            original_question="Latest day",
            sql=original,
            widget_spec=widget,
            prose=None,
            widget_catalog_version=pin.widget_catalog_version,
            skill_version=pin.skill_version,
            created_by=actor,
        ),
    )
    current = await refresh_pin(workspace, kept.id, pool=pool)
    assert current.status == "refreshed", current.error
    assert current.pin and current.pin.sql == original
    assert current.execution and current.execution.rows == [{"total": "3.50"}]


@pytest.mark.asyncio
async def test_unqualified_reads_use_the_dataset_on_each_lease(
    local_starrocks: None,
) -> None:
    import aiomysql  # type: ignore[import-untyped]

    from backend.shared.errors import CustomerDBQueryError

    workspace, actor = uuid.uuid4(), uuid.uuid4()
    await _seed_workspace_member(workspace, actor, role="admin")
    target = _target("live_read")
    pool = CustomerPool(max_size=1)
    alternate = "sr_other_" + uuid.uuid4().hex[:12]
    async with (
        aiomysql.connect(
            host=target.host, port=target.port, user="root", autocommit=True
        ) as admin,
        admin.cursor() as cursor,
    ):
        await cursor.execute(f"CREATE DATABASE {alternate}")
        try:
            await cursor.execute(
                f"CREATE VIEW {alternate}.live_view AS SELECT "
                "CAST(99.00 AS DECIMAL(10,2)) AS amount"
            )
            await cursor.execute(
                f"GRANT SELECT ON VIEW {alternate}.live_view "
                f"TO USER '{target.username}'@'%'"
            )
            draft = connections.ConnectionDraft(
                "Two databases",
                target.host,
                target.port,
                target.database_name,
                target.username,
                target.password,
                engine="starrocks",
                tls=False,
            )
            conn = await connections.create(workspace, draft)
            other = await connections.create(workspace, draft)
            dataset = await datasets.create(
                workspace,
                datasets.DatasetDraft(conn.id, alternate, "live_view", "view"),
            )
            assert (
                await connections.dataset_database(uuid.uuid4(), conn.id, dataset.id)
                is None
            )
            sql = "SELECT SUM(amount) AS total FROM live_view"
            for ds_id, expected in (
                (None, "15.75"),
                (dataset.id, "99.00"),
                (None, "15.75"),
            ):
                result = await pool.execute(
                    workspace, conn.id, sql, purpose="refresh_pin", dataset_id=ds_id
                )
                assert result.rows == [{"total": Decimal(expected)}]
            for conn_id, ds_id in ((other.id, dataset.id), (conn.id, uuid.uuid4())):
                with pytest.raises(CustomerDBQueryError, match="Dataset"):
                    await pool.execute(
                        workspace, conn_id, sql, purpose="refresh_pin", dataset_id=ds_id
                    )
        finally:
            await pool.close()
            await cursor.execute(f"DROP DATABASE {alternate}")
            await _cleanup_workspace_member(workspace, actor)
