"""Lasting preferences: what the user told EtchBI to remember (ADR 0024).

The typed memory rows behind `memory_entries`, and the checks that keep a
preference the user's own words. Nothing here selects memory for a prompt on its
own: the answer context includes the user's active preferences in scope
(`context/answer_context.py`).
"""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

MemoryCategory = Literal[
    "fact",
    "decision",
    "preference",
    "assumption",
    "finding",
    "artifact",
    "open_question",
]
ArtifactKind = Literal["turn", "pin", "evidence", "dashboard", "tile"]


class MemoryModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ArtifactReference(MemoryModel):
    kind: ArtifactKind
    artifact_id: str
    result_fingerprint: str | None = None
    label: str | None = None


MemoryScopeKind = Literal["conversation", "report", "user_dataset"]
MemorySourceKind = Literal[
    "user_explicit",
    "analysis_contract",
    "dashboard_brief",
    "validated_artifact",
    "assistant_inferred",
    "admin",
]
MemoryTrustLevel = Literal["confirmed", "inferred", "untrusted"]


class MemoryEntry(MemoryModel):
    entry_id: str
    key: str
    category: MemoryCategory
    content: str
    source_turn_id: str
    source_turn_sequence: int = Field(ge=0)
    dataset_id: str
    semantic_layer_version: str
    created_at: datetime
    artifact: ArtifactReference | None = None
    supersedes: str | None = None
    superseded_by: str | None = None
    scope_kind: MemoryScopeKind = "conversation"
    source_kind: MemorySourceKind = "user_explicit"
    trust_level: MemoryTrustLevel = "confirmed"
    workspace_id: str | None = None
    conversation_id: str | None = None
    report_id: str | None = None
    actor_id: str | None = None
    expires_at: datetime | None = None
    deleted_at: datetime | None = None
    source_user_text: str | None = None

    @property
    def active(self) -> bool:
        return self.superseded_by is None and self.deleted_at is None

    @model_validator(mode="after")
    def artifact_entries_have_references(self) -> MemoryEntry:
        if self.category == "artifact" and self.artifact is None:
            raise ValueError("Artifact memory requires an artifact reference.")
        return self


class RawTailTurn(MemoryModel):
    turn_id: str
    sequence: int = Field(ge=0)
    role: Literal["user", "assistant"]
    text: str


class StructuredMemory(MemoryModel):
    version: Literal[1] = 1
    through_turn_sequence: int = Field(default=-1, ge=-1)
    entries: list[MemoryEntry] = Field(default_factory=list)
    raw_tail: list[RawTailTurn] = Field(default_factory=list)


def make_memory_entry(
    *,
    key: str,
    category: MemoryCategory,
    content: str,
    source_turn_id: str,
    source_turn_sequence: int,
    dataset_id: str,
    semantic_layer_version: str,
    created_at: datetime | None = None,
    artifact: ArtifactReference | None = None,
    supersedes_entry_id: str | None = None,
    scope_kind: MemoryScopeKind = "conversation",
    source_kind: MemorySourceKind = "user_explicit",
    trust_level: MemoryTrustLevel = "confirmed",
    workspace_id: str | None = None,
    conversation_id: str | None = None,
    report_id: str | None = None,
    actor_id: str | None = None,
    expires_at: datetime | None = None,
    source_user_text: str | None = None,
) -> MemoryEntry:
    normalized_key = key.strip().lower()
    normalized_content = " ".join(content.split())
    digest = hashlib.sha256(
        "\x1f".join(
            (
                dataset_id,
                source_turn_id,
                str(source_turn_sequence),
                category,
                normalized_key,
                normalized_content,
            )
        ).encode("utf-8")
    ).hexdigest()
    return MemoryEntry(
        entry_id=digest,
        key=normalized_key,
        category=category,
        content=normalized_content,
        source_turn_id=source_turn_id,
        source_turn_sequence=source_turn_sequence,
        dataset_id=dataset_id,
        semantic_layer_version=semantic_layer_version,
        created_at=created_at or datetime.now(UTC),
        artifact=artifact,
        supersedes=supersedes_entry_id,
        scope_kind=scope_kind,
        source_kind=source_kind,
        trust_level=trust_level,
        workspace_id=workspace_id,
        conversation_id=conversation_id,
        report_id=report_id,
        actor_id=actor_id,
        expires_at=expires_at,
        source_user_text=(
            " ".join(source_user_text.split()) if source_user_text else None
        ),
    )


