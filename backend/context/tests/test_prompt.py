from __future__ import annotations

import pytest

from backend.context.knowledge import AuthorizedDatasetKnowledge
from backend.context.prompt import ConfiguratorContextRequest, compile_configurator
from backend.models.prompt_assembler import (
    Conversation,
    ConversationTurn,
    count_cache_points,
)


def _knowledge(*, authorized_dataset_id: str = "ds-1") -> AuthorizedDatasetKnowledge:
    return AuthorizedDatasetKnowledge(
        workspace_id="ws-1",
        dataset_id="ds-1",
        relation_ref='"public"."orders"',
        semantic_layer={},
        semantic_version="draft",
        profiling={},
        authorized_workspace_id="ws-1",
        authorized_dataset_id=authorized_dataset_id,
    )


def test_configurator_context_is_instructions_then_dataset_with_cache_points() -> None:
    compiled = compile_configurator(
        ConfiguratorContextRequest(
            workspace_id="ws-1",
            dataset=_knowledge(),
            current_request="Profile this table.",
            surface_state='{"draft_semantic_layer":{}}',
        )
    )

    assert count_cache_points(system=compiled.system) == 2
    assert compiled.messages[-1]["content"] == [{"text": "Profile this table."}]
    assert compiled.manifest.role == "configurator"
    sections = {section.name: section for section in compiled.manifest.sections}
    assert sections["role_instructions"].source_id == "configurator"
    assert sections["role_instructions"].cacheable
    assert sections["working_surface"].status == "included"
    assert sections["recent_operations"].status == "omitted"
    assert "structured_memory" not in sections


def test_recent_turns_are_carried_oldest_dropped_over_the_limit() -> None:
    turns = tuple(
        ConversationTurn(role="user" if i % 2 == 0 else "assistant", text=f"t{i}")
        for i in range(10)
    )
    compiled = compile_configurator(
        ConfiguratorContextRequest(
            workspace_id="ws-1",
            dataset=_knowledge(),
            current_request="next",
            conversation=Conversation(turns=turns),
            recent_turn_limit=3,
        )
    )

    assert len(compiled.messages) == 4
    history = next(
        section
        for section in compiled.manifest.sections
        if section.name == "conversation_history"
    )
    assert history.status == "truncated"


def test_knowledge_outside_the_authorized_dataset_is_refused() -> None:
    with pytest.raises(PermissionError):
        compile_configurator(
            ConfiguratorContextRequest(
                workspace_id="ws-1",
                dataset=_knowledge(authorized_dataset_id="other"),
                current_request="x",
            )
        )


def test_native_roles_share_the_relation_and_do_not_change_user_text() -> None:
    import re
    from dataclasses import replace

    from backend.context.answer_context import AnswerContextRequest, compile_answer
    from backend.query.dialect import Dialect

    question = "Test PostgreSQL table and SUM(clicks)::numeric as literal text."
    native = replace(
        _knowledge(),
        relation_ref="`sales`.`orders`",
        dialect=Dialect.STARROCKS,
    )
    setup = compile_configurator(
        ConfiguratorContextRequest(
            workspace_id="ws-1", dataset=native, current_request=question
        )
    )
    answer = compile_answer(
        AnswerContextRequest(
            workspace_id="ws-1", dataset=native, current_request=question
        )
    )
    for compiled in (setup, answer):
        instructions = str(compiled.system[0]["text"])
        assert "StarRocks" in instructions
        for pg in (
            "PostgreSQL",
            "pg_stats",
            "pg_class",
            "TABLESAMPLE",
            "FILTER (",
            "::numeric",
            "regclass",
            "$1",
            '"public".',
            '"schema".',
        ):
            assert pg not in instructions
        assert "Query exactly: `sales`.`orders`" in str(compiled.system[2]["text"])
        assert compiled.messages[-1]["content"] == [{"text": question}]
        assert "starrocks-v1" in str(compiled.manifest.sections[0].source_version)
    assert "SUM(CASE WHEN" in str(answer.system[0]["text"])
    examples = re.findall(
        r"```sql\n(.*?)\n```", str(setup.system[0]["text"]), flags=re.S
    )
    assert len(examples) == 4
    for sql in examples:
        Dialect.STARROCKS.check(sql)
    postgres = compile_configurator(
        ConfiguratorContextRequest(
            workspace_id="ws-1", dataset=_knowledge(), current_request="Setup"
        )
    )
    assert "pg_class" in str(postgres.system[0]["text"])
    assert "StarRocks" not in str(postgres.system)
