"""Which chat answers may be kept on a report (ADR 0024).

An Answer is the model's. EtchBI does not judge it, so keeping needs no analysis
contract, validation or evidence envelope. It needs what refreshing needs: the
query the model stood behind, with rows, and a widget that can be rebuilt from
that query's result by its binding keys.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from backend.pin_refresh.pin_recipe import select_widget_sql_run
from backend.pin_refresh.shape_validator import PinShapeValidationError

EMPTY_RESULT_REASON = (
    "This answer returned no rows. It can stay in the conversation, "
    "but an empty result cannot become a chart on the canvas."
)


class KeepTurn(Protocol):
    @property
    def role(self) -> str: ...

    @property
    def state(self) -> str: ...

    @property
    def widget_spec(self) -> dict[str, object] | None: ...

    @property
    def semantic_layer_version(self) -> str | None: ...

    @property
    def sql_runs(self) -> list[dict[str, object]]: ...


@dataclass(frozen=True, slots=True)
class KeepEligibility:
    eligible: bool
    reason: str | None = None
    sql: str | None = None
    widget_spec: dict[str, object] | None = None
    empty_result: bool = False


def evaluate_keep_eligibility(turn: KeepTurn) -> KeepEligibility:
    """Whether this assistant turn may become a Kept Answer on the canvas.

    The Keep button consults this; ``POST …/turns/{id}/keep`` re-runs the same
    rebuild checks, so a visible answer is never enabled then refused with
    HTTP 422.
    """
    if turn.role != "assistant":
        return KeepEligibility(
            eligible=False,
            reason="Only a finished answer can be kept.",
        )
    if turn.state != "complete":
        return KeepEligibility(
            eligible=False,
            reason="Wait until this answer finishes before keeping it.",
        )
    if turn.semantic_layer_version is None:
        return KeepEligibility(
            eligible=False,
            reason="This answer is missing its Dataset semantic version.",
        )
    designated = _designated_run(turn.sql_runs)
    if designated is not None and _row_count(designated) == 0:
        return KeepEligibility(
            eligible=False,
            reason=EMPTY_RESULT_REASON,
            empty_result=True,
            sql=_sql(designated),
        )
    if turn.widget_spec is None:
        return KeepEligibility(
            eligible=False,
            reason="This answer has no chart or table to keep.",
        )

    selected = select_widget_sql_run(turn.widget_spec, turn.sql_runs)
    if isinstance(selected, PinShapeValidationError):
        return KeepEligibility(
            eligible=False,
            reason=selected.message,
            empty_result=selected.code == "empty_result",
        )
    sql = _sql(selected.sql_run)
    if not sql:
        return KeepEligibility(
            eligible=False,
            reason="This answer has no query to keep.",
        )
    if _row_count(selected.sql_run) == 0 or not selected.rows:
        return KeepEligibility(
            eligible=False,
            reason=EMPTY_RESULT_REASON,
            empty_result=True,
            sql=sql,
        )
    return KeepEligibility(
        eligible=True,
        sql=sql,
        widget_spec=selected.widget_spec,
    )


def _designated_run(sql_runs: list[dict[str, object]]) -> dict[str, object] | None:
    return next(
        (run for run in reversed(sql_runs) if run.get("designated") is True), None
    )


def _row_count(run: dict[str, object]) -> int | None:
    value = run.get("row_count")
    return value if isinstance(value, int) else None


def _sql(run: dict[str, object]) -> str:
    value = run.get("sql")
    return value.strip() if isinstance(value, str) else ""
