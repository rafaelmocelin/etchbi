from __future__ import annotations

from backend.semantic.analysis_gate import (
    ADMIN_TEST_INSTRUCTIONS,
    EMPTY_LAYER_MESSAGE,
    MEMBER_NOT_READY_MESSAGE,
    bind_analysis_test_instructions,
    bound_analysis_test_instructions,
    decide_ordinary_analysis,
    inspect_dataset_analysis_readiness,
)


def test_empty_layer_blocks_members_and_allows_admin_test() -> None:
    blocked = inspect_dataset_analysis_readiness({})
    assert blocked.decision == "block"
    assert blocked.kind == "empty"
    assert blocked.message == EMPTY_LAYER_MESSAGE

    skeleton = inspect_dataset_analysis_readiness(
        {"version": 1, "table": {}, "columns": [], "metrics": [], "glossary": {}}
    )
    assert skeleton.kind == "empty"
    assert skeleton.decision == "block"

    member = decide_ordinary_analysis({}, is_admin=False)
    assert member.decision == "block"

    admin = decide_ordinary_analysis({}, is_admin=True)
    assert admin.decision == "allow_admin_test"
    assert ADMIN_TEST_INSTRUCTIONS in admin.role_instructions_suffix
    assert admin.test_mode is True
    bind_analysis_test_instructions(admin.role_instructions_suffix)
    assert ADMIN_TEST_INSTRUCTIONS in bound_analysis_test_instructions()
    bind_analysis_test_instructions("")


def test_missing_validation_stamp_is_grandfathered() -> None:
    layer = {"table": {"grain": "one row per day"}}
    decision = decide_ordinary_analysis(layer, is_admin=False)
    assert decision.decision == "allow"
    assert decision.role_instructions_suffix == ""


def test_ready_stamp_allows_members() -> None:
    layer = {
        "table": {"grain": "one row per day"},
        "semantic_validation": {"status": "ready"},
    }
    decision = decide_ordinary_analysis(layer, is_admin=False)
    assert decision.decision == "allow"


def test_ready_stamp_cannot_bypass_empty_or_malformed_semantic_content() -> None:
    empty = decide_ordinary_analysis(
        {"semantic_validation": {"status": "ready"}}, is_admin=False
    )
    assert empty.decision == "block"
    assert empty.kind == "empty"

    malformed = decide_ordinary_analysis(
        {
            "columns": [{"name": 17}],
            "semantic_validation": {"status": "ready"},
        },
        is_admin=False,
    )
    assert malformed.decision == "block"
    assert malformed.kind == "blocked"
    assert "malformed" in malformed.next_actions[0].lower()

    unsupported = decide_ordinary_analysis(
        {
            "version": 99,
            "table": {"grain": "one row per day"},
            "semantic_validation": {"status": "ready"},
        },
        is_admin=False,
    )
    assert unsupported.decision == "block"
    assert unsupported.kind == "blocked"


def test_blocked_stamp_uses_stored_next_actions() -> None:
    layer = {
        "semantic_validation": {
            "status": "blocked",
            "findings": [
                {
                    "severity": "error",
                    "message": "Grain is missing.",
                    "next_action": "Confirm the table grain.",
                },
                {
                    "severity": "error",
                    "next_action": "Confirm the table grain.",
                },
            ],
        }
    }
    member = decide_ordinary_analysis(layer, is_admin=False)
    assert member.decision == "block"
    assert member.message == MEMBER_NOT_READY_MESSAGE
    assert member.next_actions == ("Confirm the table grain.",)

    admin = decide_ordinary_analysis(layer, is_admin=True)
    assert admin.decision == "allow_admin_test"
    assert "Confirm the table grain." in admin.role_instructions_suffix
