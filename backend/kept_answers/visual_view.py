"""One visual of an answer, seen as a turn of its own (AV-3).

An answer holds several visuals (`conversation_turns.visuals`), each drawn from
its own query. Eligibility, Pin creation and Add to report all describe "one
query, one widget", so rather than teach each of them about visuals this module
hands them a turn that holds exactly one: the *view* of a visual. The per-visual
Keep decision is `evaluate_keep_eligibility` on that view, which makes it the
same decision `POST …/keep` re-runs.

Pure: no I/O.
"""

from __future__ import annotations

from dataclasses import replace

from pydantic import BaseModel

from backend.agents.answer_loop import ANSWER_VISUAL_ID
from backend.kept_answers.eligibility import KeepEligibility, evaluate_keep_eligibility
from backend.storage.conversations import StoredConversationTurn
from backend.widgets.placements import placed_ids, split_placements, strip_placements

NOTHING_TO_KEEP_REASON = "This chart has nothing to keep."
NO_QUERY_REASON = "This chart has no query to keep."

__all__ = [
    "AnswerVisualSelection",
    "select_answer_visuals",
    "VisualKeepDecision",
    "visual_keep_payload",
    "NOTHING_TO_KEEP_REASON",
    "NO_QUERY_REASON",
    "visual_keep_decision",
    "visual_keep_decisions",
    "visual_view",
]


class AnswerVisualSelection(BaseModel):
    """A placed visual in reading order with its source identifiers."""

    visual_id: str
    title: str
    query_id: str | None = None
    decision: VisualKeepDecision


def select_answer_visuals(turn: StoredConversationTurn) -> list[AnswerVisualSelection]:
    """Select unique placed visuals in narrative order, excluding unplaced specs.

    Legacy turns retain the synthetic answer visual. Broken placement references
    are errors rather than an apparently successful partial Keep.
    """
    if not turn.visuals:
        decision = visual_keep_decision(turn, ANSWER_VISUAL_ID)
        return [AnswerVisualSelection(
            visual_id=ANSWER_VISUAL_ID,
            title="Kept Answer",
            decision=VisualKeepDecision(
                eligible=bool(decision and decision.eligible),
                reason=decision.reason if decision else NOTHING_TO_KEEP_REASON,
            ),
        )]
    placed = placed_ids(turn.content or "")
    if len(placed) != len(set(placed)):
        raise ValueError("Answer contains a duplicate visual placement.")
    visual_ids = [str(v.get("id")) for v in turn.visuals if v.get("id")]
    if len(visual_ids) != len(set(visual_ids)):
        raise ValueError("Answer contains duplicate visual ids.")
    known = {str(v.get("id")): v for v in turn.visuals if v.get("id")}
    unknown = [key for key in placed if key not in known]
    if unknown:
        raise ValueError("Answer placement refers to an unknown visual.")
    result = []
    for key in placed:
        visual = known[key]
        decision = visual_keep_decision(turn, key)
        raw_query_id = visual.get("query_id")
        result.append(AnswerVisualSelection(
            visual_id=key,
            title=str(visual.get("title") or "Kept Answer"),
            query_id=raw_query_id if isinstance(raw_query_id, str) else None,
            decision=VisualKeepDecision(
                eligible=bool(decision and decision.eligible),
                reason=decision.reason if decision else NOTHING_TO_KEEP_REASON,
            ),
        ))
    return result


class VisualKeepDecision(BaseModel):
    """A visual's Keep decision as the API and the `done` event carry it."""

    eligible: bool
    reason: str | None = None


def visual_view(
    turn: StoredConversationTurn, visual_id: str | None
) -> StoredConversationTurn | None:
    """`turn` narrowed to one visual, or `None` when that visual is not in it.

    The view's `widget_spec` is the visual's spec, exactly one of its `sql_runs`
    is `designated` (the visual's own run), and its `content` is the prose that
    visual carries. The stored turn and its run dicts are never mutated.
    """
    wanted = visual_id or ANSWER_VISUAL_ID
    content = turn.content or ""
    if not turn.visuals:
        if wanted != ANSWER_VISUAL_ID:
            return None
        return replace(turn, content=strip_placements(content))

    visual = next((v for v in turn.visuals if v.get("id") == wanted), None)
    if visual is None:
        return None
    query_id = visual.get("query_id")
    runs = [
        {
            **run,
            "designated": query_id is not None and run.get("query_id") == query_id,
        }
        for run in turn.sql_runs
    ]
    spec = visual.get("widget_spec")
    return replace(
        turn,
        widget_spec=spec if isinstance(spec, dict) else None,
        sql_runs=runs,
        content=_visual_prose(content, wanted),
    )


def visual_keep_decision(
    turn: StoredConversationTurn, visual_id: str | None
) -> KeepEligibility | None:
    """Whether one visual may be kept; `None` when the turn has no such visual."""
    view = visual_view(turn, visual_id)
    if view is None:
        return None
    if turn.visuals:
        if view.widget_spec is None:
            return KeepEligibility(eligible=False, reason=NOTHING_TO_KEEP_REASON)
        if not any(run.get("designated") is True for run in view.sql_runs):
            return KeepEligibility(eligible=False, reason=NO_QUERY_REASON)
    return evaluate_keep_eligibility(view)


def visual_keep_decisions(turn: StoredConversationTurn) -> dict[str, KeepEligibility]:
    """One Keep decision per visual id; a turn without visuals has just `answer`."""
    ids = [str(v.get("id")) for v in turn.visuals] if turn.visuals else []
    if not ids:
        ids = [ANSWER_VISUAL_ID]
    decisions: dict[str, KeepEligibility] = {}
    for visual_id in ids:
        decision = visual_keep_decision(turn, visual_id)
        if decision is not None:
            decisions[visual_id] = decision
    return decisions


def visual_keep_payload(
    turn: StoredConversationTurn,
) -> dict[str, VisualKeepDecision]:
    """`visual_keep_decisions` in wire form (the reason only when ineligible)."""
    return {
        visual_id: VisualKeepDecision(
            eligible=decision.eligible,
            reason=None if decision.eligible else decision.reason,
        )
        for visual_id, decision in visual_keep_decisions(turn).items()
    }


def _visual_prose(content: str, visual_id: str) -> str:
    """The answer visual carries the whole text; any other, the text before it."""
    whole = strip_placements(content)
    if visual_id == ANSWER_VISUAL_ID:
        return whole
    parts = split_placements(content)
    for index, (kind, value) in enumerate(parts):
        if kind == "visual" and value == visual_id:
            if index > 0 and parts[index - 1][0] == "md":
                return parts[index - 1][1]
            return whole
    return whole
