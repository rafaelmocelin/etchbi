"""A view's breakdown declaration as edit_report saves it and the surface shows it.

No database: the pin write is captured, and the surface's pin read is replaced.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from backend.reports import context, edit
from backend.reports.view_run import EditableView, ViewChange

BREAKDOWN: dict[str, object] = {
    "options": [{"column": "region", "label": "Region"}, {"column": "operator"}],
    "default": "region",
}
SLOT_SQL = (
    "SELECT {{breakdown}}, SUM(x) AS cur FROM t WHERE d >= {{period_start}} "
    "AND d < {{period_end}} GROUP BY {{breakdown}}"
)
PLAIN_SQL = (
    "SELECT SUM(x) AS cur FROM t WHERE d >= {{period_start}} AND d < {{period_end}}"
)
LABEL: dict[str, object] = {
    "written_at": "2026-10-28T00:00:00+00:00",
    "period_start": "2026-08-01",
    "period_end": "2026-09-01",
    "previous_start": "2026-07-01",
    "previous_end": "2026-08-01",
    "filters": [],
}
ROWS: list[dict[str, object]] = [{"region": "Europe", "cur": 120}]
STAMP = datetime(2026, 10, 28, tzinfo=UTC)


class _Drafts:
    def __init__(self) -> None:
        self.drafts: list[Any] = []

    async def __call__(
        self,
        session: object,
        workspace_id: object,
        dashboard_id: object,
        draft: Any,
        **_kwargs: object,
    ) -> SimpleNamespace:
        del session, workspace_id, dashboard_id
        self.drafts.append(draft)
        return SimpleNamespace(
            id=uuid.uuid4(),
            title=draft.title,
            widget_spec=draft.widget_spec,
            last_refreshed_at=None,
        )


@pytest.fixture
def drafts(monkeypatch: pytest.MonkeyPatch) -> _Drafts:
    captured = _Drafts()
    monkeypatch.setattr(edit, "persist_pin_in_session", captured)
    return captured


def _old_pin(*, sql: str = SLOT_SQL, breakdown: object = BREAKDOWN) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        title="Revenue by group",
        sql=sql,
        widget_spec={"widget": "tabular", "version": 1},
        prose="Reading.",
        reading_label=LABEL,
        original_question="Revenue?",
        statements=None,
        last_result_rows=ROWS,
        last_refreshed_at=None,
        breakdown=breakdown,
    )


async def _update(old: SimpleNamespace, change: ViewChange) -> None:
    await edit._update_pin(
        None,
        uuid.uuid4(),
        uuid.uuid4(),
        user_id=None,
        conversation_id=uuid.uuid4(),
        dataset_id=uuid.uuid4(),
        old=old,  # type: ignore[arg-type]
        change=change,
        keep_title=False,
        period_json=None,
        label=LABEL,
        stamp=STAMP,
        semantic_layer_version=None,
    )


def test_an_update_whose_new_sql_drops_the_slot_drops_the_declaration(
    drafts: _Drafts,
) -> None:
    change = ViewChange(
        action="update",
        view_id="v",
        sql=PLAIN_SQL,
        reading="One total now.",
        rows=ROWS,
        chart={"type": "table"},
    )
    asyncio.run(_update(_old_pin(), change))

    (draft,) = drafts.drafts
    assert draft.breakdown is None
    assert "breakdown" not in (draft.reading_label or {})


def test_an_update_that_keeps_the_slot_keeps_the_declaration(drafts: _Drafts) -> None:
    change = ViewChange(
        action="update",
        view_id="v",
        title="Revenue by group, renamed",
        rows=ROWS,
        chart={"type": "table"},
    )
    asyncio.run(_update(_old_pin(), change))

    (draft,) = drafts.drafts
    assert draft.breakdown == BREAKDOWN


def test_an_update_that_gives_a_declaration_replaces_the_old_one(
    drafts: _Drafts,
) -> None:
    new: dict[str, object] = {
        "options": [{"column": "operator"}, {"column": "region"}],
        "default": "operator",
    }
    change = ViewChange(
        action="update",
        view_id="v",
        rows=ROWS,
        chart={"type": "table"},
        breakdown=new,
    )
    asyncio.run(_update(_old_pin(), change))

    (draft,) = drafts.drafts
    assert draft.breakdown == new


def test_a_reading_written_for_a_breakdown_names_its_default_column(
    drafts: _Drafts,
) -> None:
    change = ViewChange(
        action="update",
        view_id="v",
        sql=SLOT_SQL,
        reading="Reading by operator.",
        rows=ROWS,
        chart={"type": "table"},
        breakdown={**BREAKDOWN, "default": "region"},
    )
    asyncio.run(_update(_old_pin(breakdown=None), change))

    (draft,) = drafts.drafts
    assert draft.reading_label is not None
    assert draft.reading_label["breakdown"] == "region"


def test_an_added_view_with_a_declaration_carries_it(drafts: _Drafts) -> None:
    change = ViewChange(
        action="add",
        title="Revenue by group",
        sql=SLOT_SQL,
        reading="R",
        rows=ROWS,
        chart={"type": "table"},
        breakdown=BREAKDOWN,
    )
    asyncio.run(
        edit._add_pin(
            None,
            uuid.uuid4(),
            uuid.uuid4(),
            user_id=None,
            conversation_id=uuid.uuid4(),
            dataset_id=uuid.uuid4(),
            question="Revenue?",
            change=change,
            period_json=None,
            label=LABEL,
            stamp=STAMP,
            semantic_layer_version=None,
        )
    )

    (draft,) = drafts.drafts
    assert draft.breakdown == BREAKDOWN
    assert draft.reading_label is not None
    assert draft.reading_label["breakdown"] == "region"


def test_the_working_surface_lists_a_breakdown_and_its_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pin_id = str(uuid.uuid4())
    pins = {
        pin_id: {
            "id": pin_id,
            "title": "Revenue by group",
            "widget_spec": {"widget": "tabular"},
            "sql": SLOT_SQL,
            "prose": "Reading.",
            "reading_label": LABEL,
            "breakdown": BREAKDOWN,
        }
    }

    async def fake_pins(_workspace_id: object, _dashboard: object) -> dict[str, Any]:
        return pins

    monkeypatch.setattr(context, "_load_layout_pins", fake_pins)
    dashboard = SimpleNamespace(title="Revenue", controls={}, layout=[{"i": pin_id}])
    workspace_id = uuid.uuid4()

    block = asyncio.run(context.report_surface_block(workspace_id, dashboard))  # type: ignore[arg-type]
    views = asyncio.run(context.load_editable_views(workspace_id, dashboard))  # type: ignore[arg-type]

    assert "    Breakdown: region (default), operator" in block
    assert views[pin_id] == EditableView(
        view_id=pin_id,
        title="Revenue by group",
        sql=SLOT_SQL,
        reading="Reading.",
        chart={"type": "table"},
        breakdown=BREAKDOWN,
    )
