from __future__ import annotations

import copy
import uuid
from datetime import UTC, datetime

import pytest
from backend.kept_answers.eligibility import EMPTY_RESULT_REASON
from backend.kept_answers.visual_view import (
    NO_QUERY_REASON,
    NOTHING_TO_KEEP_REASON,
    select_answer_visuals,
    visual_keep_decision,
    visual_keep_decisions,
    visual_keep_payload,
    visual_view,
)
from backend.storage.conversations import StoredConversationTurn

CONTENT = (
    "Orders grew to 42 this week.\n\n"
    "[[visual:answer]]\n\n"
    "Most of that came from the north.\n\n"
    "[[visual:regions]]\n\n"
    "Returns stayed flat.\n\n"
    "[[visual:empty]]\n"
)


def _spec(label: str, key: str, value: str) -> dict[str, object]:
    return {
        "widget": "single_number",
        "version": 1,
        "eyebrow": "Metric",
        "label": label,
        "value": value,
        "value_key": key,
    }


def _run(query_id: str, sql: str, rows: list[dict[str, object]]) -> dict[str, object]:
    return {
        "query_id": query_id,
        "sql": sql,
        "purpose": "answer",
        "row_count": len(rows),
        "result_sample": rows,
        "designated": True,
    }


def _turn(**overrides: object) -> StoredConversationTurn:
    base = StoredConversationTurn(
        id=uuid.uuid4(),
        conversation_id=uuid.uuid4(),
        sequence=2,
        role="assistant",
        content=CONTENT,
        sql_runs=[
            _run("q-answer", "SELECT 42 AS orders", [{"orders": 42}]),
            _run("q-regions", "SELECT 7 AS north", [{"north": 7}]),
            _run("q-empty", "SELECT 0 AS returns WHERE false", []),
        ],
        widget_spec=_spec("Orders", "orders", "42"),
        semantic_layer_version="semantic-v1",
        context_policy_version="quality-v1",
        seeded_from_pin_id=None,
        seeded_mode=None,
        thinking_trace=[],
        follow_ups=[],
        state="complete",
        origin=None,
        created_at=datetime.now(UTC),
        visuals=[
            {
                "id": "answer",
                "title": "Orders",
                "sql": "SELECT 42 AS orders",
                "chart": {},
                "query_id": "q-answer",
                "widget_spec": _spec("Orders", "orders", "42"),
            },
            {
                "id": "regions",
                "title": "North orders",
                "sql": "SELECT 7 AS north",
                "chart": {},
                "query_id": "q-regions",
                "widget_spec": _spec("North orders", "north", "7"),
            },
            {
                "id": "empty",
                "title": "Returns",
                "sql": "SELECT 0 AS returns WHERE false",
                "chart": {},
                "query_id": "q-empty",
                "widget_spec": _spec("Returns", "returns", "0"),
            },
        ],
    )
    from dataclasses import replace

    return replace(base, **overrides)  # type: ignore[arg-type]


def _designated(turn: StoredConversationTurn) -> list[str]:
    return [str(run["query_id"]) for run in turn.sql_runs if run.get("designated")]


def test_answer_visual_view_carries_the_whole_text_without_markers() -> None:
    view = visual_view(_turn(), "answer")
    assert view is not None
    assert "[[visual:" not in (view.content or "")
    assert "Orders grew to 42 this week." in (view.content or "")
    assert "Returns stayed flat." in (view.content or "")
    assert view.widget_spec is not None and view.widget_spec["value_key"] == "orders"
    assert _designated(view) == ["q-answer"]


def test_none_means_the_answer_visual() -> None:
    view = visual_view(_turn(), None)
    assert view is not None and _designated(view) == ["q-answer"]


def test_supporting_visual_view_is_that_visual_alone() -> None:
    view = visual_view(_turn(), "regions")
    assert view is not None
    assert view.widget_spec is not None and view.widget_spec["value_key"] == "north"
    assert _designated(view) == ["q-regions"]
    assert view.content == "Most of that came from the north."
    assert len(view.sql_runs) == 3


def test_view_never_mutates_the_stored_turn() -> None:
    turn = _turn()
    before = copy.deepcopy(turn.sql_runs)
    visual_view(turn, "regions")
    assert turn.sql_runs == before


def test_unknown_visual_has_no_view() -> None:
    assert visual_view(_turn(), "nope") is None
    assert visual_keep_decision(_turn(), "nope") is None


def test_turn_without_visuals_is_the_answer_visual_only() -> None:
    legacy = _turn(visuals=None, content="Orders were 42.\n\n[[visual:answer]]")
    view = visual_view(legacy, "answer")
    assert view is not None
    assert view.content == "Orders were 42."
    assert view.widget_spec == legacy.widget_spec
    assert visual_view(legacy, "regions") is None
    assert list(visual_keep_decisions(legacy)) == ["answer"]


def test_visual_placed_first_carries_the_whole_text() -> None:
    turn = _turn(content="[[visual:answer]]\n\n[[visual:regions]]\n\nAfter.")
    view = visual_view(turn, "regions")
    assert view is not None and view.content == "After."


def test_visual_whose_run_is_missing_is_refused_with_its_own_reason() -> None:
    turn = _turn(sql_runs=[_run("q-answer", "SELECT 42 AS orders", [{"orders": 42}])])
    view = visual_view(turn, "regions")
    assert view is not None and _designated(view) == []
    decision = visual_keep_decision(turn, "regions")
    assert decision is not None
    assert decision.eligible is False and decision.reason == NO_QUERY_REASON


def test_visual_without_a_widget_has_nothing_to_keep() -> None:
    turn = _turn()
    assert turn.visuals is not None
    turn.visuals[1]["widget_spec"] = None
    decision = visual_keep_decision(turn, "regions")
    assert decision is not None and decision.reason == NOTHING_TO_KEEP_REASON


def test_decisions_are_per_visual_and_one_refusal_spares_the_others() -> None:
    decisions = visual_keep_decisions(_turn())
    assert set(decisions) == {"answer", "regions", "empty"}
    assert decisions["answer"].eligible is True
    assert decisions["regions"].eligible is True
    assert decisions["empty"].eligible is False
    assert decisions["empty"].reason == EMPTY_RESULT_REASON
    payload = visual_keep_payload(_turn())
    assert payload["answer"].reason is None
    assert payload["empty"].reason == EMPTY_RESULT_REASON


def test_answer_selection_uses_placement_order_and_rejects_malformed_refs() -> None:
    turn = _turn(
        content="[[visual:regions]]\n\n[[visual:answer]]",
    )
    assert [item.visual_id for item in select_answer_visuals(turn)] == [
        "regions",
        "answer",
    ]

    assert turn.visuals is not None
    duplicate_ids = _turn(visuals=[turn.visuals[0], turn.visuals[0]])
    with pytest.raises(ValueError, match="duplicate visual ids"):
        select_answer_visuals(duplicate_ids)

    unknown_ref = _turn(content="[[visual:not-stored]]")
    with pytest.raises(ValueError, match="unknown visual"):
        select_answer_visuals(unknown_ref)
