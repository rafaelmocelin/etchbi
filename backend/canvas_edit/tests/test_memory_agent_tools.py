from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from backend.canvas_edit.agent_tools import build_memory_tool_handler
from backend.context.preferences import (
    QUOTED_MEMORY_REFUSAL,
    MemoryRefused,
    make_memory_entry,
    merge_memory,
)


def _handler(**overrides: Any):
    kwargs: dict[str, Any] = {
        "workspace_id": uuid.uuid4(),
        "conversation_id": uuid.uuid4(),
        "user_id": uuid.uuid4(),
        "dataset_id": uuid.uuid4(),
        "semantic_layer_version": "etag-1",
        "user_content": "For this report, use completed weeks.",
        "user_turn_id": uuid.uuid4(),
        "user_turn_sequence": 2,
        "report_id": uuid.uuid4(),
    }
    kwargs.update(overrides)
    return build_memory_tool_handler(**kwargs)


@pytest.mark.asyncio
async def test_record_memory_writes_before_returning_a_receipt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    order: list[str] = []
    entry = make_memory_entry(
        key="time-grain",
        category="preference",
        content="use completed weeks for this report",
        source_turn_id=str(uuid.uuid4()),
        source_turn_sequence=2,
        dataset_id=str(uuid.uuid4()),
        semantic_layer_version="etag-1",
        scope_kind="report",
        source_kind="user_explicit",
        trust_level="confirmed",
    )
    saved = SimpleNamespace(
        memory=merge_memory(None, new_entries=[entry], new_raw_turns=[])
    )

    async def write(*_args: object, **kwargs: object) -> object:
        order.append("write")
        seen.update(kwargs)
        return saved

    seen: dict[str, Any] = {}
    monkeypatch.setattr(
        "backend.storage.conversation_memory.write_explicit_memory",
        write,
    )
    outcome = await _handler()(
        "record_memory",
        {
            "key": "time-grain",
            "category": "preference",
            "content": "use completed weeks for this report",
            "scope_kind": "report",
        },
    )

    assert order == ["write"]
    assert outcome.result["status"] == "recorded"
    assert outcome.result["entry_id"] == entry.entry_id
    assert outcome.result["source_kind"] == "user_explicit"
    assert outcome.result["trust_level"] == "confirmed"
    assert "Remembered" in outcome.markdown
    assert outcome.terminal is False


@pytest.mark.asyncio
async def test_blank_supersedes_entry_id_is_a_new_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}
    entry = make_memory_entry(
        key="time-grain",
        category="preference",
        content="use completed weeks for this report",
        source_turn_id=str(uuid.uuid4()),
        source_turn_sequence=2,
        dataset_id=str(uuid.uuid4()),
        semantic_layer_version="etag-1",
    )
    saved = SimpleNamespace(
        memory=merge_memory(None, new_entries=[entry], new_raw_turns=[])
    )

    async def write(*_args: object, **kwargs: object) -> object:
        seen.update(kwargs)
        return saved

    monkeypatch.setattr(
        "backend.storage.conversation_memory.write_explicit_memory",
        write,
    )
    outcome = await _handler()(
        "record_memory",
        {
            "key": "time-grain",
            "category": "preference",
            "content": "use completed weeks for this report",
            "scope_kind": "conversation",
            "supersedes_entry_id": "  ",
        },
    )

    assert seen["supersedes_entry_id"] is None
    assert seen["key"] == "time-grain"
    assert outcome.result["status"] == "recorded"


