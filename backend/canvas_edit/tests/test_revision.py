from backend.canvas_edit.revision import check_revision


def test_matching_versions_apply() -> None:
    decision = check_revision(expected_version=4, current_version=4)
    assert decision.status == "apply"


def test_stale_caller_conflicts() -> None:
    decision = check_revision(expected_version=3, current_version=5)
    assert decision.status == "conflict"
    assert decision.current_version == 5
