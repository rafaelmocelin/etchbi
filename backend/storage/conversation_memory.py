from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, cast

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Row

from backend.context.preferences import (
    QUOTED_MEMORY_REFUSAL,
    ArtifactReference,
    MemoryCategory,
    MemoryEntry,
    MemoryRefused,
    MemoryScopeKind,
    MemorySourceKind,
    MemoryTrustLevel,
    StructuredMemory,
    forget_memory_entry,
    make_memory_entry,
    merge_memory,
    require_memory_key,
    require_memory_scope,
    require_user_explicit_category,
    user_turn_supports_memory,
)
from backend.models.schema import (
    conversations_table,
    memory_cursors_table,
    memory_derivations_table,
    memory_entries_table,
)
from backend.shared.db import metadata_session
from backend.shared.jsonable import json_safe

MemorySaveResult = Literal["version_conflict"]


@dataclass(frozen=True, slots=True)
class StoredConversationMemory:
    conversation_id: uuid.UUID
    dataset_id: uuid.UUID
    memory: StructuredMemory
    storage_version: int


def _conversation_scope_key(conversation_id: uuid.UUID) -> str:
    return f"conversation:{conversation_id}"


def _row_id(workspace_id: uuid.UUID, logical_id: str) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_URL, f"etchbi.memory:{workspace_id}:{logical_id}")


def _as_uuid(value: str | None) -> uuid.UUID | None:
    if value is None:
        return None
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


async def load_structured_memory(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    *,
    actor_id: uuid.UUID | None = None,
) -> StoredConversationMemory | None:
    """Load conversation memory from typed rows."""

    async with metadata_session() as session:
        dataset_id = await session.scalar(
            sa.select(conversations_table.c.dataset_id).where(
                conversations_table.c.workspace_id == workspace_id,
                conversations_table.c.id == conversation_id,
                conversations_table.c.soft_deleted_at.is_(None),
            )
        )
        if dataset_id is None:
            return None

        cursor = (
            await session.execute(
                sa.select(memory_cursors_table).where(
                    memory_cursors_table.c.workspace_id == workspace_id,
                    memory_cursors_table.c.dataset_id == dataset_id,
                    memory_cursors_table.c.scope_key
                    == _conversation_scope_key(conversation_id),
                )
            )
        ).one_or_none()

        entries = await _load_conversation_entries(
            session,
            workspace_id,
            conversation_id,
            dataset_id=dataset_id,
            actor_id=actor_id,
        )
        if cursor is None:
            memory = StructuredMemory(entries=entries, raw_tail=[])
            _assert_dataset_scope(memory, dataset_id)
            return StoredConversationMemory(
                conversation_id=conversation_id,
                dataset_id=dataset_id,
                memory=memory,
                storage_version=0,
            )
        memory = StructuredMemory(
            through_turn_sequence=int(cursor.last_processed_turn_sequence),
            entries=entries,
            raw_tail=[],
        )
        _assert_dataset_scope(memory, dataset_id)
        return StoredConversationMemory(
            conversation_id=conversation_id,
            dataset_id=dataset_id,
            memory=memory,
            storage_version=int(cursor.optimistic_version),
        )


