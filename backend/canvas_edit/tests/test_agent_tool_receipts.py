from __future__ import annotations

import uuid

from backend.canvas_edit.agent_tools import _outcome
from backend.canvas_edit.apply import ApplyResult


def test_applied_canvas_tool_preserves_the_exact_operation_id() -> None:
    operation_id = uuid.uuid4()

    outcome = _outcome(
        ApplyResult(
            status="applied",
            operation_id=operation_id,
            summary="Renamed the report.",
            undoable=True,
        )
    )

    assert outcome.operation_id == operation_id
    assert outcome.markdown == "Renamed the report."
    assert outcome.terminal is True


def test_refused_canvas_tool_has_no_operation_id() -> None:
    outcome = _outcome(
        ApplyResult(status="denied", summary="You cannot edit this report.")
    )

    assert outcome.operation_id is None
    assert outcome.result["status"] == "denied"


def test_undo_canvas_tool_does_not_claim_the_undone_operation() -> None:
    operation_id = uuid.uuid4()
    outcome = _outcome(
        ApplyResult(
            status="applied",
            operation_id=operation_id,
            summary="Undid: Renamed the report.",
            undoable=False,
        ),
        tool="undo_last_operation",
    )

    assert outcome.result["status"] == "applied"
    assert outcome.operation_id is None
