"""Role prompt assembly for the Configurator, and the compiled-context type.

The answer role compiles in `context/answer_context.py`; this module is what the
Configurator still compiles through: the role instructions, the Dataset
knowledge capsule, the working surface and the recent conversation, in cache
order (stable first), with a Context Manifest recording what went in.
"""

from __future__ import annotations

from dataclasses import dataclass

from backend.agents.runtime import AgentRole
from backend.context.knowledge import (
    AuthorizedDatasetKnowledge,
    compile_dataset_knowledge,
)
from backend.context.manifest import (
    ContextManifest,
    ContextSection,
    SectionStatus,
    section_for_content,
)
from backend.context.sql_instructions import (
    configurator_instructions,
    instruction_version,
)
from backend.models.prompt_assembler import (
    Conversation,
    ConversationTurn,
    Dataset,
    _render_turn_message,
    assemble,
    cache_point_block,
)
from backend.semantic.analysis_gate import bound_analysis_test_instructions

CONFIGURATOR_CONTEXT_POLICY_VERSION = "configurator-v1"
DEFAULT_RECENT_TURN_LIMIT = 6
DEFAULT_HISTORY_CHAR_BUDGET = 8_000


@dataclass(frozen=True, slots=True)
class CompiledContext:
    system: list[dict[str, object]]
    messages: list[dict[str, object]]
    manifest: ContextManifest


@dataclass(frozen=True, slots=True)
class ConfiguratorContextRequest:
    workspace_id: str
    dataset: AuthorizedDatasetKnowledge
    current_request: str
    conversation: Conversation = Conversation(turns=())
    recent_turn_limit: int = DEFAULT_RECENT_TURN_LIMIT
    history_char_budget: int = DEFAULT_HISTORY_CHAR_BUDGET
    #: The draft semantic layer being built.
    surface_state: str = ""
    #: What the admin has been asked and answered so far.
    operations: str = ""


def compile_configurator(request: ConfiguratorContextRequest) -> CompiledContext:
    request.dataset.assert_scope()
    capsule = compile_dataset_knowledge(
        request.current_request,
        request.dataset,
        allow_incomplete=True,
    )
    role_prompt = assemble(
        "configurator",
        Dataset(
            dataset_id=request.dataset.dataset_id,
            semantic_layer="",
            profiling="",
            business_context="",
            relation_ref=request.dataset.relation_ref,
        ),
        Conversation(turns=()),
    )
    role_content = configurator_instructions(
        role_prompt.layer_1.content, request.dataset.dialect
    )
    test_instructions = bound_analysis_test_instructions().strip()
    if test_instructions:
        role_content = role_content + "\n\n" + test_instructions

    knowledge_content = capsule.content
    knowledge_version = request.dataset.semantic_version
    if request.dataset.latest_data_date:
        knowledge_version += f"|latest:{request.dataset.latest_data_date}"
    if request.dataset.latest_data_date_computed_at:
        knowledge_version += f"|computed:{request.dataset.latest_data_date_computed_at}"

    system: list[dict[str, object]] = [
        {"text": role_content},
        cache_point_block(),
        {"text": knowledge_content},
        cache_point_block(),
    ]
    if request.surface_state:
        system.append({"text": "# Working surface\n" + request.surface_state})
    if request.operations:
        system.append({"text": "# Recent operations\n" + request.operations})

    selected_turns, history_status, omitted_count = _select_history(
        request.conversation,
        turn_limit=request.recent_turn_limit,
        char_budget=request.history_char_budget,
    )
    messages: list[dict[str, object]] = [
        {"role": turn.role, "content": [{"text": _render_turn_message(turn)}]}
        for turn in selected_turns
    ]
    messages.append({"role": "user", "content": [{"text": request.current_request}]})
    history_content = "\n".join(_render_turn_message(turn) for turn in selected_turns)

    sections: list[ContextSection] = [
        section_for_content(
            name="role_instructions",
            content=role_content,
            source_type="skill",
            source_id=role_prompt.skill_role,
            source_version=instruction_version(
                str(role_prompt.skill_version), request.dataset.dialect
            ),
            cacheable=True,
        ),
        section_for_content(
            name="dataset_knowledge",
            content=knowledge_content,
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
            status=history_status,
            cacheable=False,
            omission_reason=("no prior turns" if not selected_turns else None),
            truncation_reason=(
                f"omitted {omitted_count} older or over-budget turns"
                if omitted_count
                else None
            ),
        ),
        section_for_content(
            name="current_request",
            content=request.current_request,
            source_type="user_turn",
            cacheable=False,
        ),
        _optional_section(
            name="working_surface",
            content=request.surface_state,
            source_type="surface_state",
            omission_reason="no working surface snapshot",
        ),
        _optional_section(
            name="recent_operations",
            content=request.operations,
            source_type="dashboard_operations",
            omission_reason="no recent operations",
        ),
        section_for_content(
            name="tool_loop",
            content="",
            source_type="runtime",
            status="omitted",
            cacheable=False,
            omission_reason="no tool results at initial compilation",
        ),
    ]
    return CompiledContext(
        system=system,
        messages=messages,
        manifest=ContextManifest(
            policy_version=CONFIGURATOR_CONTEXT_POLICY_VERSION,
            role=AgentRole.CONFIGURATOR.value,
            workspace_id=request.workspace_id,
            dataset_id=request.dataset.dataset_id,
            sections=sections,
        ),
    )


def apply_compiled_manifest(client: object, compiled: CompiledContext) -> None:
    """Hand the manifest to a client that records it on every model call."""
    setter = getattr(client, "set_context_manifest", None)
    if callable(setter):
        setter(
            compiled.manifest.model_dump(mode="json"),
            compiled.manifest.policy_version,
        )


def _optional_section(
    *,
    name: str,
    content: str,
    source_type: str,
    omission_reason: str,
) -> ContextSection:
    return section_for_content(
        name=name,
        content=content,
        source_type=source_type,
        cacheable=False,
        status="included" if content else "omitted",
        omission_reason=None if content else omission_reason,
    )


def _select_history(
    conversation: Conversation,
    *,
    turn_limit: int,
    char_budget: int,
) -> tuple[tuple[ConversationTurn, ...], SectionStatus, int]:
    turns = conversation.turns
    if not turns:
        return (), "omitted", 0

    selected_reversed: list[ConversationTurn] = []
    used_chars = 0
    for turn in reversed(turns):
        if len(selected_reversed) >= max(0, turn_limit):
            break
        text = turn.text
        if selected_reversed and used_chars + len(text) > max(0, char_budget):
            break
        if not selected_reversed and len(text) > max(0, char_budget):
            break
        selected_reversed.append(turn)
        used_chars += len(text)
    selected = tuple(reversed(selected_reversed))
    omitted_count = len(turns) - len(selected)
    status: SectionStatus = "truncated" if omitted_count else "included"
    return selected, status, omitted_count
