from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from backend.models.skill_loader import LATEST_SKILL_VERSIONS, Skill, load_latest_skill

# Bedrock Converse accepts at most four cachePoint blocks across
# `toolConfig` + `system` + `messages`. Exceeding it is a ValidationException,
# so the budget is split explicitly rather than discovered at runtime:
# two are spent on the stable system layers (role instructions, then dataset
# knowledge) and the remaining two roll forward over the growing `messages`
# array so an agent loop reads its own accumulated tail instead of re-sending
# it as fresh input on every iteration.
MAX_CACHE_POINTS_PER_REQUEST = 4
SYSTEM_CACHE_POINT_BUDGET = 2
MESSAGE_CACHE_POINT_BUDGET = MAX_CACHE_POINTS_PER_REQUEST - SYSTEM_CACHE_POINT_BUDGET


def cache_point_block() -> dict[str, Any]:
    """A fresh Converse cachePoint content block.

    Returned as a new dict every call so callers can never alias one block
    into two positions of the same request.
    """

    return {"cachePoint": {"type": "default"}}


def is_cache_point(block: object) -> bool:
    return isinstance(block, Mapping) and "cachePoint" in block


def count_cache_points(
    *,
    system: Sequence[Mapping[str, Any]] | None = None,
    messages: Sequence[Mapping[str, Any]] | None = None,
    tool_config: Mapping[str, Any] | None = None,
) -> int:
    """Total cachePoint blocks a Converse request would carry.

    The Bedrock limit spans every field, so the count has to span them too.
    """

    total = sum(1 for block in (system or ()) if is_cache_point(block))
    for message in messages or ():
        content = message.get("content")
        if isinstance(content, Sequence) and not isinstance(content, str | bytes):
            total += sum(1 for block in content if is_cache_point(block))
    if tool_config is not None:
        for tool in tool_config.get("tools", ()) or ():
            if is_cache_point(tool):
                total += 1
    return total


def apply_message_cache_points(
    messages: Sequence[dict[str, Any]],
    indices: Iterable[int],
) -> list[dict[str, Any]]:
    """Copy `messages`, appending a cachePoint to each named message.

    The copy is deliberate: the agent loop keeps appending to its own list and
    re-sends it on retries, so a mutating decorator would stack duplicate
    cachePoints and change the bytes of an already-cached prefix.

    A cachePoint is appended *after* a message's existing content, which keeps
    `toolResult` blocks first as Converse requires, and is skipped for a
    message that already ends in one so the call is idempotent.
    """

    budget = max(0, MESSAGE_CACHE_POINT_BUDGET)
    targets = sorted(
        {
            index
            for index in indices
            if isinstance(index, int) and 0 <= index < len(messages)
        }
    )
    # Clamp rather than raise: an over-budget plan is a caching regression,
    # never a reason to fail a customer's turn with a ValidationException.
    targets = targets[-budget:] if budget else []
    if not targets:
        return list(messages)

    target_set = set(targets)
    decorated: list[dict[str, Any]] = []
    for position, message in enumerate(messages):
        content = message.get("content")
        if (
            position not in target_set
            or not isinstance(content, list)
            or not content
            or is_cache_point(content[-1])
        ):
            decorated.append(message)
            continue
        decorated.append({**message, "content": [*content, cache_point_block()]})
    return decorated