async def save_structured_memory(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    memory: StructuredMemory,
    *,
    expected_version: int,
) -> StoredConversationMemory | MemorySaveResult | None:
    """Persist typed rows with optimistic versioning."""

    if expected_version < 0:
        raise ValueError("Expected memory version must be non-negative.")

    persisted = memory.model_copy(update={"raw_tail": []})
    async with metadata_session() as session:
        dataset_id = await session.scalar(
            sa.select(conversations_table.c.dataset_id).where(
                conversations_table.c.workspace_id == workspace_id,
                conversations_table.c.id == conversation_id,
                conversations_table.c.soft_deleted_at.is_(None),
            )
        )
        if dataset_id is None:
            return None
        _assert_dataset_scope(persisted, dataset_id)
        persisted = _stamp_conversation_scope(
            persisted,
            workspace_id=workspace_id,
            conversation_id=conversation_id,
        )
        scope_key = _conversation_scope_key(conversation_id)
        existing_version = await session.scalar(
            sa.select(memory_cursors_table.c.optimistic_version).where(
                memory_cursors_table.c.workspace_id == workspace_id,
                memory_cursors_table.c.dataset_id == dataset_id,
                memory_cursors_table.c.scope_key == scope_key,
            )
        )
        if existing_version is None:
            if expected_version != 0:
                return "version_conflict"
            await _replace_conversation_entries(
                session,
                workspace_id=workspace_id,
                dataset_id=dataset_id,
                conversation_id=conversation_id,
                memory=persisted,
            )
            await session.execute(
                sa.insert(memory_cursors_table).values(
                    id=uuid.uuid4(),
                    workspace_id=workspace_id,
                    dataset_id=dataset_id,
                    scope_kind="conversation",
                    scope_key=scope_key,
                    conversation_id=conversation_id,
                    last_processed_turn_sequence=persisted.through_turn_sequence,
                    optimistic_version=1,
                )
            )
            await session.commit()
            return StoredConversationMemory(
                conversation_id=conversation_id,
                dataset_id=dataset_id,
                memory=persisted,
                storage_version=1,
            )

        if int(existing_version) != expected_version:
            return "version_conflict"

        await _replace_conversation_entries(
            session,
            workspace_id=workspace_id,
            dataset_id=dataset_id,
            conversation_id=conversation_id,
            memory=persisted,
        )
        result = await session.execute(
            sa.update(memory_cursors_table)
            .where(
                memory_cursors_table.c.workspace_id == workspace_id,
                memory_cursors_table.c.dataset_id == dataset_id,
                memory_cursors_table.c.scope_key == scope_key,
                memory_cursors_table.c.optimistic_version == expected_version,
            )
            .values(
                last_processed_turn_sequence=persisted.through_turn_sequence,
                optimistic_version=expected_version + 1,
                updated_at=datetime.now(UTC),
            )
            .returning(memory_cursors_table.c.id)
        )
        if result.scalar_one_or_none() is None:
            await session.rollback()
            return "version_conflict"
        await session.commit()

    return StoredConversationMemory(
        conversation_id=conversation_id,
        dataset_id=dataset_id,
        memory=persisted,
        storage_version=expected_version + 1,
    )


async def list_conversation_memory(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    *,
    actor_id: uuid.UUID | None = None,
) -> StoredConversationMemory | None:
    return await load_structured_memory(
        workspace_id, conversation_id, actor_id=actor_id
    )