def merge_memory(
    previous: StructuredMemory | None,
    *,
    new_entries: list[MemoryEntry],
    new_raw_turns: list[RawTailTurn],
    raw_tail_limit: int = 4,
) -> StructuredMemory:
    """Incrementally merge entries after the previous memory cursor."""

    current = previous or StructuredMemory()
    eligible_entries = sorted(
        (
            entry
            for entry in new_entries
            if entry.source_turn_sequence > current.through_turn_sequence
        ),
        key=lambda entry: (entry.source_turn_sequence, entry.entry_id),
    )
    entries = list(current.entries)
    entry_index_by_id = {entry.entry_id: index for index, entry in enumerate(entries)}
    active_by_key = {
        (entry.dataset_id, entry.category, entry.key): index
        for index, entry in enumerate(entries)
        if entry.active
    }

    for entry in eligible_entries:
        if entry.entry_id in entry_index_by_id:
            continue
        identity = (entry.dataset_id, entry.category, entry.key)
        prior_index: int | None = None
        if entry.supersedes is not None:
            prior_index = entry_index_by_id.get(entry.supersedes)
            if prior_index is None:
                raise ValueError("Superseded memory entry does not exist.")
            prior = entries[prior_index]
            if not prior.active:
                raise ValueError("Superseded memory entry is not active.")
            if prior.dataset_id != entry.dataset_id:
                raise ValueError("Memory corrections cannot cross Dataset scope.")
        else:
            prior_index = active_by_key.get(identity)
        if prior_index is not None:
            prior = entries[prior_index]
            if (
                entry.supersedes is None
                and prior.content == entry.content
                and prior.artifact == entry.artifact
            ):
                continue
            entries[prior_index] = prior.model_copy(
                update={"superseded_by": entry.entry_id}
            )
            entry = entry.model_copy(update={"supersedes": prior.entry_id})
            prior_identity = (prior.dataset_id, prior.category, prior.key)
            if active_by_key.get(prior_identity) == prior_index:
                del active_by_key[prior_identity]
        entries.append(entry)
        entry_index = len(entries) - 1
        entry_index_by_id[entry.entry_id] = entry_index
        active_by_key[identity] = entry_index

    eligible_tail = [
        turn for turn in new_raw_turns if turn.sequence > current.through_turn_sequence
    ]
    tail_by_id = {turn.turn_id: turn for turn in current.raw_tail}
    tail_by_id.update({turn.turn_id: turn for turn in eligible_tail})
    ordered_tail = sorted(
        tail_by_id.values(), key=lambda turn: (turn.sequence, turn.turn_id)
    )
    if raw_tail_limit <= 0:
        ordered_tail = []
    else:
        ordered_tail = ordered_tail[-raw_tail_limit:]

    observed_sequences = [current.through_turn_sequence]
    observed_sequences.extend(entry.source_turn_sequence for entry in eligible_entries)
    observed_sequences.extend(turn.sequence for turn in eligible_tail)
    return StructuredMemory(
        through_turn_sequence=max(observed_sequences),
        entries=entries,
        raw_tail=ordered_tail,
    )


def forget_memory_entry(
    memory: StructuredMemory,
    entry_id: str,
    *,
    now: datetime | None = None,
) -> StructuredMemory:
    """Soft-delete an entry. Derivatives sharing the same key stay inactive."""

    deleted_at = now or datetime.now(UTC)
    entries: list[MemoryEntry] = []
    forgotten_keys: set[tuple[str, MemoryCategory, str]] = set()
    for entry in memory.entries:
        if entry.entry_id == entry_id and entry.deleted_at is None:
            forgotten_keys.add((entry.dataset_id, entry.category, entry.key))
            entries.append(entry.model_copy(update={"deleted_at": deleted_at}))
        else:
            entries.append(entry)
    if not forgotten_keys:
        raise ValueError("Memory entry does not exist.")
    finalized: list[MemoryEntry] = []
    for entry in entries:
        identity = (entry.dataset_id, entry.category, entry.key)
        if (
            identity in forgotten_keys
            and entry.deleted_at is None
            and (
                entry.supersedes == entry_id
                or entry.entry_id == entry_id
                or entry.superseded_by == entry_id
            )
        ):
            finalized.append(entry.model_copy(update={"deleted_at": deleted_at}))
        else:
            finalized.append(entry)
    return memory.model_copy(update={"entries": finalized})


def _in_requested_scope(
    entry: MemoryEntry,
    *,
    conversation_id: str | None,
    report_id: str | None,
    actor_id: str | None,
) -> bool:
    if entry.scope_kind == "conversation":
        return (
            conversation_id is None
            or entry.conversation_id is None
            or entry.conversation_id == conversation_id
        )
    if entry.scope_kind == "report":
        return report_id is not None and entry.report_id == report_id
    if entry.scope_kind == "user_dataset":
        return actor_id is not None and entry.actor_id == actor_id
    return False


