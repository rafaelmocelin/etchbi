from __future__ import annotations

import pytest

from backend.models.skill_loader import (
    LATEST_SKILL_VERSIONS,
    load_latest_skill,
    load_skill,
)


def test_load_skill_returns_role_version_and_markdown_body() -> None:
    skill = load_skill("answer", 2)

    assert skill.role == "answer"
    assert skill.version == 2
    assert "submit_answer" in skill.body
    assert skill.body.strip()  # non-empty body loaded from file


def test_the_registry_holds_the_answer_and_configurator_skills_only() -> None:
    assert set(LATEST_SKILL_VERSIONS) == {"answer", "configurator"}
    assert LATEST_SKILL_VERSIONS["answer"] == 6
    # Earlier versions stay for history: calls and kept answers still resolve.
    for version in (1, 2, 3, 4, 5):
        assert load_skill("answer", version).version == version
    assert load_latest_skill("answer").version == 6


def test_load_skill_rejects_unknown_versions() -> None:
    with pytest.raises(FileNotFoundError):
        load_skill("answer", 999)


def test_load_skill_rejects_unknown_roles() -> None:
    with pytest.raises(FileNotFoundError):
        load_skill("nonexistent-role", 1)


def test_load_skill_rejects_path_traversal_as_unknown_role() -> None:
    with pytest.raises(FileNotFoundError):
        load_skill("../skills/answer", 1)


def test_load_latest_skill_rejects_unknown_roles() -> None:
    with pytest.raises(FileNotFoundError):
        load_latest_skill("nonexistent-role")


def test_load_configurator_skill_v1_returns_skill_object() -> None:
    skill = load_skill("configurator", 1)

    assert skill.role == "configurator"
    assert skill.version == 1
    assert skill.body.strip()


def test_configurator_skill_v1_body_contains_required_sections() -> None:
    skill = load_skill("configurator", 1)

    required_markers = [
        "run_profile_query",  # profiling tool present
        "ask_clarification",  # clarification tool present
        "finalize_semantic_layer",  # finalization tool present
        "Phase 1",  # deterministic baseline profile phase
        "Phase 3",  # clarification phase
        "Phase 6",  # quality score phase
        "starter question",  # starter question generation
        "1–10",  # quality score rubric bands
        "batch",  # batching pacing rule
    ]
    body_lower = skill.body.lower()
    for marker in required_markers:
        assert marker.lower() in body_lower, (
            f"Missing required section marker: {marker!r}"
        )
