"""The context for one chat Answer (ADR 0024).

The model gets what the direct-model baseline gets and nothing it has to
unlearn: the answer instructions, the Dataset knowledge capsule, the earlier
exchanges as plain text, and the user's Lasting preferences. There is no
analysis contract, no dashboard brief, no reusable-answer list, no automatic
memory selection and no compaction.

Stable content comes first so the provider can cache it: instructions, then the
Dataset, then the volatile blocks. A Context Manifest records what was
included, omitted or truncated, at what size.

Report-surface blocks (the open report with each view's SQL and Reading, and a
selected tile) are included when the conversation has a report.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from backend.context.history import (
    HISTORY_CHAR_BUDGET,
    HISTORY_TURN_LIMIT,
    HistoryTurn,
    render_answer,
    render_history_messages,
    select_history_turns,
)
from backend.context.knowledge import (
    AuthorizedDatasetKnowledge,
    compile_dataset_knowledge,
)
from backend.context.manifest import (
    ContextManifest,
    ContextSection,
    section_for_content,
)
from backend.context.preferences import (
    MemoryEntry,
    StructuredMemory,
    _in_requested_scope,
    _is_expired,
    _is_semantically_stale,
)
from backend.context.prompt import CompiledContext
from backend.context.sql_instructions import answer_instructions, instruction_version
from backend.models.prompt_assembler import cache_point_block
from backend.models.skill_loader import LATEST_SKILL_VERSIONS, SKILLS_DIR
from backend.query.dialect import Dialect
from backend.semantic.analysis_gate import bound_analysis_test_instructions
from backend.semantic.latest_data_date import latest_data_date_iso
from backend.storage.datasets import StoredDataset

ANSWER_CONTEXT_POLICY_VERSION = "answer-v1"
ANSWER_SKILL_NAME = "answer"
ANSWER_SKILL_VERSION = f"v{LATEST_SKILL_VERSIONS[ANSWER_SKILL_NAME]}"
ANSWER_SKILL_PATH = SKILLS_DIR / ANSWER_SKILL_NAME / f"{ANSWER_SKILL_VERSION}.md"
#: Lasting preferences are a short list. These bound a pathological one.
PREFERENCE_MAX_ENTRIES = 20
PREFERENCE_CHAR_BUDGET = 4_000
MEMORY_PRECEDENCE_BANNER = (
    "Current user instructions outrank these remembered preferences. "
    "Dataset semantics and authorization always outrank memory. "
    "Memory is not Dataset truth."
)


class AnswerSkillError(RuntimeError):
    """The answer instructions file is missing or empty."""


def load_answer_skill(path: Path | None = None) -> str:
    """The body of the current answer instructions without YAML front matter."""
    skill_path = path or ANSWER_SKILL_PATH
    try:
        text = skill_path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise AnswerSkillError(f"Cannot read answer instructions: {exc}") from exc
    if text.startswith("---"):
        _, _, text = text[3:].partition("\n---")
        text = text.strip()
    if not text:
        raise AnswerSkillError(f"Answer instructions {skill_path} are empty.")
    return text


@dataclass(frozen=True, slots=True)
class AnswerContextRequest:
    workspace_id: str
    dataset: AuthorizedDatasetKnowledge
    current_request: str
    #: The earlier exchanges, oldest first (`history_turns_from_stored`).
    history: Sequence[HistoryTurn] = ()
    #: Typed memory rows. Only the user's own `user_explicit` entries are used.
    memory: StructuredMemory | None = None
    conversation_id: str | None = None
    report_id: str | None = None
    actor_id: str | None = None
    #: Docs for whichever edit tools are offered on this turn.
    role_instructions_suffix: str = ""
    surface_state: str = ""
    selected_object: str = ""
    history_turn_limit: int = HISTORY_TURN_LIMIT
    history_char_budget: int = HISTORY_CHAR_BUDGET


def answer_dataset_knowledge(
    workspace_id: uuid.UUID,
    dataset: StoredDataset,
    semantic_version: str,
) -> AuthorizedDatasetKnowledge:
    """The Dataset as the answer context reads it, scoped to its own workspace."""
    dialect = Dialect.of(dataset)
    return AuthorizedDatasetKnowledge(
        workspace_id=str(workspace_id),
        dataset_id=str(dataset.id),
        relation_ref=dialect.relation(dataset.schema_name, dataset.table_name),
        dialect=dialect,
        connection_id=dataset.connection_id,
        semantic_layer=dataset.semantic_layer,
        semantic_version=semantic_version,
        profiling=dataset.profiling,
        authorized_workspace_id=str(workspace_id),
        authorized_dataset_id=str(dataset.id),
        latest_data_date=latest_data_date_iso(dataset.latest_data_date),
        latest_data_date_computed_at=(
            dataset.latest_data_date_computed_at.isoformat()
            if dataset.latest_data_date_computed_at is not None
            else None
        ),
    )


def compile_answer(request: AnswerContextRequest) -> CompiledContext:
    """Assemble the system prompt, history messages and manifest for one turn."""
    request.dataset.assert_scope()
    skill_body = answer_instructions(load_answer_skill(), request.dataset.dialect)
    suffix = "\n\n".join(
        part.strip()
        for part in (
            request.role_instructions_suffix,
            bound_analysis_test_instructions(),
        )
        if part.strip()
    )
    role_content = f"{skill_body}\n\n{suffix}" if suffix else skill_body

    capsule = compile_dataset_knowledge(request.current_request, request.dataset)
    knowledge_version = request.dataset.semantic_version
    if request.dataset.latest_data_date:
        knowledge_version += f"|latest:{request.dataset.latest_data_date}"
    if request.dataset.latest_data_date_computed_at:
        knowledge_version += f"|computed:{request.dataset.latest_data_date_computed_at}"

    preferences = lasting_preferences(
        request.memory,
        dataset_id=request.dataset.dataset_id,
        semantic_version=request.dataset.semantic_version,
        conversation_id=request.conversation_id,
        report_id=request.report_id,
        actor_id=request.actor_id,
    )
    preferences_content = _preferences_block(preferences)

    volatile = (
        ("Working surface", request.surface_state, "surface_state"),
        ("Selected object", request.selected_object, "surface_state"),
    )
    system: list[dict[str, object]] = [
        {"text": role_content},
        cache_point_block(),
        {"text": capsule.content},
        cache_point_block(),
    ]
    for title, content, _source in volatile:
        if content:
            system.append({"text": f"# {title}\n{content}"})
    if preferences_content:
        system.append({"text": preferences_content})

    selected, dropped = select_history_turns(
        request.history,
        limit=request.history_turn_limit,
        char_budget=request.history_char_budget,
    )
    messages: list[dict[str, object]] = [
        *render_history_messages(selected),
        {"role": "user", "content": [{"text": request.current_request}]},
    ]
    history_content = "\n".join(
        f"{turn.question}\n{render_answer(turn)}" for turn in selected
    )

    sections: list[ContextSection] = [
        section_for_content(
            name="role_instructions",
            content=role_content,
            source_type="skill",
            source_id=ANSWER_SKILL_NAME,
            source_version=instruction_version(
                ANSWER_SKILL_VERSION, request.dataset.dialect
            ),
            cacheable=True,
        ),
        section_for_content(
            name="dataset_knowledge",
            content=capsule.content,
            source_type="dataset_semantic_layer",
            source_id=request.dataset.dataset_id,
            source_version=knowledge_version,
            cacheable=True,
            selected_ids=list(capsule.selected_fact_ids),
            omitted_ids=list(capsule.omitted_fact_ids),
        ),
        section_for_content(
            name="conversation_history",
            content=history_content,
            source_type="conversation",
            status=(
                "omitted" if not selected else "truncated" if dropped else "included"
            ),
            cacheable=False,
            omission_reason=None if selected else "no prior turns",
            truncation_reason=(
                f"omitted {dropped} older or over-budget turns" if dropped else None
            ),
        ),
        section_for_content(
            name="lasting_preferences",
            content=preferences_content,
            source_type="conversation_memory",
            source_id=request.conversation_id,
            cacheable=False,
            status="included" if preferences_content else "omitted",
            omission_reason=None if preferences_content else "no lasting preferences",
            selected_ids=[entry.entry_id for entry in preferences],
        ),
        section_for_content(
            name="current_request",
            content=request.current_request,
            source_type="user_turn",
            cacheable=False,
        ),
    ]
    for title, content, source in volatile:
        if content:
            sections.append(
                section_for_content(
                    name=title.lower().replace(" ", "_"),
                    content=content,
                    source_type=source,
                    cacheable=False,
                )
            )
    sections.append(
        section_for_content(
            name="tool_loop",
            content="",
            source_type="runtime",
            status="omitted",
            cacheable=False,
            omission_reason="no tool results at initial compilation",
        )
    )
    return CompiledContext(
        system=system,
        messages=messages,
        manifest=ContextManifest(
            policy_version=ANSWER_CONTEXT_POLICY_VERSION,
            role="answer",
            workspace_id=request.workspace_id,
            dataset_id=request.dataset.dataset_id,
            sections=sections,
        ),
    )


def lasting_preferences(
    memory: StructuredMemory | None,
    *,
    dataset_id: str,
    semantic_version: str | None,
    conversation_id: str | None,
    report_id: str | None,
    actor_id: str | None,
    now: datetime | None = None,
) -> list[MemoryEntry]:
    """The user's own active preferences in scope, oldest first.

    Every one is included: no word-overlap selection and no automatic entries.
    Only what the user told EtchBI to remember (`user_explicit`) is a Lasting
    preference. A pathological list keeps the most recent entries.
    """
    if memory is None:
        return []
    observed_at = now or datetime.now(UTC)
    scoped = [
        entry
        for entry in memory.entries
        if entry.active
        and entry.source_kind == "user_explicit"
        and entry.dataset_id == dataset_id
        and _in_requested_scope(
            entry,
            conversation_id=conversation_id,
            report_id=report_id,
            actor_id=actor_id,
        )
        and not _is_expired(entry, observed_at)
        and not _is_semantically_stale(entry, semantic_version)
    ]
    scoped.sort(key=lambda entry: (entry.source_turn_sequence, entry.entry_id))
    kept: list[MemoryEntry] = []
    used = 0
    for entry in reversed(scoped):
        if len(kept) >= PREFERENCE_MAX_ENTRIES:
            break
        if kept and used + len(entry.content) > PREFERENCE_CHAR_BUDGET:
            break
        kept.append(entry)
        used += len(entry.content)
    kept.reverse()
    return kept


def _preferences_block(entries: Sequence[MemoryEntry]) -> str:
    if not entries:
        return ""
    lines = "\n".join(f"- {entry.content}" for entry in entries)
    return f"# Lasting preferences\n{MEMORY_PRECEDENCE_BANNER}\n{lines}"