async def write_explicit_memory(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    *,
    dataset_id: uuid.UUID,
    key: str,
    category: object,
    content: str,
    scope_kind: object,
    user_content: str,
    source_turn_id: str,
    source_turn_sequence: int,
    semantic_layer_version: str,
    actor_id: uuid.UUID | None = None,
    report_id: uuid.UUID | None = None,
    supersedes_entry_id: str | None = None,
) -> StoredConversationMemory:
    """Persist a user-sourced memory row before the model acknowledges it."""

    normalized_content = " ".join(str(content).split())
    if not normalized_content:
        raise MemoryRefused("Memory content is required.")
    report_id_str = str(report_id) if report_id is not None else None
    actor_id_str = str(actor_id) if actor_id is not None else None
    if isinstance(supersedes_entry_id, str):
        supersedes_entry_id = supersedes_entry_id.strip() or None
    if not supersedes_entry_id:
        normalized_key = require_memory_key(key)
        normalized_category = require_user_explicit_category(category)
        normalized_scope = require_memory_scope(
            scope_kind,
            conversation_id=str(conversation_id),
            report_id=report_id_str,
            actor_id=actor_id_str,
        )
    else:
        normalized_key = ""
        normalized_category = "preference"
        normalized_scope = "conversation"
    source_user_text = " ".join(str(user_content).split()) or None
    for _attempt in range(2):
        stored = await load_structured_memory(
            workspace_id, conversation_id, actor_id=actor_id
        )
        if stored is None:
            raise MemoryRefused("Conversation not found.")
        prior = None
        if supersedes_entry_id:
            prior = next(
                (
                    entry
                    for entry in stored.memory.entries
                    if entry.entry_id == supersedes_entry_id
                ),
                None,
            )
            if prior is None or not prior.active:
                raise MemoryRefused("That memory entry is no longer current.")
            if prior.dataset_id != str(dataset_id):
                raise MemoryRefused("Memory corrections cannot cross Dataset scope.")
            normalized_key = prior.key
            normalized_category = prior.category
            normalized_scope = prior.scope_kind
            report_id_str = prior.report_id
            actor_id_str = prior.actor_id or actor_id_str
        if not user_turn_supports_memory(
            user_content,
            normalized_content,
            prior_content=prior.content if prior is not None else None,
        ):
            raise MemoryRefused(QUOTED_MEMORY_REFUSAL, retryable=False)
        sequence = max(source_turn_sequence, stored.memory.through_turn_sequence + 1)
        origin_conversation_id = (
            prior.conversation_id
            if prior is not None and prior.conversation_id
            else str(conversation_id)
        )
        entry = make_memory_entry(
            key=normalized_key,
            category=normalized_category,
            content=normalized_content,
            source_turn_id=source_turn_id,
            source_turn_sequence=sequence,
            dataset_id=str(dataset_id),
            semantic_layer_version=semantic_layer_version,
            scope_kind=normalized_scope,
            source_kind="user_explicit",
            trust_level="confirmed",
            workspace_id=str(workspace_id),
            conversation_id=origin_conversation_id,
            report_id=report_id_str,
            actor_id=actor_id_str,
            supersedes_entry_id=prior.entry_id if prior is not None else None,
            source_user_text=source_user_text,
        )
        updated = merge_memory(
            stored.memory,
            new_entries=[entry],
            new_raw_turns=[],
            raw_tail_limit=0,
        )
        saved = await save_structured_memory(
            workspace_id,
            conversation_id,
            updated,
            expected_version=stored.storage_version,
        )
        if saved == "version_conflict":
            continue
        if saved is None:
            raise MemoryRefused("Conversation not found.")
        if prior is not None:
            await record_memory_derivation(
                workspace_id,
                source_kind="memory_entry",
                source_id=prior.entry_id,
                derived_kind="memory_entry",
                derived_id=entry.entry_id,
            )
        return saved
    raise MemoryRefused("Memory was updated concurrently. Retry.")


async def correct_conversation_memory(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    *,
    entry_id: str,
    content: str,
    source_turn_id: str,
    source_turn_sequence: int,
    semantic_layer_version: str,
    actor_id: uuid.UUID | None = None,
    user_content: str | None = None,
) -> StoredConversationMemory | MemorySaveResult | None:
    stored = await load_structured_memory(
        workspace_id, conversation_id, actor_id=actor_id
    )
    if stored is None:
        return None
    prior = next(
        (entry for entry in stored.memory.entries if entry.entry_id == entry_id),
        None,
    )
    if prior is None or not prior.active:
        raise ValueError("Memory entry does not exist.")
    supporting = user_content if user_content is not None else content
    try:
        return await write_explicit_memory(
            workspace_id,
            conversation_id,
            dataset_id=uuid.UUID(prior.dataset_id),
            key=prior.key,
            category=prior.category,
            content=content,
            scope_kind=prior.scope_kind,
            user_content=supporting,
            source_turn_id=source_turn_id,
            source_turn_sequence=source_turn_sequence,
            semantic_layer_version=semantic_layer_version,
            actor_id=actor_id,
            report_id=uuid.UUID(prior.report_id) if prior.report_id else None,
            supersedes_entry_id=prior.entry_id,
        )
    except MemoryRefused as exc:
        raise ValueError(str(exc)) from exc


async def forget_conversation_memory(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    entry_id: str,
    *,
    actor_id: uuid.UUID | None = None,
) -> StoredConversationMemory | MemorySaveResult | None:
    saved: StoredConversationMemory | MemorySaveResult | None = "version_conflict"
    for _attempt in range(2):
        stored = await load_structured_memory(
            workspace_id, conversation_id, actor_id=actor_id
        )
        if stored is None:
            return None
        updated = forget_memory_entry(stored.memory, entry_id)
        saved = await save_structured_memory(
            workspace_id,
            conversation_id,
            updated,
            expected_version=stored.storage_version,
        )
        if saved == "version_conflict":
            continue
        if saved is not None:
            await invalidate_memory_derivations(
                workspace_id,
                source_kind="memory_entry",
                source_id=entry_id,
            )
        return saved
    return saved