class RollingMessageCache:
    """Leapfrogging cachePoint placement over a growing Converse `messages` array.

    An agent loop re-invokes `converse` with the whole accumulated conversation
    on every iteration. With no breakpoint in `messages` that tail is billed as
    fresh input each time — O(N^2) in loop length. Two breakpoints fix it
    without exceeding Bedrock's limit of four:

    * the **head** sits on the newest message, so this request writes only the
      delta added since the previous one;
    * the **trail** sits where the previous request's head sat, so that prefix
      is an explicitly marked read point rather than one found by the model's
      ~20-block implicit lookback.

    The pair leapfrogs forward as the array grows, so the cached prefix keeps
    extending instead of being invalidated. Positions are held fixed when the
    array has not grown (a transport retry re-sends identical bytes), and reset
    when it shrinks (a reused client starting a fresh conversation).
    """

    __slots__ = ("_budget", "_head", "_trail")

    def __init__(self, budget: int = MESSAGE_CACHE_POINT_BUDGET) -> None:
        self._budget = max(0, min(budget, MESSAGE_CACHE_POINT_BUDGET))
        self._head: int | None = None
        self._trail: int | None = None

    @property
    def budget(self) -> int:
        return self._budget

    def plan(self, message_count: int) -> tuple[int, ...]:
        """Message indices that should carry a trailing cachePoint."""

        if self._budget <= 0 or message_count <= 0:
            return ()

        head = message_count - 1
        if self._head is None or head < self._head:
            self._trail = None
            self._head = head
        elif head > self._head:
            self._trail = self._head
            self._head = head
        # head == self._head: same request re-sent (retry). Keep the existing
        # positions so the bytes stay identical and the write is not repeated.

        points = [index for index in (self._trail, self._head) if index is not None]
        return tuple(points[-self._budget :])

    def decorate(self, messages: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
        return apply_message_cache_points(messages, self.plan(len(messages)))


IDENTITY_BY_ROLE = {
    "answer": "You are the EtchBI analyst: you answer questions about one Dataset.",
    "configurator": "You are the EtchBI Configurator agent for dataset setup.",
}

TOOL_DEFINITIONS_BY_ROLE = {
    "answer": (
        "run_sql(sql, purpose)",
        "submit_answer(markdown, visuals?, follow_ups?)",
    ),
    "configurator": (
        "run_profile_query(sql, purpose)",
        "ask_clarification(question)",
        "finalize_semantic_layer(payload)",
    ),
}

WIDGET_CATALOG = (
    "prose@1",
    "single_number@1",
    "time_trend@1",
    "ranked_breakdown@1",
    "tabular@1",
    "pivot_table@1",
)


@dataclass(frozen=True, slots=True)
class ConversationTurn:
    role: str
    text: str
    sql: str | None = None
    sql_results: str | None = None


@dataclass(frozen=True, slots=True)
class Conversation:
    turns: tuple[ConversationTurn, ...]


@dataclass(frozen=True, slots=True)
class Dataset:
    dataset_id: str
    semantic_layer: str
    profiling: str
    business_context: str
    # Authoritative, fully-qualified, double-quoted relation reference built
    # from the dataset's schema_name/table_name (e.g. "public"."orders").
    # When present it is rendered as an explicit FROM target so agents never
    # have to guess the table name from semantic-layer labels.
    relation_ref: str | None = None


@dataclass(frozen=True, slots=True)
class PromptLayer:
    name: str
    content: str


@dataclass(frozen=True, slots=True)
class Prompt:
    role: str
    skill_role: str
    skill_version: int
    conversation: Conversation
    layer_1: PromptLayer
    layer_2: PromptLayer
    layer_3: PromptLayer
    cache_breakpoint_after_layer_1: bool = True
    cache_breakpoint_after_layer_2: bool = True

    def system_blocks(self) -> list[dict[str, object]]:
        blocks: list[dict[str, object]] = [{"text": self.layer_1.content}]
        if self.cache_breakpoint_after_layer_1:
            blocks.append(cache_point_block())
        blocks.append({"text": self.layer_2.content})
        if self.cache_breakpoint_after_layer_2:
            blocks.append(cache_point_block())
        return blocks

    def messages(self) -> list[dict[str, object]]:
        return [
            {
                "role": turn.role,
                "content": [{"text": _render_turn_message(turn)}],
            }
            for turn in self.conversation.turns
        ]


PRELOADED_SKILLS = {role: load_latest_skill(role) for role in LATEST_SKILL_VERSIONS}


def assemble(role: str, dataset: Dataset | None, conversation: Conversation) -> Prompt:
    skill = PRELOADED_SKILLS[role]
    layer_1 = PromptLayer(
        name="layer_1",
        content=_render_layer_1(skill),
    )
    layer_2 = PromptLayer(
        name="layer_2",
        content=_render_layer_2(dataset),
    )
    layer_3 = PromptLayer(
        name="layer_3",
        content=_render_layer_3(conversation),
    )
    return Prompt(
        role=role,
        skill_role=skill.role,
        skill_version=skill.version,
        conversation=conversation,
        layer_1=layer_1,
        layer_2=layer_2,
        layer_3=layer_3,
    )


def _render_layer_1(skill: Skill) -> str:
    identity = IDENTITY_BY_ROLE[skill.role]
    tools = "\n".join(f"- {tool}" for tool in TOOL_DEFINITIONS_BY_ROLE[skill.role])
    widgets = "\n".join(f"- {widget}" for widget in WIDGET_CATALOG)
    return "\n".join(
        (
            "# Identity",
            identity,
            "",
            "# Skill",
            skill.body,
            "",
            "# Tool Definitions",
            tools,
            "",
            "# Widget Catalog",
            widgets,
        )
    )


def _render_layer_2(dataset: Dataset | None) -> str:
    if dataset is None:
        return "\n".join(
            (
                "# Dataset",
                "No dataset selected.",
                "",
                "# Semantic Layer",
                "No semantic layer available.",
                "",
                "# Profiling",
                "No profiling available.",
                "",
                "# Business Context",
                "No business context available.",
            )
        )

    sections: list[str] = ["# Dataset", dataset.dataset_id, ""]
    if dataset.relation_ref:
        sections.extend(_render_relation_block(dataset.relation_ref))
        sections.append("")
    sections.extend(
        (
            "# Semantic Layer",
            dataset.semantic_layer,
            "",
            "# Profiling",
            dataset.profiling,
            "",
            "# Business Context",
            dataset.business_context,
        )
    )
    return "\n".join(sections)


def _render_relation_block(relation_ref: str) -> list[str]:
    return [
        "# Relation",
        (
            "Query this exact relation in your FROM clause. Copy it verbatim, "
            "including the double quotes:"
        ),
        "",
        f"    {relation_ref}",
        "",
        (
            "Do not reconstruct the table name from labels, titles, or synonyms "
            "in the semantic layer — those are display names, not SQL "
            "identifiers. Keep the double quotes: the name may contain a dot, "
            "spaces, or mixed case that PostgreSQL otherwise misreads (for "
            "example, an unquoted a.b is parsed as schema a, table b). You may "
            "alias it, e.g. FROM "
            f"{relation_ref} AS t."
        ),
    ]


def _render_layer_3(conversation: Conversation) -> str:
    rendered_turns: list[str] = ["# Conversation History"]

    for index, turn in enumerate(conversation.turns, start=1):
        rendered_turns.append(f"## Turn {index} ({turn.role})")
        rendered_turns.append(turn.text)
        if turn.sql is not None:
            rendered_turns.append("")
            rendered_turns.append("SQL:")
            rendered_turns.append(turn.sql)
        if turn.sql_results is not None:
            rendered_turns.append("")
            rendered_turns.append("SQL Results:")
            rendered_turns.append(turn.sql_results)
        rendered_turns.append("")

    return "\n".join(rendered_turns).rstrip()


def _render_turn_message(turn: ConversationTurn) -> str:
    lines = [turn.text]
    if turn.sql is not None:
        lines.extend(("", "SQL:", turn.sql))
    if turn.sql_results is not None:
        lines.extend(("", "SQL Results:", turn.sql_results))
    return "\n".join(lines)
