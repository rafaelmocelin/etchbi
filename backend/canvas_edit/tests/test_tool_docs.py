"""Open-report docs steer the model to answer, edit with `edit_report`, or rebuild."""

from backend.canvas_edit.tools import (
    CANVAS_EDIT_TOOL_NAMES,
    MEMORY_TOOL_DOCS,
    MEMORY_TOOL_NAMES,
    REPORT_OPEN_DOCS,
    UNDO_TOOL_SPEC,
    role_docs_for_offered_tools,
)


def test_open_report_docs_name_the_three_requests_and_their_tools() -> None:
    """A question is submit_answer, a change is edit_report, a rebuild submit_report."""
    for tool in (
        "submit_answer",
        "edit_report",
        "submit_report",
        "undo_last_operation",
    ):
        assert tool in REPORT_OPEN_DOCS
    assert "answer the question" in REPORT_OPEN_DOCS
    for removed in ("propose_report", "add_tile", "edit_tile", "emit_prose", "retitle"):
        assert removed not in REPORT_OPEN_DOCS


def test_the_model_keeps_only_undo_of_the_canvas_tools() -> None:
    """Moving, renaming and filters are the canvas's; `edit_report` and undo remain."""
    assert CANVAS_EDIT_TOOL_NAMES == {"undo_last_operation"}
    assert UNDO_TOOL_SPEC["toolSpec"]["name"] == "undo_last_operation"
    assert not {
        "retitle",
        "remove_tile",
        "swap_widget",
        "add_heading",
        "upsert_filter_control",
        "remove_filter_control",
        "save_control_default",
        "propose_report",
        "add_tile",
        "edit_tile",
    } & (CANVAS_EDIT_TOOL_NAMES | MEMORY_TOOL_NAMES)


def test_memory_docs_come_before_report_docs_when_both_are_offered() -> None:
    docs = role_docs_for_offered_tools(MEMORY_TOOL_NAMES | CANVAS_EDIT_TOOL_NAMES)

    assert docs.index(MEMORY_TOOL_DOCS.strip()) < docs.index(REPORT_OPEN_DOCS.strip())
    assert "not a question" in docs


def test_memory_docs_alone_do_not_mention_an_open_report() -> None:
    docs = role_docs_for_offered_tools(MEMORY_TOOL_NAMES)

    assert "not a question" in docs
    assert "## A report is open" not in docs
