"""Dashboard list-page summary — deep-module + endpoint coverage.

Exercises ``backend.api.dashboard_list_summary.summarize_dashboards`` against
the test database: ``tile_count`` excludes decorations, ``last_edited_at``
derives from ``dashboard_operations`` (falling back to ``created_at``), and
``tile_previews`` carries kind/title/position with missing/soft-deleted pins
degrading to nulls, capped at 8, sorted by (y, x). One endpoint-level test
confirms the new fields make it onto ``GET .../dashboards``.

Fixture helpers (``_seed``, ``_cleanup``, ``_auth``, ``_pin_draft``,
``run_db``) are reused from ``test_dashboard_authoring_api`` — same
conventions as ``test_dashboard_operations_api.py``.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.api.app import create_app
from backend.api.dashboard_list_summary import summarize_dashboards
from backend.api.tests.dashboard_api_fixtures import (
    _auth,
    _cleanup,
    _pin_draft,
    _seed,
    run_db,
    seed_report_response,
)
from backend.shared.db import metadata_session
from backend.storage.dashboards import (
    DashboardDraft,
    append_decoration_to_layout,
    append_pin_to_layout,
    create_dashboard,
)
from backend.storage.pins import create_pin, soft_delete_pin


async def _insert_operation_at(
    workspace_id: uuid.UUID,
    dashboard_id: uuid.UUID,
    *,
    seq: int,
    created_at: datetime,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                """
                INSERT INTO dashboard_operations (
                    id, workspace_id, dashboard_id, seq, op_type, status,
                    source, payload, summary, created_at
                ) VALUES (
                    :id, :ws, :dash, :seq, 'retitle_dashboard', 'applied',
                    'manual', '{}'::jsonb, 'test op', :created_at
                )
                """
            ),
            {
                "id": uuid.uuid4(),
                "ws": workspace_id,
                "dash": dashboard_id,
                "seq": seq,
                "created_at": created_at,
            },
        )
        await session.commit()


def test_tile_count_excludes_decorations_and_empty_layout_is_zero() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))
    try:
        empty_dashboard = run_db(
            create_dashboard(
                workspace_id,
                DashboardDraft(dataset_id=dataset_id, title="Empty", created_by=None),
            )
        )

        populated = run_db(
            create_dashboard(
                workspace_id,
                DashboardDraft(
                    dataset_id=dataset_id, title="Populated", created_by=None
                ),
            )
        )
        decorated = run_db(
            append_decoration_to_layout(
                workspace_id,
                populated.id,
                item_id="heading-1",
                widget_spec={
                    "widget": "section_heading",
                    "version": 1,
                    "text": "Overview",
                },
                x=0,
                y=0,
                w=12,
                h=2,
            )
        )
        assert decorated is not None
        populated = decorated
        pin_a = run_db(
            create_pin(
                workspace_id,
                _pin_draft(
                    dataset_id,
                    title="A",
                    widget_spec={"widget": "single_number", "version": 1},
                ),
            )
        )
        pin_b = run_db(
            create_pin(
                workspace_id,
                _pin_draft(
                    dataset_id,
                    title="B",
                    widget_spec={"widget": "time_trend", "version": 1},
                ),
            )
        )
        with_pin_a = run_db(
            append_pin_to_layout(workspace_id, populated.id, pin_id=pin_a.id, w=6, h=4)
        )
        assert with_pin_a is not None and with_pin_a != "version_conflict"
        populated = with_pin_a
        with_pin_b = run_db(
            append_pin_to_layout(workspace_id, populated.id, pin_id=pin_b.id, w=6, h=4)
        )
        assert with_pin_b is not None and with_pin_b != "version_conflict"
        populated = with_pin_b

        summaries = run_db(
            summarize_dashboards(workspace_id, [empty_dashboard, populated])
        )

        assert summaries[empty_dashboard.id].tile_count == 0
        assert summaries[empty_dashboard.id].tile_previews == []
        # 3 layout items (1 decoration + 2 pins) -> tile_count excludes the
        # decoration.
        assert summaries[populated.id].tile_count == 2
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_last_edited_at_falls_back_to_created_at_without_ops() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))
    try:
        dashboard = run_db(
            create_dashboard(
                workspace_id,
                DashboardDraft(
                    dataset_id=dataset_id, title="No ops", created_by=None
                ),
            )
        )

        summaries = run_db(summarize_dashboards(workspace_id, [dashboard]))

        assert summaries[dashboard.id].last_edited_at == dashboard.created_at
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_last_edited_at_picks_max_operation_created_at() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))
    try:
        dashboard = run_db(
            create_dashboard(
                workspace_id,
                DashboardDraft(
                    dataset_id=dataset_id, title="With ops", created_by=None
                ),
            )
        )

        older = datetime.now(UTC) - timedelta(hours=2)
        newer = datetime.now(UTC) - timedelta(hours=1)
        # Insert the newer op first to prove the *max*, not insertion order or
        # seq order, determines last_edited_at.
        run_db(
            _insert_operation_at(
                workspace_id, dashboard.id, seq=1, created_at=newer
            )
        )
        run_db(
            _insert_operation_at(
                workspace_id, dashboard.id, seq=2, created_at=older
            )
        )

        summaries = run_db(summarize_dashboards(workspace_id, [dashboard]))

        assert summaries[dashboard.id].last_edited_at == newer
        assert summaries[dashboard.id].last_edited_at != dashboard.created_at
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_tile_previews_kind_title_missing_pin_cap_and_sort() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))
    try:
        dashboard = run_db(
            create_dashboard(
                workspace_id,
                DashboardDraft(
                    dataset_id=dataset_id, title="Gallery card", created_by=None
                ),
            )
        )

        pin_a = run_db(
            create_pin(
                workspace_id,
                _pin_draft(
                    dataset_id,
                    title="Revenue",
                    widget_spec={"widget": "single_number", "version": 1},
                ),
            )
        )
        pin_b = run_db(
            create_pin(
                workspace_id,
                _pin_draft(
                    dataset_id,
                    title="Trend",
                    widget_spec={"widget": "time_trend", "version": 1},
                ),
            )
        )
        pin_c = run_db(
            create_pin(
                workspace_id,
                _pin_draft(
                    dataset_id,
                    title="Table",
                    widget_spec={"widget": "tabular", "version": 1},
                ),
            )
        )
        pin_deleted = run_db(
            create_pin(
                workspace_id,
                _pin_draft(
                    dataset_id,
                    title="Gone",
                    widget_spec={"widget": "prose", "version": 1},
                ),
            )
        )
        pin_e = run_db(
            create_pin(
                workspace_id,
                _pin_draft(
                    dataset_id,
                    title="Ranked",
                    widget_spec={"widget": "ranked_breakdown", "version": 1},
                ),
            )
        )
        pin_f = run_db(
            create_pin(
                workspace_id,
                _pin_draft(
                    dataset_id,
                    title="Pivot",
                    widget_spec={"widget": "pivot_table", "version": 1},
                ),
            )
        )
        pin_g = run_db(
            create_pin(
                workspace_id,
                _pin_draft(
                    dataset_id,
                    title="Overflow",
                    widget_spec={"widget": "prose", "version": 1},
                ),
            )
        )

        run_db(soft_delete_pin(workspace_id, pin_deleted.id))
        missing_pin_id = uuid.uuid4()  # never created

        decorated = run_db(
            append_decoration_to_layout(
                workspace_id,
                dashboard.id,
                item_id="heading-1",
                widget_spec={
                    "widget": "section_heading",
                    "version": 1,
                    "text": "Overview",
                },
                x=0,
                y=0,
                w=3,
                h=1,
            )
        )
        assert decorated is not None
        dashboard = decorated
        for pin_id, x, y in (
            (pin_a.id, 3, 0),
            (pin_b.id, 6, 0),
            (pin_c.id, 9, 0),
            (pin_deleted.id, 0, 1),
            (missing_pin_id, 3, 1),
            (pin_e.id, 6, 1),
            (pin_f.id, 9, 1),
            (pin_g.id, 0, 2),
        ):
            with_pin = run_db(
                append_pin_to_layout(
                    workspace_id,
                    dashboard.id,
                    pin_id=pin_id,
                    x=x,
                    y=y,
                    w=3,
                    h=1,
                )
            )
            assert with_pin is not None and with_pin != "version_conflict"
            dashboard = with_pin

        summaries = run_db(summarize_dashboards(workspace_id, [dashboard]))
        summary = summaries[dashboard.id]

        # 9 layout items total: 1 decoration + 8 pin-type items (the
        # soft-deleted and never-created ones still count as tiles).
        assert summary.tile_count == 8

        assert len(summary.tile_previews) == 8  # capped; the 9th (y=2) dropped
        positions = [(p.y, p.x) for p in summary.tile_previews]
        assert positions == sorted(positions)
        assert positions == [
            (0, 0),
            (0, 3),
            (0, 6),
            (0, 9),
            (1, 0),
            (1, 3),
            (1, 6),
            (1, 9),
        ]
        assert [p.kind for p in summary.tile_previews] == [
            "section_heading",
            "single_number",
            "time_trend",
            "tabular",
            None,  # soft-deleted pin
            None,  # missing pin
            "ranked_breakdown",
            "pivot_table",
        ]
        assert [p.title for p in summary.tile_previews] == [
            "Overview",
            "Revenue",
            "Trend",
            "Table",
            None,
            None,
            "Ranked",
            "Pivot",
        ]
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_list_dashboards_endpoint_surfaces_gallery_metadata() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()

    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))
    try:
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/dashboards"

        created = seed_report_response(
            base, json={"title": "Q1 Revenue"}, headers=headers
        )
        assert created.status_code == 201, created.text
        dashboard_id = created.json()["id"]

        pin = run_db(
            create_pin(
                workspace_id,
                _pin_draft(
                    dataset_id,
                    title="Total revenue",
                    widget_spec={"widget": "single_number", "version": 1},
                ),
            )
        )
        run_db(
            append_pin_to_layout(
                workspace_id,
                uuid.UUID(dashboard_id),
                pin_id=pin.id,
                w=6,
                h=4,
            )
        )

        resp = client.get(base, headers=headers)
        assert resp.status_code == 200, resp.text
        items = resp.json()
        assert len(items) == 1
        item = items[0]

        assert item["visibility"] == "dataset"
        assert item["tile_count"] == 1
        assert item["last_edited_at"] is not None
        assert item["tile_previews"] == [
            {
                "kind": "single_number",
                "title": "Total revenue",
                "x": 0,
                "y": 0,
                "w": 6,
                "h": 4,
            }
        ]
    finally:
        run_db(_cleanup(workspace_id, user_id))
