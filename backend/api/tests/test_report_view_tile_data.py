"""Tile data for report views: slots follow the period, slotless views say so,
and population filters are injected, never swapped in for the model's own SQL."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable
from datetime import UTC, date, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.query.period_slots import FixedPeriod, PeriodWindow
from backend.reports.build import ViewToPublish, build_report
from backend.shared.db import get_engine
from backend.storage.conversations import create_conversation
from backend.storage.tests.test_report_versions import _cleanup, _seed

SLOT_SQL = (
    "SELECT SUM(x) FILTER (WHERE d >= {{period_start}} AND d < {{period_end}}) AS cur,"
    " SUM(x) FILTER (WHERE d >= {{previous_start}} AND d < {{previous_end}}) AS prev"
    ' FROM "public"."orders"'
)
SLOTLESS_SQL = 'SELECT squad, COUNT(*) AS n FROM "public"."orders" GROUP BY squad'
# A view that picks its own squads: a squad filter must not change it.
CONSTRAINED_SQL = (
    'SELECT squad, COUNT(*) AS n FROM "public"."orders" '
    "WHERE squad IN ('North Hub', 'South Hub') GROUP BY squad"
)


class _Rows:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self.rows = rows


class _Pool:
    def __init__(self) -> None:
        self.sql: list[str] = []
        self.current = 120

    async def execute(self, workspace_id, connection_id, sql, **kwargs):  # noqa: ANN001, ANN003
        self.sql.append(sql)
        if "squad" in sql and "cur" not in sql:
            return _Rows([{"squad": "North Hub", "n": 5}])
        return _Rows([{"cur": self.current, "prev": 100}])


def run_db[T](coro: Awaitable[T]) -> T:
    async def runner() -> T:
        get_engine.cache_clear()
        try:
            return await coro
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    return asyncio.run(runner())


def _headers(user_id: uuid.UUID, workspace_id: uuid.UUID) -> dict[str, str]:
    return {"x-user-id": str(user_id), "x-workspace-id": str(workspace_id)}


async def _build(workspace_id: uuid.UUID, user_id: uuid.UUID, dataset_id: uuid.UUID):
    conversation = await create_conversation(workspace_id, dataset_id)
    return await build_report(
        workspace_id,
        user_id=user_id,
        conversation_id=conversation.id,
        dataset_id=dataset_id,
        question="August report",
        period=FixedPeriod(start=date(2026, 8, 1), end=date(2026, 9, 1)),
        window=PeriodWindow(
            date(2026, 8, 1), date(2026, 9, 1), date(2026, 7, 1), date(2026, 8, 1)
        ),
        views=[
            ViewToPublish(
                title="Signups",
                sql=SLOT_SQL,
                reading="Up 20%.",
                chart={"type": "number", "y": ["cur"], "compare": "prev"},
                rows=[{"cur": 110, "prev": 100}],
            ),
            ViewToPublish(
                title="All-time squads",
                sql=SLOTLESS_SQL,
                reading="North Hub leads.",
                chart={"type": "table"},
                rows=[{"squad": "North Hub", "n": 3}],
            ),
            ViewToPublish(
                title="North and South",
                sql=CONSTRAINED_SQL,
                reading="North Hub leads.",
                chart={"type": "table"},
                rows=[{"squad": "North Hub", "n": 3}],
            ),
        ],
    )


async def _declare_filter_column(dataset_id: uuid.UUID) -> None:
    from sqlalchemy import text

    from backend.shared.db import metadata_session

    async with metadata_session() as session:
        await session.execute(
            text(
                "UPDATE datasets SET semantic_layer = CAST(:layer AS jsonb) "
                "WHERE id = :id"
            ),
            {
                "id": dataset_id,
                "layer": '{"version":1,"columns":[{"name":"squad","type":"string"}]}',
            },
        )
        await session.commit()


@pytest.fixture
def report(monkeypatch: pytest.MonkeyPatch):
    workspace_id, user_id, dataset_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    run_db(_seed(workspace_id, user_id, dataset_id))
    run_db(_declare_filter_column(dataset_id))
    pool = _Pool()
    import backend.api.routes.dashboards as dashboards_route

    monkeypatch.setattr(dashboards_route, "build_customer_pool", lambda: pool)
    built = run_db(_build(workspace_id, user_id, dataset_id))
    slot_pin, slotless_pin, constrained_pin = built.pins
    base = f"/api/workspaces/{workspace_id}/dashboards/{built.dashboard.id}/tiles"
    yield {
        "workspace_id": workspace_id,
        "dataset_id": dataset_id,
        "client": TestClient(create_app()),
        "headers": _headers(user_id, workspace_id),
        "slot": f"{base}/{slot_pin.id}/data",
        "slotless": f"{base}/{slotless_pin.id}/data",
        "constrained": f"{base}/{constrained_pin.id}/data",
        "dashboard": base.removesuffix("/tiles"),
        "pins": {
            "slot": str(slot_pin.id),
            "slotless": str(slotless_pin.id),
            "constrained": str(constrained_pin.id),
        },
        "pool": pool,
    }
    run_db(_cleanup(workspace_id, user_id))


def _get(report: dict[str, Any], key: str, **params: Any) -> dict[str, Any]:
    response = report["client"].get(
        report[key], params=params, headers=report["headers"]
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_the_default_period_is_served_from_the_saved_result(report) -> None:
    data = _get(report, "slot")

    assert report["pool"].sql == []
    assert data["period_applies"] is True
    assert data["period_compares"] is True
    assert data["reading_matches"] is True
    assert data["date_range_status"] == "applied"
    assert data["window"] == {
        "period_start": "2026-08-01",
        "period_end": "2026-09-01",
        "previous_start": "2026-07-01",
        "previous_end": "2026-08-01",
    }
    assert "DATE '2026-08-01'" in data["executed_sql"]


def test_new_numbers_for_the_same_period_label_the_original_reading(report) -> None:
    from sqlalchemy import text

    from backend.shared.db import metadata_session

    async def accept_title() -> None:
        async with metadata_session() as session:
            await session.execute(
                text(
                    "UPDATE dashboards SET title = 'Team', accepted_title = 'Team' "
                    "WHERE id = :id"
                ),
                {"id": report["dashboard"].rsplit("/", 1)[-1]},
            )
            await session.commit()

    run_db(accept_title())
    original = _get(report, "slot")["reading_label"]
    assert "result_sha256_v1" not in original and "result_status" not in original
    # A manual read is local to this selection. It leaves the saved rows alone.
    fresh = _get(report, "slot", force_refresh=True)
    changed = {**original, "result_status": "changed"}
    assert fresh["reading_matches"] is True  # selection still matches
    assert fresh["reading_label"] == changed
    assert _get(report, "slot")["reading_label"] == original

    dashboard = _get(report, "dashboard")
    client, base, headers = report["client"], report["dashboard"], report["headers"]
    published = client.post(
        f"{base}/publish",
        headers=headers,
        json={"expected_version": dashboard["version"]},
    )
    assert published.status_code == 201, published.text
    for value, expected in [(120, changed), (110, original)]:
        report["pool"].current = value
        refreshed = client.post(f"{base}/published/refresh", headers=headers)
        assert refreshed.json()["status"] == "refreshed"
        data = _get(report, "slot", source="published")
        assert data["reading_label"] == expected
        layout = _get(report, "dashboard", source="published")["layout"]
        card = next(item for item in layout if item["i"] == report["pins"]["slot"])
        assert card["reading"] == "Up 20%."
        assert card["reading_label"] == expected
        assert _get(report, "slot", source="draft")["reading_label"] == original


def test_a_preset_and_a_custom_range_refill_the_slots_and_move_the_window(
    report,
) -> None:
    # No latest data date is known for this Dataset, so a preset cannot resolve.
    unresolved = _get(report, "slot", date_preset="last_month")
    assert unresolved["reason"] == "anchor_unavailable"
    assert report["pool"].sql == []

    custom = _get(report, "slot", date_range="2026-05-01:2026-05-31")
    assert custom["window"]["period_start"] == "2026-05-01"
    assert custom["window"]["period_end"] == "2026-06-01"
    assert custom["window"]["previous_start"] == "2026-04-01"
    assert custom["reading_matches"] is False
    assert "DATE '2026-05-01'" in report["pool"].sql[-1]
    assert "DATE '2026-04-01'" in report["pool"].sql[-1]
    assert "{{" not in report["pool"].sql[-1]
    assert custom["widget_spec"]["widget"] == "single_number"


def test_csv_download_names_only_the_periods_its_rows_cover(report) -> None:
    def download(view: str, **params: str) -> str:
        response = report["client"].get(
            report[view].removesuffix("/data") + "/export.csv",
            params=params,
            headers=report["headers"],
        )
        assert response.status_code == 200, response.text
        return response.headers["content-disposition"]

    assert download("slot").endswith(
        '-2026-08-01-to-2026-08-31-vs-2026-07-01-to-2026-07-31.csv"'
    )
    override = {"date_range": "2026-05-01:2026-05-31"}
    assert download("slot", **override).endswith(
        '-2026-05-01-to-2026-05-31-vs-2026-04-01-to-2026-04-30.csv"'
    )
    unchanged = download("slotless", **override)
    assert unchanged == download("slotless")
    assert "2026-" not in unchanged


def test_a_view_without_slots_says_the_period_does_not_apply(report) -> None:
    data = _get(report, "slotless", date_range="2026-05-01:2026-05-31")

    assert data["period_applies"] is False
    assert data["period_compares"] is False
    assert data["window"] is None
    assert data["date_range_status"] == "not_affected"
    assert data["reading_matches"] is True
    assert data["executed_sql"] == SLOTLESS_SQL
    # It was not re-windowed or re-run: the model's own SQL is untouched.
    assert report["pool"].sql == []


def test_a_population_filter_is_injected_before_aggregation(report) -> None:
    data = _get(report, "slotless", filters="squad:North Hub")

    assert data["applied_columns"] == ["squad"]
    assert data["constrained_columns"] == []
    assert data["not_affected_columns"] == []
    assert data["period_applies"] is False
    assert "WHERE squad = 'North Hub' GROUP BY squad" in report["pool"].sql[-1]


def test_a_population_filter_makes_a_period_reading_stale(report) -> None:
    data = _get(report, "slot", filters=["squad:North Hub", "squad:South Hub"])

    assert data["reading_matches"] is False
    assert data["reading_label"]["filters"] == []


def test_a_filter_ignored_by_fixed_sql_does_not_make_reading_stale(report) -> None:
    data = _get(report, "constrained", filters="squad:East Hub")

    assert data["reading_matches"] is True
    assert data["not_affected_columns"] == ["squad"]


def test_a_population_filter_makes_a_slotless_reading_stale(report) -> None:
    data = _get(report, "slotless", filters="squad:North Hub")

    assert data["reading_matches"] is False


def test_reading_filter_comparison_ignores_order_and_duplicate_values() -> None:
    from backend.api.routes.dashboards import _normalized_reading_filters

    written = [
        {"column": "squad", "values": ["North Hub", "South Hub"]},
        {"column": "region", "values": ["EU"]},
    ]
    selected = [
        {"column": "region", "values": ["EU", "EU"]},
        {"column": "squad", "values": ["South Hub", "North Hub", "North Hub"]},
    ]

    assert _normalized_reading_filters(written) == _normalized_reading_filters(selected)
    assert _normalized_reading_filters([{"column": "squad", "values": []}]) == ()


def test_a_view_that_sets_the_column_itself_is_left_alone_and_says_so(report) -> None:
    data = _get(report, "constrained", filters="squad:East Hub")

    # Nothing the model wrote is removed or added: the SQL runs as written.
    assert report["pool"].sql[-1] == CONSTRAINED_SQL
    assert data["executed_sql"] == CONSTRAINED_SQL
    assert data["applied_columns"] == []
    assert data["constrained_columns"] == ["squad"]
    assert data["not_affected_columns"] == ["squad"]


def test_a_filter_on_one_column_applies_beside_a_constrained_one(report) -> None:
    data = _get(report, "constrained", filters=["squad:North Hub", "n:5"])

    # `n` is a result column the view never filters, so it still applies.
    assert data["applied_columns"] == ["n"]
    assert data["constrained_columns"] == ["squad"]
    assert data["not_affected_columns"] == ["squad"]
    assert "squad IN ('North Hub', 'South Hub') AND n = '5'" in report["pool"].sql[-1]


def test_parameters_by_and_compare_query_params_are_ignored(report) -> None:
    plain = _get(report, "slot")
    ignored = _get(
        report,
        "slot",
        parameters="metric:Average",
        breakdown="site",
        compare_to="previous_period",
        include_trace="true",
    )

    assert ignored == plain
    assert report["pool"].sql == []


def test_a_preset_resolves_on_the_datasets_latest_data_date(report) -> None:
    async def set_anchor() -> None:
        from sqlalchemy import text

        from backend.shared.db import metadata_session

        async with metadata_session() as session:
            await session.execute(
                text(
                    "UPDATE datasets SET latest_data_date = '2026-09-14T00:00:00+00',"
                    " latest_data_date_computed_at = now() WHERE id = :id"
                ),
                {"id": report["dataset_id"]},
            )
            await session.commit()

    run_db(set_anchor())
    data = _get(report, "slot", date_preset="last_month")

    assert data["window"]["period_start"] == "2026-08-01"
    assert data["window"]["previous_start"] == "2026-07-01"
    # Last month is the report's default window, so the saved result is used.
    assert data["reading_matches"] is True

    month_to_date = _get(report, "slot", date_preset="month_to_date")
    assert month_to_date["window"] == {
        "period_start": "2026-09-01",
        "period_end": "2026-09-15",
        "previous_start": "2026-08-01",
        "previous_end": "2026-08-15",
    }
    assert month_to_date["reading_matches"] is False


class _ProbingPool(_Pool):
    """Answers the latest-data-date probe with `latest`, and tile queries as `_Pool`."""

    def __init__(self, latest: datetime | None) -> None:
        super().__init__()
        self.latest = latest
        self.probes = 0

    async def execute(self, workspace_id, connection_id, sql, **kwargs):  # noqa: ANN001, ANN003
        if kwargs.get("purpose") == "refresh_latest_data_date":
            self.probes += 1
            return _Rows([{"latest_data_date": self.latest}])
        return await super().execute(workspace_id, connection_id, sql, **kwargs)


async def _declare_date_column_without_an_anchor(dataset_id: uuid.UUID) -> None:
    from sqlalchemy import text

    from backend.shared.db import metadata_session

    async with metadata_session() as session:
        await session.execute(
            text(
                "UPDATE datasets SET latest_data_date = NULL,"
                " latest_data_date_computed_at = NULL,"
                " semantic_layer = CAST(:layer AS jsonb) WHERE id = :id"
            ),
            {
                "id": dataset_id,
                "layer": (
                    '{"version":1,"table":{"canonical_timestamp":"d"},'
                    '"columns":[{"name":"d","type":"timestamp"}]}'
                ),
            },
        )
        await session.commit()


async def _set_saved_preset(report: dict[str, Any]) -> None:
    from sqlalchemy import text

    from backend.shared.db import metadata_session

    async with metadata_session() as session:
        await session.execute(
            text(
                "UPDATE pins SET period_default = CAST(:period AS jsonb) WHERE id = :id"
            ),
            {
                "period": '{"kind":"preset","preset":"last_month"}',
                "id": report["pins"]["slot"],
            },
        )
        await session.commit()


def test_a_saved_preset_does_not_need_an_anchor_to_show_a_fixed_month(report) -> None:
    run_db(_set_saved_preset(report))
    fixed = _get(report, "slot")
    assert fixed["window"]["period_start"] == "2026-08-01"
    assert len(report["pool"].sql) == 1


def test_a_saved_preset_moves_between_months_without_relabelling_old_rows(
    report, monkeypatch: pytest.MonkeyPatch
) -> None:
    import backend.api.routes.dashboards as dashboards_route

    pool = _ProbingPool(datetime(2026, 10, 14, tzinfo=UTC))
    monkeypatch.setattr(dashboards_route, "build_customer_pool", lambda: pool)
    run_db(_declare_date_column_without_an_anchor(report["dataset_id"]))
    run_db(_set_saved_preset(report))
    selected = _get(report, "slot", date_preset="last_month")
    assert selected["window"]["period_start"] == "2026-09-01"
    assert len(pool.sql) == 1
    assert "DATE '2026-10-01'" in pool.sql[0]


def test_published_refresh_cannot_serve_the_report_month_as_the_original_month(
    report,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sqlalchemy import text

    from backend.shared.db import metadata_session

    async def move_period() -> None:
        async with metadata_session() as session:
            await session.execute(
                text(
                    "UPDATE dashboards SET title = 'July', accepted_title = 'July', "
                    "controls = jsonb_set(controls, '{period}', "
                    "CAST(:period AS jsonb)) WHERE id = :id"
                ),
                {
                    "period": FixedPeriod(
                        start=date(2026, 7, 1), end=date(2026, 8, 1)
                    ).model_dump_json(),
                    "id": report["dashboard"].split("/")[-1],
                },
            )
            await session.commit()

    run_db(move_period())
    dashboard = _get(report, "dashboard")
    client, base, headers = report["client"], report["dashboard"], report["headers"]
    published = client.post(
        f"{base}/publish",
        headers=headers,
        json={"expected_version": dashboard["version"]},
    )
    assert published.status_code == 201, published.text
    first = _get(report, "slot", source="published")
    assert first["window"]["period_start"] == "2026-07-01"
    refreshed = client.post(f"{base}/published/refresh", headers=headers)
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["status"] == "refreshed"
    report["pool"].sql.clear()
    august = _get(
        report, "slot", source="published", date_range="2026-08-01:2026-08-31"
    )
    assert august["window"]["period_start"] == "2026-08-01"
    assert len(report["pool"].sql) == 1
    assert "DATE '2026-09-01'" in report["pool"].sql[0]
    # An unresolved selection may not print previously cached numbers.
    pdf = client.get(f"{base}/export.pdf?date_preset=last_month", headers=headers)
    assert pdf.status_code == 422

    async def empty(*args: object, **kwargs: object) -> _Rows:
        return _Rows([])

    monkeypatch.setattr(report["pool"], "execute", empty)
    params = {"date_range": "2026-05-01:2026-05-31", "source": "published"}
    view = _get(report, "slot", **params)
    assert view["empty_reason"] == "No data for the selected period."
    assert "widget_spec" not in view
    csv = client.get(
        report["slot"].removesuffix("/data") + "/export.csv",
        params=params,
        headers=headers,
    )
    assert csv.status_code == 200 and csv.text == ""
    assert "2026-05-01-to-2026-05-31" in csv.headers["content-disposition"]
    assert csv.headers["cache-control"] == "no-store"
    pdf = client.get(f"{base}/export.pdf", params=params, headers=headers)
    assert pdf.status_code == 200
    assert pdf.headers["cache-control"] == "no-store"
    assert b"No rows" in pdf.content and b"(120)" not in pdf.content


def test_the_first_preset_probes_the_latest_data_date_once_and_caches_it(
    report, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Dataset made before the anchor column existed has none: the first
    preset request computes MAX(canonical timestamp), caches it on the Dataset,
    and resolves the window against it."""
    import backend.api.routes.dashboards as dashboards_route

    pool = _ProbingPool(datetime(2026, 9, 14, 9, 30, tzinfo=UTC))
    monkeypatch.setattr(dashboards_route, "build_customer_pool", lambda: pool)
    run_db(_declare_date_column_without_an_anchor(report["dataset_id"]))

    first = _get(report, "slot", date_preset="last_month")
    second = _get(report, "slot", date_preset="month_to_date")

    assert pool.probes == 1
    assert first["window"]["period_start"] == "2026-08-01"
    assert second["window"]["period_start"] == "2026-09-01"