async def search_conversation_memory(
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    query: str,
    *,
    limit: int = 12,
) -> list[MemoryEntry]:
    tokens = " ".join(query.split())
    if not tokens:
        return []
    async with metadata_session() as session:
        dataset_id = await session.scalar(
            sa.select(conversations_table.c.dataset_id).where(
                conversations_table.c.workspace_id == workspace_id,
                conversations_table.c.id == conversation_id,
                conversations_table.c.soft_deleted_at.is_(None),
            )
        )
        if dataset_id is None:
            return []
        tsquery = sa.func.websearch_to_tsquery("simple", tokens)
        rows = await session.execute(
            sa.select(memory_entries_table)
            .where(
                memory_entries_table.c.workspace_id == workspace_id,
                memory_entries_table.c.dataset_id == dataset_id,
                memory_entries_table.c.conversation_id == conversation_id,
                memory_entries_table.c.deleted_at.is_(None),
                memory_entries_table.c.superseded_by_logical_id.is_(None),
                memory_entries_table.c.search_tsv.op("@@")(tsquery),
            )
            .order_by(
                sa.func.ts_rank(memory_entries_table.c.search_tsv, tsquery).desc()
            )
            .limit(max(1, limit))
        )
        return [_entry_from_row(row) for row in rows]


async def record_memory_derivation(
    workspace_id: uuid.UUID,
    *,
    source_kind: str,
    source_id: str,
    derived_kind: str,
    derived_id: str,
) -> None:
    async with metadata_session() as session:
        statement = (
            pg_insert(memory_derivations_table)
            .values(
                id=uuid.uuid4(),
                workspace_id=workspace_id,
                source_kind=source_kind,
                source_id=source_id,
                derived_kind=derived_kind,
                derived_id=derived_id,
            )
            .on_conflict_do_nothing(
                index_elements=[
                    "workspace_id",
                    "source_kind",
                    "source_id",
                    "derived_kind",
                    "derived_id",
                ]
            )
        )
        await session.execute(statement)
        await session.commit()


async def invalidate_memory_derivations(
    workspace_id: uuid.UUID,
    *,
    source_kind: str,
    source_id: str,
) -> None:
    now = datetime.now(UTC)
    async with metadata_session() as session:
        derived_rows = (
            await session.execute(
                sa.select(
                    memory_derivations_table.c.derived_kind,
                    memory_derivations_table.c.derived_id,
                ).where(
                    memory_derivations_table.c.workspace_id == workspace_id,
                    memory_derivations_table.c.source_kind == source_kind,
                    memory_derivations_table.c.source_id == source_id,
                    memory_derivations_table.c.invalidated_at.is_(None),
                )
            )
        ).all()
        await session.execute(
            sa.update(memory_derivations_table)
            .where(
                memory_derivations_table.c.workspace_id == workspace_id,
                memory_derivations_table.c.source_kind == source_kind,
                memory_derivations_table.c.source_id == source_id,
                memory_derivations_table.c.invalidated_at.is_(None),
            )
            .values(invalidated_at=now)
        )
        derived_logical_ids = [
            row.derived_id for row in derived_rows if row.derived_kind == "memory_entry"
        ]
        if derived_logical_ids:
            await session.execute(
                sa.update(memory_entries_table)
                .where(
                    memory_entries_table.c.workspace_id == workspace_id,
                    memory_entries_table.c.logical_id.in_(derived_logical_ids),
                    memory_entries_table.c.deleted_at.is_(None),
                )
                .values(deleted_at=now, updated_at=now)
            )
        await session.commit()