def _is_expired(entry: MemoryEntry, now: datetime) -> bool:
    return entry.expires_at is not None and entry.expires_at <= now


def _is_semantically_stale(
    entry: MemoryEntry,
    current_semantic_version: str | None,
) -> bool:
    if current_semantic_version is None:
        return False
    if not entry.semantic_layer_version:
        return False
    if entry.semantic_layer_version == current_semantic_version:
        return False
    return not (entry.source_kind == "user_explicit" and entry.category == "preference")


def _meaningful(tokens: set[str]) -> set[str]:
    return tokens - {
        "a",
        "an",
        "and",
        "for",
        "from",
        "in",
        "of",
        "on",
        "the",
        "to",
        "with",
    }


def _tokens(value: str) -> set[str]:
    return set(re.findall(r"[a-z0-9_]+", value.lower()))


class MemoryRefused(Exception):
    """The proposed memory write is not a valid user-sourced entry.

    `retryable` is false when another attempt with different arguments cannot
    make this user turn into an explicit write (quoted or retrieved text).
    """

    retryable: bool

    def __init__(self, message: str, *, retryable: bool = True) -> None:
        super().__init__(message)
        self.retryable = retryable


USER_EXPLICIT_CATEGORIES: frozenset[MemoryCategory] = frozenset(
    {"fact", "decision", "preference", "open_question"}
)
_MEMORY_KEY = re.compile(r"^[a-z][a-z0-9-]{0,62}$")
_QUOTED_SPAN = re.compile(r'"([^"]+)"|“([^”]+)”|\'([^\']+)\'')


def normalize_memory_key(key: str) -> str:
    return key.strip().lower()


def require_memory_key(key: str) -> str:
    """Stable identity supplied by the model, never inferred from a sentence."""

    normalized = normalize_memory_key(key)
    if not _MEMORY_KEY.fullmatch(normalized):
        raise MemoryRefused(
            "Memory key must be a short lowercase slug such as time-grain."
        )
    if normalized.count("-") >= 6:
        raise MemoryRefused("Memory key must be a stable identity, not a sentence.")
    return normalized


def require_user_explicit_category(category: object) -> MemoryCategory:
    if not isinstance(category, str) or category not in USER_EXPLICIT_CATEGORIES:
        raise MemoryRefused(
            "Explicit memory category must be preference, decision, fact, "
            "or open_question."
        )
    return category  # type: ignore[return-value]


def require_memory_scope(
    scope_kind: object,
    *,
    conversation_id: str | None,
    report_id: str | None,
    actor_id: str | None,
) -> MemoryScopeKind:
    if scope_kind not in {"conversation", "report", "user_dataset"}:
        raise MemoryRefused(
            "Memory scope_kind must be conversation, report, or user_dataset."
        )
    if scope_kind == "conversation" and not conversation_id:
        raise MemoryRefused("Conversation-scoped memory needs this conversation.")
    if scope_kind == "report" and not report_id:
        raise MemoryRefused(
            "Report-scoped memory needs an open report. Use conversation scope."
        )
    if scope_kind == "user_dataset" and not actor_id:
        raise MemoryRefused("Dataset preference memory needs the current user.")
    return scope_kind  # type: ignore[return-value]


_MEMORY_ELABORATION_BUDGET = 7
QUOTED_MEMORY_REFUSAL = (
    "The current user turn does not support this as an explicit "
    "preference. Quoted or retrieved text cannot create one."
)


def user_turn_supports_memory(
    user_content: str,
    memory_content: str,
    *,
    prior_content: str | None = None,
) -> bool:
    """Quoted or retrieved text cannot authorize a user_explicit preference.

    Tokens that appear only inside quotes do not count. The live user turn
    must support the write: most of its unquoted tokens appear in the memory,
    with enough overlap that a quoted dataset phrase wrapped in "the docs say"
    cannot create a preference. Short corrections such as "use calendar weeks
    instead" may be restated more fully. Extra memory tokens beyond the user
    turn and the superseded entry are bounded so a second preference cannot
    ride along.
    """

    memory_tokens = _meaningful(_tokens(memory_content))
    if not memory_tokens:
        return False
    outside = _QUOTED_SPAN.sub(" ", user_content)
    outside_tokens = _meaningful(_tokens(outside))
    if not outside_tokens:
        return False
    overlap = memory_tokens & outside_tokens
    needed = min(2, len(outside_tokens))
    if len(overlap) < needed or len(overlap) * 2 < len(outside_tokens):
        return False
    prior_tokens = _meaningful(_tokens(prior_content or ""))
    extra = memory_tokens - outside_tokens - prior_tokens
    return len(extra) <= _MEMORY_ELABORATION_BUDGET