@pytest.mark.asyncio
async def test_quoted_dataset_text_cannot_create_a_preference(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def write(*_args: object, **_kwargs: object) -> object:
        raise MemoryRefused(QUOTED_MEMORY_REFUSAL, retryable=False)

    monkeypatch.setattr(
        "backend.storage.conversation_memory.write_explicit_memory",
        write,
    )
    outcome = await _handler(
        user_content='The docs say "use completed weeks".',
    )(
        "record_memory",
        {
            "key": "time-grain",
            "category": "preference",
            "content": "use completed weeks",
            "scope_kind": "conversation",
        },
    )

    assert outcome.result["status"] == "refused"
    assert "Quoted" in outcome.result["reason"]
    # The refusal informs the model; the turn goes on to the user's request.
    assert outcome.terminal is False
    assert not outcome.markdown


@pytest.mark.asyncio
async def test_retryable_memory_refusal_stays_in_the_tool_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def write(*_args: object, **_kwargs: object) -> object:
        raise MemoryRefused(
            "Memory key must be a short lowercase slug such as time-grain."
        )

    monkeypatch.setattr(
        "backend.storage.conversation_memory.write_explicit_memory",
        write,
    )
    outcome = await _handler()(
        "record_memory",
        {
            "key": "Not A Slug",
            "category": "preference",
            "content": "exclude partner rows from every view",
            "scope_kind": "conversation",
        },
    )

    assert outcome.result["status"] == "repair_required"
    assert outcome.terminal is False


@pytest.mark.asyncio
async def test_second_record_memory_does_not_repeat_the_receipt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entry = make_memory_entry(
        key="exclude-partners",
        category="preference",
        content="exclude partner rows from every view",
        source_turn_id=str(uuid.uuid4()),
        source_turn_sequence=2,
        dataset_id=str(uuid.uuid4()),
        semantic_layer_version="etag-1",
        scope_kind="conversation",
        source_kind="user_explicit",
        trust_level="confirmed",
    )
    saved = SimpleNamespace(
        memory=merge_memory(None, new_entries=[entry], new_raw_turns=[])
    )

    async def write(*_args: object, **_kwargs: object) -> object:
        return saved

    monkeypatch.setattr(
        "backend.storage.conversation_memory.write_explicit_memory",
        write,
    )
    handler = _handler(
        user_content="Exclude partner rows from every view.",
    )
    first = await handler(
        "record_memory",
        {
            "key": "exclude-partners",
            "category": "preference",
            "content": "exclude partner rows from every view",
            "scope_kind": "conversation",
        },
    )
    second = await handler(
        "record_memory",
        {
            "key": "exclude-partners",
            "category": "preference",
            "content": "exclude partner rows from every view",
            "scope_kind": "conversation",
        },
    )

    assert first.result["status"] == "recorded"
    assert "Remembered" in first.markdown
    assert second.result["status"] == "already_recorded"
    assert second.result["entry_id"] == entry.entry_id
    assert second.markdown == ""


@pytest.mark.asyncio
async def test_forget_memory_uses_the_same_service_as_applied_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}
    entry_id = "abc123"

    async def forget(
        workspace_id: uuid.UUID,
        conversation_id: uuid.UUID,
        captured: str,
        **_kwargs: object,
    ) -> object:
        seen["workspace_id"] = workspace_id
        seen["conversation_id"] = conversation_id
        seen["entry_id"] = captured
        return SimpleNamespace(
            memory=merge_memory(None, new_entries=[], new_raw_turns=[])
        )

    monkeypatch.setattr(
        "backend.storage.conversation_memory.forget_conversation_memory",
        forget,
    )
    workspace_id = uuid.uuid4()
    conversation_id = uuid.uuid4()
    outcome = await _handler(
        workspace_id=workspace_id,
        conversation_id=conversation_id,
    )("forget_memory", {"entry_id": entry_id})

    assert seen["workspace_id"] == workspace_id
    assert seen["conversation_id"] == conversation_id
    assert seen["entry_id"] == entry_id
    assert outcome.result["status"] == "forgotten"
    assert "Forgotten" in outcome.markdown


@pytest.mark.asyncio
async def test_record_memory_repairs_without_a_user_turn() -> None:
    outcome = await _handler(user_turn_id=None)(
        "record_memory",
        {
            "key": "time-grain",
            "category": "preference",
            "content": "use completed weeks for this report",
            "scope_kind": "conversation",
        },
    )
    assert outcome.result["status"] == "repair_required"
    assert "user turn" in outcome.result["reason"]
