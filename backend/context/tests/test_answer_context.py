"""The context for a chat Answer: the baseline's inputs plus Lasting preferences."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from backend.context.answer_context import (
    ANSWER_CONTEXT_POLICY_VERSION,
    AnswerContextRequest,
    compile_answer,
    lasting_preferences,
    load_answer_skill,
)
from backend.context.history import (
    HISTORY_ROW_CAP,
    HistorySql,
    HistoryTurn,
    history_turns_from_stored,
    render_answer,
    select_history_turns,
)
from backend.context.knowledge import AuthorizedDatasetKnowledge
from backend.context.preferences import StructuredMemory, make_memory_entry
from backend.models.prompt_assembler import count_cache_points


def _knowledge() -> AuthorizedDatasetKnowledge:
    return AuthorizedDatasetKnowledge(
        workspace_id="ws-1",
        dataset_id="ds-1",
        relation_ref='"public"."orders"',
        semantic_layer={
            "version": 1,
            "table": {
                "grain": "One row per order",
                "canonical_timestamp": "ordered_at",
            },
            "columns": [{"name": "total_usd", "role": "measure"}],
            "metrics": [
                {
                    "name": "revenue",
                    "expression_sql": "SUM(total_usd)",
                    "format": "integer",
                }
            ],
        },
        semantic_version="etag-abc",
        profiling={},
        authorized_workspace_id="ws-1",
        authorized_dataset_id="ds-1",
    )


def _entry(
    key: str,
    content: str,
    *,
    source_kind: str = "user_explicit",
    category: str = "preference",
    sequence: int = 1,
    scope_kind: str = "conversation",
    conversation_id: str | None = "conv-1",
    actor_id: str | None = None,
) -> Any:
    return make_memory_entry(
        key=key,
        category=category,  # type: ignore[arg-type]
        content=content,
        source_turn_id=f"turn-{sequence}",
        source_turn_sequence=sequence,
        dataset_id="ds-1",
        semantic_layer_version="etag-abc",
        source_kind=source_kind,  # type: ignore[arg-type]
        scope_kind=scope_kind,  # type: ignore[arg-type]
        conversation_id=conversation_id,
        actor_id=actor_id,
    )


def _text(system: list[dict[str, object]]) -> str:
    return "\n".join(str(block["text"]) for block in system if "text" in block)


def test_system_prompt_is_the_answer_skill_then_the_dataset_with_cache_points() -> None:
    compiled = compile_answer(
        AnswerContextRequest(
            workspace_id="ws-1",
            dataset=_knowledge(),
            current_request="What was revenue?",
            conversation_id="conv-1",
        )
    )

    assert compiled.system[0]["text"] == load_answer_skill()
    assert "# Dataset knowledge" in str(compiled.system[2]["text"])
    assert "Query exactly:" in str(compiled.system[2]["text"])
    assert count_cache_points(system=compiled.system) == 2
    assert compiled.manifest.policy_version == ANSWER_CONTEXT_POLICY_VERSION


def test_report_request_preserves_the_answer_and_tracks_its_instructions() -> None:
    from backend.agents.model_client import MODEL_SKILL_VERSION

    earlier = "Total revenue.\n\n[[visual:answer]]\n\nBy site.\n\n[[visual:sites]]"
    request = "Put the finding in a Report and add a trend."
    compiled = compile_answer(
        AnswerContextRequest(
            workspace_id="ws-1",
            dataset=_knowledge(),
            current_request=request,
            history=[HistoryTurn(question="Revenue?", answer_markdown=earlier)],
        )
    )

    instructions = compiled.manifest.sections[0]
    assert instructions.source_id == "answer"
    assert instructions.source_version == f"v{MODEL_SKILL_VERSION}" == "v6"
    assert compiled.messages[-2]["content"] == [{"text": earlier}]
    assert compiled.messages[-1]["content"] == [{"text": request}]


def test_the_current_question_is_the_last_message() -> None:
    compiled = compile_answer(
        AnswerContextRequest(
            workspace_id="ws-1",
            dataset=_knowledge(),
            current_request="What was revenue?",
            history=[
                HistoryTurn(question="Earlier?", answer_markdown="Earlier answer.")
            ],
        )
    )

    assert [message["role"] for message in compiled.messages] == [
        "user",
        "assistant",
        "user",
    ]
    assert compiled.messages[-1]["content"] == [{"text": "What was revenue?"}]


def test_report_tool_docs_follow_the_skill() -> None:
    compiled = compile_answer(
        AnswerContextRequest(
            workspace_id="ws-1",
            dataset=_knowledge(),
            current_request="Q",
            role_instructions_suffix="## propose_report\nUse it for reports.",
        )
    )

    assert str(compiled.system[0]["text"]).startswith(load_answer_skill())
    assert "propose_report" in str(compiled.system[0]["text"])


def test_lasting_preferences_are_included_and_automatic_entries_are_not() -> None:
    memory = StructuredMemory(
        entries=[
            _entry("units", "Show revenue in euros."),
            _entry(
                "assumption:1",
                "Assumed March means March 2026.",
                source_kind="analysis_contract",
                category="assumption",
            ),
            _entry(
                "result:abc",
                "Validated result for: revenue",
                source_kind="validated_artifact",
                category="fact",
            ),
        ]
    )

    compiled = compile_answer(
        AnswerContextRequest(
            workspace_id="ws-1",
            dataset=_knowledge(),
            current_request="What was revenue?",
            memory=memory,
            conversation_id="conv-1",
        )
    )

    text = _text(compiled.system)
    assert "# Lasting preferences" in text
    assert "Show revenue in euros." in text
    assert "Assumed March" not in text
    assert "Validated result" not in text
    section = next(
        s for s in compiled.manifest.sections if s.name == "lasting_preferences"
    )
    assert section.status == "included"
    assert len(section.selected_ids) == 1


def test_no_preferences_leaves_out_the_section() -> None:
    compiled = compile_answer(
        AnswerContextRequest(
            workspace_id="ws-1", dataset=_knowledge(), current_request="Q"
        )
    )

    assert "Lasting preferences" not in _text(compiled.system)
    section = next(
        s for s in compiled.manifest.sections if s.name == "lasting_preferences"
    )
    assert section.status == "omitted"


def test_preferences_follow_their_scope() -> None:
    memory = StructuredMemory(
        entries=[
            _entry("a", "Mine in this conversation.", sequence=1),
            _entry("b", "Another conversation.", conversation_id="conv-2"),
            _entry(
                "c",
                "Mine across conversations.",
                sequence=2,
                scope_kind="user_dataset",
                conversation_id=None,
                actor_id="user-1",
            ),
            _entry(
                "d",
                "Someone else's.",
                scope_kind="user_dataset",
                conversation_id=None,
                actor_id="user-2",
            ),
            _entry(
                "e",
                "A report's.",
                scope_kind="report",
                conversation_id=None,
            ),
        ]
    )

    chosen = lasting_preferences(
        memory,
        dataset_id="ds-1",
        semantic_version="etag-abc",
        conversation_id="conv-1",
        report_id=None,
        actor_id="user-1",
    )

    assert [entry.content for entry in chosen] == [
        "Mine in this conversation.",
        "Mine across conversations.",
    ]


def test_every_preference_is_included_without_word_overlap() -> None:
    memory = StructuredMemory(
        entries=[
            _entry(f"k{i}", f"Preference {i} about nothing asked.", sequence=i)
            for i in range(5)
        ]
    )

    chosen = lasting_preferences(
        memory,
        dataset_id="ds-1",
        semantic_version="etag-abc",
        conversation_id="conv-1",
        report_id=None,
        actor_id=None,
    )

    assert len(chosen) == 5


def test_manifest_has_section_sizes_for_every_part_of_the_prompt() -> None:
    compiled = compile_answer(
        AnswerContextRequest(
            workspace_id="ws-1",
            dataset=_knowledge(),
            current_request="What was revenue?",
            history=[
                HistoryTurn(question="Earlier?", answer_markdown="Earlier answer.")
            ],
            surface_state="Report: Weekly review (3 tiles)",
        )
    )

    manifest = compiled.manifest
    sizes = {section.name: section.estimated_chars for section in manifest.sections}
    assert sizes["role_instructions"] == len(load_answer_skill())
    assert sizes["dataset_knowledge"] > 0
    assert sizes["conversation_history"] > 0
    assert sizes["current_request"] == len("What was revenue?")
    assert sizes["working_surface"] > 0
    assert manifest.estimated_tokens > 0
    assert manifest.role == "answer"
    assert "analysis_contract" not in sizes
    assert "dashboard_brief" not in sizes


def test_report_blocks_are_omitted_when_absent() -> None:
    compiled = compile_answer(
        AnswerContextRequest(
            workspace_id="ws-1", dataset=_knowledge(), current_request="Q"
        )
    )

    names = {section.name for section in compiled.manifest.sections}
    assert names == {
        "role_instructions",
        "dataset_knowledge",
        "conversation_history",
        "lasting_preferences",
        "current_request",
        "tool_loop",
    }


# --- history ----------------------------------------------------------------


def _turn(index: int, size: int = 100) -> HistoryTurn:
    return HistoryTurn(question=f"Question {index}", answer_markdown="x" * size)


def test_history_rows_are_capped_at_fifty() -> None:
    rows = [{"n": index} for index in range(80)]
    turn = HistoryTurn(
        question="Q",
        answer_markdown="Answer.",
        queries=[HistorySql(sql="SELECT n", rows=rows, row_count=80)],
    )

    compiled = compile_answer(
        AnswerContextRequest(
            workspace_id="ws-1",
            dataset=_knowledge(),
            current_request="Next?",
            history=[turn],
        )
    )

    rendered = str(compiled.messages[1]["content"])
    assert "first 50 of 80 rows" in rendered
    assert json.dumps({"n": HISTORY_ROW_CAP - 1}) in rendered
    assert json.dumps({"n": HISTORY_ROW_CAP}) not in rendered


def test_only_the_last_ten_exchanges_are_carried() -> None:
    kept, dropped = select_history_turns([_turn(index) for index in range(14)])

    assert [turn.question for turn in kept] == [f"Question {i}" for i in range(4, 14)]
    assert dropped == 4


def test_oldest_exchanges_are_dropped_first_over_the_character_budget() -> None:
    kept, dropped = select_history_turns(
        [_turn(index, size=1000) for index in range(6)], char_budget=2500
    )

    assert [turn.question for turn in kept] == ["Question 4", "Question 5"]
    assert dropped == 4


def test_the_newest_exchange_is_kept_even_when_it_alone_exceeds_the_budget() -> None:
    kept, dropped = select_history_turns(
        [_turn(0), _turn(1, size=9000)], char_budget=100
    )

    assert [turn.question for turn in kept] == ["Question 1"]
    assert dropped == 1


def test_a_dropped_turn_is_recorded_on_the_manifest() -> None:
    compiled = compile_answer(
        AnswerContextRequest(
            workspace_id="ws-1",
            dataset=_knowledge(),
            current_request="Q",
            history=[_turn(index) for index in range(12)],
        )
    )

    section = next(
        s for s in compiled.manifest.sections if s.name == "conversation_history"
    )
    assert section.status == "truncated"
    assert section.truncation_reason is not None
    assert "2" in section.truncation_reason


@dataclass
class _Stored:
    role: str
    content: str | None
    sql_runs: list[dict[str, object]] = field(default_factory=list)


def test_stored_turns_become_exchanges_with_the_designated_runs_rows() -> None:
    stored = [
        _Stored("user", "How many orders?"),
        _Stored(
            "assistant",
            "42 orders.",
            [
                {"sql": "SELECT 0", "row_count": 1, "result_sample": [{"x": 0}]},
                {
                    "sql": "SELECT count(*) AS orders FROM t",
                    "row_count": 1,
                    "result_sample": [{"orders": 42}],
                    "designated": True,
                },
                {"sql": "SELECT 9", "row_count": 1, "result_sample": [{"x": 9}]},
            ],
        ),
        _Stored("user", "Unanswered question"),
    ]

    exchanges = history_turns_from_stored(stored)

    assert len(exchanges) == 1
    assert exchanges[0].question == "How many orders?"
    assert exchanges[0].answer_markdown == "42 orders."
    query = exchanges[0].queries[0]
    assert query.sql == "SELECT count(*) AS orders FROM t"
    assert list(query.rows) == [{"orders": 42}]


def test_stored_column_totals_reach_the_history_and_render_after_the_rows() -> None:
    totals = {"revenue": 4780605.46}
    stored = [
        _Stored("user", "Revenue by week?"),
        _Stored(
            "assistant",
            "Revenue was $4.78M.",
            [
                {
                    "sql": "SELECT week, SUM(r) AS revenue FROM t GROUP BY week",
                    "row_count": 2,
                    "result_sample": [
                        {"week": "2026-08-03", "revenue": 4000000},
                        {"week": "2026-08-10", "revenue": 780605.46},
                    ],
                    "column_totals": totals,
                    "designated": True,
                },
            ],
        ),
    ]

    turn = history_turns_from_stored(stored)[0]
    assert turn.queries[0].totals == totals
    text = render_answer(turn)
    assert text.index("```\nTotals of all rows:") > text.index('"week": "2026-08-10"')
    assert text.endswith('Totals of all rows: {"revenue": 4780605.46}')


def test_history_names_a_limited_querys_totals_as_the_returned_rows_only() -> None:
    stored = [
        _Stored("user", "Top 2 operators?"),
        _Stored(
            "assistant",
            "Goldline leads.",
            [
                {
                    "sql": "SELECT op, SUM(f) AS ftds FROM t GROUP BY op LIMIT 2",
                    "row_count": 2,
                    "result_sample": [
                        {"op": "Goldline", "ftds": 1343},
                        {"op": "Apex Play", "ftds": 1319},
                    ],
                    "column_totals": {"ftds": 2662},
                    "designated": True,
                },
            ],
        ),
    ]

    text = render_answer(history_turns_from_stored(stored)[0])
    assert "Totals of all rows" not in text
    assert text.endswith(
        "Totals of the returned rows only (the query leaves other groups out): "
        '{"ftds": 2662}'
    )


def test_stored_formats_render_display_strings_for_earlier_rows_and_totals() -> None:
    stored = [
        _Stored("user", "S2D and signups by squad?"),
        _Stored(
            "assistant",
            "Core led.",
            [
                {
                    "sql": "SELECT squad, SUM(a) / SUM(b) AS s2d, SUM(b) AS n FROM t "
                    "GROUP BY squad",
                    "row_count": 2,
                    # The store writes decimals as text.
                    "result_sample": [
                        {"squad": "Core", "s2d": "0.6597", "n": 1200},
                        {"squad": "North", "s2d": "0.6665", "n": 800},
                    ],
                    "column_totals": {"n": 2000},
                    "formats": {"s2d": "percent", "n": "count"},
                    "designated": True,
                },
            ],
        ),
    ]

    turn = history_turns_from_stored(stored)[0]
    assert turn.queries[0].formats == {"s2d": "percent", "n": "count"}
    text = render_answer(turn)
    assert '"s2d": "0.6597", "s2d (display)": "66.0%", "n": 1200' in text
    assert '"s2d (display)": "66.7%"' in text
    assert text.endswith('Totals of all rows: {"n": 2000, "n (display)": "2,000"}')


def test_stored_money_renders_a_short_display_and_exact_amount_in_history() -> None:
    stored = [
        _Stored("user", "Revenue by day?"),
        _Stored(
            "assistant",
            "Revenue was high.",
            [
                {
                    "sql": "SELECT day, SUM(r) AS revenue FROM t GROUP BY day",
                    "row_count": 2,
                    # The store writes decimals as text.
                    "result_sample": [
                        {"day": "mon", "revenue": "89530.54"},
                        {"day": "tue", "revenue": "534.29"},
                    ],
                    "column_totals": {"revenue": "4780605.46"},
                    "formats": {"revenue": "currency"},
                    "designated": True,
                },
            ],
        ),
    ]

    text = render_answer(history_turns_from_stored(stored)[0])
    assert (
        '"revenue": "89530.54", "revenue (display)": "$89.5K", '
        '"revenue (exact)": "$89,530.54"'
    ) in text
    assert '"revenue": "534.29", "revenue (display)": "$534.29"}' in text
    assert '"revenue (display)": "$4.78M", "revenue (exact)": "$4,780,605.46"' in text
    assert "($4.78M)" not in text


def test_stored_share_columns_render_the_same_share_strings_in_the_history() -> None:
    stored = [
        _Stored("user", "Signups by squad?"),
        _Stored(
            "assistant",
            "North Hub brought most.",
            [
                {
                    "sql": "SELECT squad, SUM(n) AS signups, AVG(n) AS mean FROM t "
                    "GROUP BY squad",
                    "row_count": 2,
                    # The store writes decimals as text.
                    "result_sample": [
                        {"squad": "New Markets", "signups": "2217", "mean": "5.5"},
                        {"squad": "North Hub", "signups": "10935", "mean": "6.1"},
                    ],
                    "column_totals": {"signups": 13152},
                    "share_columns": ["signups"],
                    "formats": {"signups": "count"},
                    "designated": True,
                },
            ],
        ),
    ]

    turn = history_turns_from_stored(stored)[0]
    assert turn.queries[0].share_columns == ["signups"]
    text = render_answer(turn)
    assert (
        '"signups": "2217", "signups (display)": "2,217", '
        '"signups (share of total)": "16.9%", "mean": "5.5"'
    ) in text
    assert '"signups (share of total)": "83.1%"' in text


def test_a_turn_stored_without_share_columns_renders_no_shares() -> None:
    stored = [
        _Stored("user", "Signups by squad?"),
        _Stored(
            "assistant",
            "A.",
            [
                {
                    "sql": "SELECT squad, SUM(n) AS signups FROM t GROUP BY squad "
                    "LIMIT 2",
                    "row_count": 2,
                    "result_sample": [
                        {"squad": "A", "signups": 1},
                        {"squad": "B", "signups": 3},
                    ],
                    "column_totals": {"signups": 4},
                    "designated": True,
                },
            ],
        ),
    ]

    turn = history_turns_from_stored(stored)[0]
    assert turn.queries[0].share_columns is None
    assert "(share of total)" not in render_answer(turn)


def test_a_turn_without_formats_renders_no_display_strings() -> None:
    stored = [
        _Stored("user", "Q"),
        _Stored(
            "assistant",
            "A.",
            [
                {
                    "sql": "SELECT 0.5 AS rate",
                    "row_count": 1,
                    "result_sample": [{"rate": 0.5}],
                }
            ],
        ),
    ]

    turn = history_turns_from_stored(stored)[0]

    assert turn.queries[0].formats is None
    assert "(display)" not in render_answer(turn)


def test_a_turn_without_totals_renders_no_totals_line() -> None:
    stored = [
        _Stored("user", "Q"),
        _Stored(
            "assistant",
            "A.",
            [{"sql": "SELECT 1 AS n", "row_count": 1, "result_sample": [{"n": 1}]}],
        ),
    ]

    turn = history_turns_from_stored(stored)[0]

    assert turn.queries[0].totals is None
    assert "Totals of all rows" not in render_answer(turn)


def test_old_turns_without_a_designated_run_use_the_last_run_with_rows() -> None:
    stored = [
        _Stored("user", "Q"),
        _Stored(
            "assistant",
            "Answer.",
            [
                {"sql": "SELECT a", "row_count": 3, "result_sample": [{"a": 1}]},
                {"sql": "SELECT b", "row_count": 0, "result_sample": []},
                {"sql": "SELECT bad", "row_count": 0, "tool_error": "boom"},
            ],
        ),
    ]

    query = history_turns_from_stored(stored)[0].queries[0]

    assert query.sql == "SELECT a"
    assert query.row_count == 3


def test_an_answer_with_no_sql_is_carried_as_text() -> None:
    stored = [_Stored("user", "Hi"), _Stored("assistant", "Which month do you mean?")]

    exchange = history_turns_from_stored(stored)[0]

    assert exchange.queries == []
    assert exchange.answer_markdown == "Which month do you mean?"