def test_an_empty_table_is_not_probed_again_on_every_request(
    report, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An empty table yields a NULL anchor. The probe runs at most once, not on
    every tile-data request."""
    import backend.api.routes.dashboards as dashboards_route

    pool = _ProbingPool(None)
    monkeypatch.setattr(dashboards_route, "build_customer_pool", lambda: pool)
    run_db(_declare_date_column_without_an_anchor(report["dataset_id"]))

    first = _get(report, "slot", date_preset="last_month")
    second = _get(report, "slot", date_preset="last_month")

    assert pool.probes == 1
    assert first["reason"] == second["reason"] == "anchor_unavailable"
    assert pool.sql == []


def test_a_view_without_slots_never_probes_the_latest_data_date(
    report, monkeypatch: pytest.MonkeyPatch
) -> None:
    import backend.api.routes.dashboards as dashboards_route

    pool = _ProbingPool(datetime(2026, 9, 14, tzinfo=UTC))
    monkeypatch.setattr(dashboards_route, "build_customer_pool", lambda: pool)
    run_db(_declare_date_column_without_an_anchor(report["dataset_id"]))

    data = _get(report, "slotless", date_preset="last_month")

    assert pool.probes == 0
    assert data["period_applies"] is False
    assert data["date_range_status"] == "not_affected"


def test_each_view_states_its_rows_and_the_one_counting_others_is_named(
    report,
) -> None:
    """RB-11: "North and South" counts two squads where the other views count
    every row; the report says so instead of letting the numbers disagree."""
    response = report["client"].get(report["dashboard"], headers=report["headers"])
    assert response.status_code == 200, response.text
    tiles = {tile["i"]: tile for tile in response.json()["layout"]}
    pins = report["pins"]

    assert tiles[pins["slot"]]["population"] == []
    assert tiles[pins["slotless"]]["population"] == []
    assert tiles[pins["constrained"]]["population"] == [
        "squad in ('North Hub', 'South Hub')"
    ]
    assert tiles[pins["constrained"]]["population_differs"] is True
    assert tiles[pins["slot"]]["population_differs"] is False
    assert tiles[pins["slotless"]]["population_differs"] is False


def test_hydration_says_which_views_compare_with_the_previous_period(report) -> None:
    response = report["client"].get(report["dashboard"], headers=report["headers"])
    assert response.status_code == 200, response.text
    tiles = {item["pin_title"]: item for item in response.json()["layout"]}

    assert tiles["Signups"]["period_compares"] is True
    assert tiles["All-time squads"]["period_compares"] is False