async def _load_conversation_entries(
    session: Any,
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    *,
    dataset_id: uuid.UUID | None = None,
    actor_id: uuid.UUID | None = None,
) -> list[MemoryEntry]:
    scope_filter = memory_entries_table.c.conversation_id == conversation_id
    if actor_id is not None and dataset_id is not None:
        scope_filter = sa.or_(
            scope_filter,
            sa.and_(
                memory_entries_table.c.scope_kind == "user_dataset",
                memory_entries_table.c.dataset_id == dataset_id,
                memory_entries_table.c.actor_id == actor_id,
                sa.or_(
                    memory_entries_table.c.conversation_id.is_(None),
                    sa.exists(
                        sa.select(sa.literal(1)).where(
                            conversations_table.c.id
                            == memory_entries_table.c.conversation_id,
                            conversations_table.c.workspace_id == workspace_id,
                            conversations_table.c.archived_at.is_(None),
                            conversations_table.c.soft_deleted_at.is_(None),
                        )
                    ),
                ),
            ),
        )
    rows = await session.execute(
        sa.select(memory_entries_table)
        .where(
            memory_entries_table.c.workspace_id == workspace_id,
            scope_filter,
        )
        .order_by(
            memory_entries_table.c.source_turn_sequence.asc().nulls_last(),
            memory_entries_table.c.logical_id.asc(),
        )
    )
    seen: set[str] = set()
    entries: list[MemoryEntry] = []
    for row in rows:
        entry = _entry_from_row(row)
        if entry.entry_id in seen:
            continue
        seen.add(entry.entry_id)
        entries.append(entry)
    return entries


async def _replace_conversation_entries(
    session: Any,
    *,
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    conversation_id: uuid.UUID,
    memory: StructuredMemory,
) -> None:
    this_id = str(conversation_id)
    local_entries: list[MemoryEntry] = []
    foreign_user_dataset: list[MemoryEntry] = []
    for entry in memory.entries:
        if (
            entry.scope_kind == "user_dataset"
            and entry.conversation_id
            and entry.conversation_id != this_id
        ):
            foreign_user_dataset.append(entry)
        else:
            local_entries.append(entry)
    await session.execute(
        sa.delete(memory_entries_table).where(
            memory_entries_table.c.workspace_id == workspace_id,
            memory_entries_table.c.conversation_id == conversation_id,
        )
    )
    if local_entries:
        await session.execute(
            sa.insert(memory_entries_table),
            [
                _entry_to_row(workspace_id, dataset_id, conversation_id, entry)
                for entry in local_entries
            ],
        )
    for entry in foreign_user_dataset:
        await _upsert_memory_entry(
            session,
            workspace_id=workspace_id,
            dataset_id=dataset_id,
            conversation_id=conversation_id,
            entry=entry,
        )


async def _upsert_memory_entry(
    session: Any,
    *,
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    conversation_id: uuid.UUID,
    entry: MemoryEntry,
) -> None:
    row = _entry_to_row(workspace_id, dataset_id, conversation_id, entry)
    statement = pg_insert(memory_entries_table).values(**row)
    statement = statement.on_conflict_do_update(
        index_elements=["id"],
        set_={
            column: getattr(statement.excluded, column)
            for column in row
            if column != "id"
        },
    )
    await session.execute(statement)


def _entry_to_row(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    conversation_id: uuid.UUID,
    entry: MemoryEntry,
) -> dict[str, object]:
    artifact = entry.artifact
    origin_conversation_id = conversation_id
    if entry.scope_kind == "user_dataset" and entry.conversation_id:
        parsed = _as_uuid(entry.conversation_id)
        if parsed is not None:
            origin_conversation_id = parsed
    payload: dict[str, object] = {
        "text": entry.content,
        "source_turn_id": entry.source_turn_id,
    }
    if entry.source_user_text:
        payload["source_user_text"] = entry.source_user_text
    return {
        "id": _row_id(workspace_id, entry.entry_id),
        "logical_id": entry.entry_id,
        "workspace_id": workspace_id,
        "dataset_id": dataset_id,
        "conversation_id": origin_conversation_id,
        "report_id": _as_uuid(entry.report_id),
        "actor_id": _as_uuid(entry.actor_id),
        "scope_kind": entry.scope_kind,
        "category": entry.category,
        "key": entry.key,
        "content_json": json_safe(payload),
        "source_kind": entry.source_kind,
        "trust_level": entry.trust_level,
        "source_turn_id": _as_uuid(entry.source_turn_id),
        "source_turn_sequence": entry.source_turn_sequence,
        "semantic_layer_version": entry.semantic_layer_version,
        "artifact_kind": None if artifact is None else artifact.kind,
        "artifact_id": None if artifact is None else artifact.artifact_id,
        "result_fingerprint": None if artifact is None else artifact.result_fingerprint,
        "artifact_label": None if artifact is None else artifact.label,
        "supersedes_logical_id": entry.supersedes,
        "superseded_by_logical_id": entry.superseded_by,
        "valid_from": entry.created_at,
        "expires_at": entry.expires_at,
        "deleted_at": entry.deleted_at,
        "created_at": entry.created_at,
        "updated_at": datetime.now(UTC),
    }


