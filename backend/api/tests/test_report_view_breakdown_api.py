"""Breakdown on report views: the reader's column is the one the view runs and
draws, a column the view does not offer is refused, the Reading records the
column it was written for, a publication keeps the declaration, and the CSV
export takes the chosen column.

Needs the database: not run in the worker's session (the orchestrator runs it).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Awaitable, Callable, Generator
from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.agents.model_client import ToolCall, TurnResponse
from backend.agents.tests.doubles import FakeInsightClient
from backend.api.app import create_app
from backend.api.tests.test_chat_api import _auth, _cleanup, _seed, run_db
from backend.query.period_slots import FixedPeriod, PeriodWindow
from backend.reports.build import ViewToPublish, build_report
from backend.shared.db import metadata_session
from backend.storage.conversations import create_conversation
from backend.storage.dashboards import update_dashboard
from backend.storage.report_versions import get_report_version

BREAKDOWN_SQL = (
    "SELECT {{breakdown}}, "
    "SUM(revenue) FILTER (WHERE day >= {{period_start}} AND day < {{period_end}}) "
    "AS cur, "
    "SUM(revenue) FILTER (WHERE day >= {{previous_start}} AND day < {{previous_end}}) "
    "AS prev FROM orders GROUP BY {{breakdown}}"
)
DECLARATION = {
    "options": [{"column": "region", "label": "Region"}, {"column": "operator"}],
    "default": "region",
}
PLAIN_SQL = "SELECT SUM(revenue) AS cur FROM orders"
AUGUST = FixedPeriod(start=date(2026, 8, 1), end=date(2026, 9, 1))
AUGUST_WINDOW = PeriodWindow(
    date(2026, 8, 1), date(2026, 9, 1), date(2026, 7, 1), date(2026, 8, 1)
)
ROWS_BY_OPERATOR = [
    {"operator": "Acme", "cur": 5, "prev": 4},
    {"operator": "Beta", "cur": 9, "prev": 7},
]


def _async(factory: Callable[..., Any]) -> Callable[..., Awaitable[Any]]:
    """The route awaits its builder; these doubles return their value directly."""

    async def build(*args: Any, **kwargs: Any) -> Any:
        return factory(*args, **kwargs)

    return build


class _Result:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self.rows = rows


class _Pool:
    """Returns the same rows for every query and records the SQL it ran."""

    def __init__(self, rows: list[dict[str, object]]) -> None:
        self._rows = rows
        self.sql: list[str] = []

    async def execute(self, workspace_id, connection_id, sql, **kwargs: Any):  # noqa: ANN001
        self.sql.append(sql)
        return _Result(self._rows)


def _turn(reading: str) -> TurnResponse:
    return TurnResponse(
        text="",
        tool_calls=[ToolCall("r1", "submit_reading", {"reading": reading})],
        stop_reason="tool_use",
    )


async def _report(workspace_id: uuid.UUID, user_id: uuid.UUID, dataset_id: uuid.UUID):
    conversation = await create_conversation(workspace_id, dataset_id)
    built = await build_report(
        workspace_id,
        user_id=user_id,
        conversation_id=conversation.id,
        dataset_id=dataset_id,
        question="August by operator",
        period=AUGUST,
        window=AUGUST_WINDOW,
        views=[
            ViewToPublish(
                title="Revenue by region",
                sql=BREAKDOWN_SQL,
                reading="North leads.",
                chart={"type": "bar", "x": "region", "y": ["cur"]},
                rows=[{"region": "North", "cur": 110, "prev": 100}],
            ),
            ViewToPublish(
                title="Total revenue",
                sql=PLAIN_SQL,
                reading="Up 10%.",
                chart={"type": "number", "y": ["cur"]},
                rows=[{"cur": 110}],
            ),
        ],
    )
    return built


async def _declare(pin_id: uuid.UUID) -> None:
    """Give the first view its declaration and the breakdown slot in its SQL."""
    async with metadata_session() as session:
        await session.execute(
            text(
                "UPDATE pins SET sql = :sql, breakdown = CAST(:declaration AS jsonb)"
                " WHERE id = :id"
            ),
            {
                "id": pin_id,
                "sql": BREAKDOWN_SQL,
                "declaration": json.dumps(DECLARATION),
            },
        )
        await session.commit()


@pytest.fixture
def report(monkeypatch: pytest.MonkeyPatch) -> Generator[dict[str, Any], None, None]:
    workspace_id, user_id = uuid.uuid4(), uuid.uuid4()
    connection_id, dataset_id = uuid.uuid4(), uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id, role="admin"))
    pool = _Pool(ROWS_BY_OPERATOR)
    import backend.api.routes.dashboards as dashboards_route

    monkeypatch.setattr(dashboards_route, "build_customer_pool", lambda: pool)
    built = run_db(_report(workspace_id, user_id, dataset_id))
    declared_pin, plain_pin = built.pins
    run_db(_declare(declared_pin.id))
    base = f"/api/workspaces/{workspace_id}/dashboards/{built.dashboard.id}"
    try:
        yield {
            "workspace_id": workspace_id,
            "user_id": user_id,
            "dataset_id": dataset_id,
            "dashboard_id": built.dashboard.id,
            "dashboard_version": built.dashboard.version,
            "declared": declared_pin.id,
            "plain": plain_pin.id,
            "base": base,
            "client": TestClient(create_app()),
            "pool": pool,
            "monkeypatch": monkeypatch,
        }
    finally:
        run_db(_cleanup(workspace_id, user_id))


def _data(report: dict[str, Any], tile: str, **params: Any):
    return report["client"].get(
        f"{report['base']}/tiles/{report[tile]}/data",
        params=params,
        headers=_auth(report["user_id"], report["workspace_id"]),
    )


def test_the_default_column_is_served_from_the_saved_result(report) -> None:
    response = _data(report, "declared")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["breakdown"] == "region"
    assert report["pool"].sql == []
    assert '"region"' in body["executed_sql"]


def test_a_chosen_column_runs_that_column_and_redraws_the_chart(report) -> None:
    response = _data(report, "declared", breakdown="operator")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["breakdown"] == "operator"
    ran = report["pool"].sql[-1]
    assert '"operator"' in ran and '"region"' not in ran
    assert '"operator"' in body["executed_sql"]
    assert body["widget_spec"]["label_key"] == "operator"
    # The Reading was written for the default column, so it no longer matches.
    assert body["reading_matches"] is False


def test_a_column_the_view_does_not_offer_falls_back_to_the_default(report) -> None:
    response = _data(report, "declared", breakdown="salary")

    assert response.status_code == 200, response.text
    assert response.json()["breakdown"] == "region"
    assert all('"salary"' not in sql for sql in report["pool"].sql)


def test_a_choice_on_a_view_without_a_declaration_is_ignored(report) -> None:
    plain = _data(report, "plain")
    chosen = _data(report, "plain", breakdown="operator")

    assert chosen.status_code == 200, chosen.text
    assert chosen.json() == plain.json()
    assert chosen.json()["breakdown"] is None


def test_update_reading_stamps_the_column_and_matches_only_that_column(
    report,
) -> None:
    model = FakeInsightClient([_turn("Acme leads on operator.")])
    import backend.api.routes.dashboards as dashboards_route

    report["monkeypatch"].setattr(
        dashboards_route, "build_insight_client", _async(lambda ws: model)
    )

    response = report["client"].post(
        f"{report['base']}/tiles/{report['declared']}/reading",
        headers=_auth(report["user_id"], report["workspace_id"]),
        json={"filters": [], "breakdown": "operator"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["reading_label"]["breakdown"] == "operator"
    assert (
        _data(report, "declared", breakdown="operator").json()["reading_matches"]
        is True
    )
    assert _data(report, "declared").json()["reading_matches"] is False


def test_publishing_freezes_the_declaration_and_readers_can_switch(report) -> None:
    # Publishing needs an accepted title (what the editor's title PATCH does).
    accepted = run_db(
        update_dashboard(
            report["workspace_id"],
            report["dashboard_id"],
            title="Revenue report",
            expected_version=report["dashboard_version"],
            accept_title=True,
        )
    )
    assert accepted is not None and accepted != "version_conflict"
    published = report["client"].post(
        f"{report['base']}/publish",
        headers=_auth(report["user_id"], report["workspace_id"]),
        json={"expected_version": accepted.version},
    )
    assert published.status_code == 201, published.text

    version = run_db(get_report_version(report["workspace_id"], report["dashboard_id"]))
    assert version is not None
    snapshot = version.tile_snapshots[str(report["declared"])]
    assert snapshot["breakdown"] == DECLARATION

    response = report["client"].get(
        f"{report['base']}/tiles/{report['declared']}/data",
        params={"breakdown": "operator", "source": "published"},
        headers=_auth(report["user_id"], report["workspace_id"]),
    )
    assert response.status_code == 200, response.text
    assert response.json()["breakdown"] == "operator"


def test_csv_export_takes_the_chosen_column(report) -> None:
    response = report["client"].get(
        f"{report['base']}/tiles/{report['declared']}/export.csv",
        params={"breakdown": "operator", "source": "draft"},
        headers=_auth(report["user_id"], report["workspace_id"]),
    )

    assert response.status_code == 200, response.text
    assert "operator" in response.text.splitlines()[0]
    assert "Acme" in response.text


def test_date_window_is_unchanged_by_breakdown(report) -> None:
    # Only the column moves: the default window still serves the saved result.
    body = _data(report, "declared", breakdown="region").json()

    assert body["window"]["period_start"] == "2026-08-01"
    assert body["breakdown"] == "region"
    assert date.fromisoformat(body["window"]["period_end"]) == date(2026, 9, 1)
