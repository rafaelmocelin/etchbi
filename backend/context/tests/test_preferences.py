from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from backend.context.preferences import (
    ArtifactReference,
    MemoryRefused,
    RawTailTurn,
    StructuredMemory,
    forget_memory_entry,
    make_memory_entry,
    merge_memory,
    require_memory_key,
    user_turn_supports_memory,
)

NOW = datetime(2026, 7, 16, tzinfo=UTC)


def _entry(
    *,
    key: str,
    content: str,
    sequence: int,
    category: str = "assumption",
    dataset_id: str = "ds-1",
    artifact: ArtifactReference | None = None,
):
    return make_memory_entry(
        key=key,
        category=category,  # type: ignore[arg-type]
        content=content,
        source_turn_id=f"turn-{sequence}",
        source_turn_sequence=sequence,
        dataset_id=dataset_id,
        semantic_layer_version="etag-1",
        created_at=NOW + timedelta(minutes=sequence),
        artifact=artifact,
    )


def test_incremental_merge_supersedes_correction_and_keeps_attribution() -> None:
    first = _entry(key="timezone", content="Reporting uses UTC", sequence=2)
    memory = merge_memory(
        None,
        new_entries=[first],
        new_raw_turns=[
            RawTailTurn(turn_id="turn-2", sequence=2, role="user", text="Use UTC")
        ],
    )
    correction = _entry(
        key="timezone",
        content="Reporting uses America/New_York",
        sequence=4,
    )
    updated = merge_memory(
        memory,
        new_entries=[first, correction],
        new_raw_turns=[
            RawTailTurn(
                turn_id="turn-4",
                sequence=4,
                role="user",
                text="Correction: use New York time",
            )
        ],
    )

    assert updated.through_turn_sequence == 4
    assert len(updated.entries) == 2
    assert updated.entries[0].superseded_by == correction.entry_id
    assert updated.entries[1].supersedes == first.entry_id
    assert updated.entries[1].source_turn_id == "turn-4"


def test_merge_only_consumes_turns_after_cursor_and_bounds_raw_tail() -> None:
    initial = StructuredMemory(through_turn_sequence=5)
    updated = merge_memory(
        initial,
        new_entries=[
            _entry(key="old", content="old", sequence=4),
            _entry(key="new", content="new", sequence=6),
        ],
        new_raw_turns=[
            RawTailTurn(turn_id="turn-4", sequence=4, role="user", text="old"),
            RawTailTurn(turn_id="turn-6", sequence=6, role="user", text="new"),
            RawTailTurn(turn_id="turn-7", sequence=7, role="assistant", text="ok"),
        ],
        raw_tail_limit=1,
    )

    assert [entry.key for entry in updated.entries] == ["new"]
    assert [turn.turn_id for turn in updated.raw_tail] == ["turn-7"]
    assert updated.through_turn_sequence == 7


def test_artifact_reference_keeps_fingerprint_without_raw_rows() -> None:
    artifact = ArtifactReference(
        kind="evidence",
        artifact_id="turn-8:query-1",
        result_fingerprint="sha256:abc",
        label="Previous regional breakdown",
    )
    memory = merge_memory(
        None,
        new_entries=[
            _entry(
                key="regional-breakdown",
                content="Europe led revenue",
                sequence=8,
                category="artifact",
                artifact=artifact,
            )
        ],
        new_raw_turns=[],
    )

    assert memory.entries[0].artifact == artifact
    assert "rows" not in memory.model_dump_json().lower()


def test_explicit_correction_supersedes_an_assumption_with_a_fact() -> None:
    assumption = _entry(
        key="reporting-timezone", content="Reporting uses UTC", sequence=1
    )
    correction = make_memory_entry(
        key="reporting-timezone",
        category="fact",
        content="Reporting uses America/New_York",
        source_turn_id="turn-3",
        source_turn_sequence=3,
        dataset_id="ds-1",
        semantic_layer_version="etag-2",
        created_at=NOW + timedelta(minutes=3),
        supersedes_entry_id=assumption.entry_id,
    )

    memory = merge_memory(None, new_entries=[assumption, correction], new_raw_turns=[])

    assert memory.entries[0].superseded_by == correction.entry_id
    assert [entry.active for entry in memory.entries] == [False, True]


def test_forgetting_an_entry_soft_deletes_it() -> None:
    entry = _entry(key="timezone", content="Reporting uses UTC", sequence=1)
    memory = merge_memory(None, new_entries=[entry], new_raw_turns=[])

    forgotten = forget_memory_entry(memory, entry.entry_id, now=NOW)

    assert forgotten.entries[0].deleted_at == NOW
    assert not forgotten.entries[0].active
    with pytest.raises(ValueError):
        forget_memory_entry(memory, "missing")


def test_memory_key_must_be_a_slug_not_the_first_words_of_a_sentence() -> None:
    assert require_memory_key("time-grain") == "time-grain"
    with pytest.raises(MemoryRefused):
        require_memory_key("for this report use completed weeks please now")
    with pytest.raises(MemoryRefused):
        require_memory_key("Time Grain")


def test_quoted_user_text_does_not_support_explicit_memory() -> None:
    assert user_turn_supports_memory(
        "For this report, use completed weeks.",
        "use completed weeks for this report",
    )
    assert user_turn_supports_memory(
        "Use calendar weeks instead.",
        "Use calendar weeks for this report's time grain (not completed weeks).",
        prior_content="use completed weeks for this report",
    )
    assert not user_turn_supports_memory(
        "Use calendar weeks instead.",
        "Use calendar weeks for this report's time grain (not completed weeks) "
        "and always exclude test accounts.",
        prior_content="use completed weeks for this report",
    )
    assert not user_turn_supports_memory(
        'The docs say "use completed weeks".',
        "use completed weeks",
    )
    assert not user_turn_supports_memory(
        'Use the "completed weeks" grain.',
        "use completed weeks",
    )