def _entry_from_row(row: Row[Any] | Any) -> MemoryEntry:
    mapping = cast(
        Mapping[str, Any],
        row._mapping if hasattr(row, "_mapping") else row,
    )
    payload = mapping["content_json"] or {}
    text = ""
    source_turn_id = str(mapping["logical_id"])
    source_user_text = None
    if isinstance(payload, dict):
        raw_text = payload.get("text")
        if isinstance(raw_text, str):
            text = raw_text
        raw_source = payload.get("source_turn_id")
        if isinstance(raw_source, str) and raw_source:
            source_turn_id = raw_source
        raw_user = payload.get("source_user_text")
        if isinstance(raw_user, str) and raw_user.strip():
            source_user_text = " ".join(raw_user.split())
    elif mapping["source_turn_id"] is not None:
        source_turn_id = str(mapping["source_turn_id"])
    artifact = None
    if mapping["artifact_id"]:
        artifact = ArtifactReference(
            kind=cast(Any, mapping["artifact_kind"] or "turn"),
            artifact_id=str(mapping["artifact_id"]),
            result_fingerprint=mapping["result_fingerprint"],
            label=mapping["artifact_label"],
        )
    return MemoryEntry(
        entry_id=str(mapping["logical_id"]),
        key=str(mapping["key"]),
        category=cast(MemoryCategory, mapping["category"]),
        content=text,
        source_turn_id=source_turn_id,
        source_turn_sequence=int(mapping["source_turn_sequence"] or 0),
        dataset_id=str(mapping["dataset_id"]),
        semantic_layer_version=str(mapping["semantic_layer_version"] or ""),
        created_at=mapping["created_at"],
        artifact=artifact,
        supersedes=mapping["supersedes_logical_id"],
        superseded_by=mapping["superseded_by_logical_id"],
        scope_kind=cast(MemoryScopeKind, mapping["scope_kind"]),
        source_kind=cast(MemorySourceKind, mapping["source_kind"]),
        trust_level=cast(MemoryTrustLevel, mapping["trust_level"]),
        workspace_id=str(mapping["workspace_id"]),
        conversation_id=(
            str(mapping["conversation_id"]) if mapping["conversation_id"] else None
        ),
        report_id=str(mapping["report_id"]) if mapping["report_id"] else None,
        actor_id=str(mapping["actor_id"]) if mapping["actor_id"] else None,
        expires_at=mapping["expires_at"],
        deleted_at=mapping["deleted_at"],
        source_user_text=source_user_text,
    )


def _stamp_conversation_scope(
    memory: StructuredMemory,
    *,
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
) -> StructuredMemory:
    return memory.model_copy(
        update={
            "raw_tail": [],
            "entries": [
                entry.model_copy(
                    update={
                        "workspace_id": entry.workspace_id or str(workspace_id),
                        "conversation_id": entry.conversation_id
                        or str(conversation_id),
                    }
                )
                for entry in memory.entries
            ],
        }
    )


def _assert_dataset_scope(memory: StructuredMemory, dataset_id: uuid.UUID) -> None:
    expected_dataset_id = str(dataset_id)
    if any(entry.dataset_id != expected_dataset_id for entry in memory.entries):
        raise ValueError("Structured memory cannot cross Dataset scope.")
