"""Blind pairing, the reviewer's verdicts, and the unblinded summary.

Each proof item is shown as two captures labelled only A and B. Which setup is A
is drawn once per run from a seeded generator and saved as `pairs.json`; it is
never re-drawn, so a review can stop and resume. Verdicts and the 10-second
takeaway test are validated here and stored per item; `summarize` maps A and B
back to EtchBI and the direct model only when the run is reported.

Spike 2 (does the direct model's HTML render reliably?) is decided from two
facts: whether its visual drew without script errors (the capture's
`capture.json`) and whether it showed its numbers (the reviewer's check).

Pure: no I/O. Times are passed in.
"""

from __future__ import annotations

import random
from collections.abc import Iterable, Mapping
from typing import Any

__all__ = [
    "SETUPS",
    "SPIKE2_MIN_GOOD",
    "VerdictError",
    "apply_sol_check",
    "apply_takeaway",
    "apply_verdict",
    "make_pairs",
    "spike2_outcome",
    "summarize",
    "unblind",
]

SETUPS = ("etchbi", "sol")
VERDICTS = ("A", "B", "equal")
#: Spike 2's rule: keep free-form HTML if at least this many of the ten
#: questions' visuals draw cleanly and show their numbers. It decides only on
#: a run of all ten questions.
SPIKE2_MIN_GOOD = 8
SPIKE2_QUESTIONS = 10
REASON_MAX = 500
TAKEAWAY_MAX = 1000
READER_MAX = 100
SECONDS_MAX = 600

_LABELS = {"etchbi": "EtchBI", "sol": "Direct Sol"}


class VerdictError(ValueError):
    """A verdict or takeaway the review page sent that cannot be recorded."""


def make_pairs(item_ids: Iterable[str], *, seed: int) -> dict[str, Any]:
    """A random A/B order per item, reproducible from `seed`."""
    generator = random.Random(seed)
    items: dict[str, dict[str, str]] = {}
    for item_id in sorted(item_ids):
        first, second = generator.sample(SETUPS, 2)
        items[item_id] = {"A": first, "B": second}
    return {"seed": seed, "items": items}


def apply_verdict(
    verdicts: Mapping[str, Any],
    payload: Mapping[str, Any],
    *,
    pairs: Mapping[str, Any],
    now: str,
) -> dict[str, Any]:
    """`verdicts` with the reviewer's verdict on one item recorded."""
    item = payload.get("item")
    if not isinstance(item, str) or item not in pairs.get("items", {}):
        raise VerdictError("Unknown item.")
    verdict = payload.get("verdict")
    if verdict not in VERDICTS:
        raise VerdictError("The verdict must be A, B or equal.")
    reason = payload.get("reason")
    if not isinstance(reason, str) or not reason.strip():
        raise VerdictError("Give a one-line reason.")
    if len(reason) > REASON_MAX:
        raise VerdictError(f"Keep the reason under {REASON_MAX} characters.")
    shows_numbers = payload.get("sol_visual_shows_numbers")
    if shows_numbers is not None and not isinstance(shows_numbers, bool):
        raise VerdictError("sol_visual_shows_numbers must be true, false or absent.")
    return {
        **verdicts,
        item: {
            "verdict": verdict,
            "reason": reason.strip(),
            "sol_visual_shows_numbers": shows_numbers,
            "at": now,
        },
    }


def apply_sol_check(
    verdicts: Mapping[str, Any], payload: Mapping[str, Any]
) -> dict[str, Any]:
    """`verdicts` with whether the direct model's visual showed its numbers.

    Asked only after the item's verdict is saved: answering it means knowing
    which side was the direct model, so it must not come before the verdict.
    """
    item = payload.get("item")
    if not isinstance(item, str) or item not in verdicts:
        raise VerdictError("Save the verdict before checking the visual.")
    shows_numbers = payload.get("sol_visual_shows_numbers")
    if not isinstance(shows_numbers, bool):
        raise VerdictError("sol_visual_shows_numbers must be true or false.")
    return {
        **verdicts,
        item: {**verdicts[item], "sol_visual_shows_numbers": shows_numbers},
    }


def apply_takeaway(
    takeaways: Mapping[str, Any],
    payload: Mapping[str, Any],
    *,
    report_ids: Iterable[str],
    now: str,
) -> dict[str, Any]:
    """`takeaways` with one reader's 10-second test on a report recorded."""
    item = payload.get("item")
    if not isinstance(item, str) or item not in set(report_ids):
        raise VerdictError("The 10-second test is for the reports only.")
    seconds = payload.get("seconds")
    if (
        isinstance(seconds, bool)
        or not isinstance(seconds, int | float)
        or not 0 <= seconds <= SECONDS_MAX
    ):
        raise VerdictError(f"Seconds must be between 0 and {SECONDS_MAX}.")
    takeaway = payload.get("takeaway")
    if not isinstance(takeaway, str) or not takeaway.strip():
        raise VerdictError("Write the takeaway the reader gave.")
    if len(takeaway) > TAKEAWAY_MAX:
        raise VerdictError(f"Keep the takeaway under {TAKEAWAY_MAX} characters.")
    reader = payload.get("reader")
    if not isinstance(reader, str) or not reader.strip() or len(reader) > READER_MAX:
        raise VerdictError("Name the reader.")
    return {
        **takeaways,
        item: {
            "seconds": round(float(seconds), 1),
            "takeaway": takeaway.strip(),
            "reader": reader.strip(),
            "at": now,
        },
    }


def unblind(verdict: str, order: Mapping[str, str]) -> str:
    """`"etchbi"`, `"sol"` or `"equal"`: the setup the reviewer preferred."""
    if verdict == "equal":
        return "equal"
    return order[verdict]


def spike2_outcome(
    question_ids: Iterable[str],
    capture: Mapping[str, Any],
    verdicts: Mapping[str, Any],
) -> dict[str, Any]:
    """Spike 2's counts over the questions, and which way its rule decides."""
    ids = sorted(question_ids)
    drew = [item for item in ids if _sol_drew(capture.get(item))]
    shows = [
        item
        for item in ids
        if (verdicts.get(item) or {}).get("sol_visual_shows_numbers") is True
    ]
    good = [item for item in drew if item in shows]
    return {
        "questions": len(ids),
        "drew": len(drew),
        "shows_numbers": len(shows),
        "good": len(good),
        "decided": len(ids) == SPIKE2_QUESTIONS,
        "keep_free_form": len(good) >= SPIKE2_MIN_GOOD,
    }


def summarize(
    *,
    manifest: Mapping[str, Any],
    pairs: Mapping[str, Any],
    verdicts: Mapping[str, Any],
    takeaways: Mapping[str, Any],
    capture: Mapping[str, Any],
    run: Mapping[str, Any],
) -> str:
    """The run's review as Markdown, with A and B mapped back to the setups."""
    items = list(manifest.get("items", []))
    orders = pairs.get("items", {})
    tally = {"etchbi": 0, "equal": 0, "sol": 0}
    lines = [
        f"# Proof-set review: {run.get('label', 'run')}",
        "",
        f"- **Date:** {run.get('date', '?')}",
        f"- **Model:** {run.get('model', '?')} at {run.get('effort', '?')} effort",
        f"- **Harness commit:** `{run.get('harness_commit', '?')}`",
        f"- **Pair seed:** {pairs.get('seed', '?')}",
        "",
        "## Verdicts",
        "",
        "| Item | Preferred | Reason |",
        "|---|---|---|",
    ]
    for item in items:
        item_id = item["id"]
        verdict = verdicts.get(item_id)
        if verdict is None or item_id not in orders:
            lines.append(f"| {item_id} | not reviewed | |")
            continue
        preferred = unblind(verdict["verdict"], orders[item_id])
        tally[preferred] += 1
        label = "Equal" if preferred == "equal" else f"{_LABELS[preferred]} better"
        lines.append(f"| {item_id} | {label} | {_cell(verdict['reason'])} |")
    reviewed = sum(tally.values())
    lines += [
        "",
        f"**{reviewed} of {len(items)} reviewed:** EtchBI better {tally['etchbi']}, "
        f"equal {tally['equal']}, direct Sol better {tally['sol']}.",
        "",
        "## The 10-second test",
        "",
    ]
    report_ids = [item["id"] for item in items if item.get("kind") == "report"]
    if not report_ids:
        lines.append("No reports in this run.")
    for item_id in report_ids:
        result = takeaways.get(item_id)
        if result is None:
            lines.append(f"- **{item_id}:** not tested.")
        else:
            lines.append(
                f"- **{item_id}:** {result['seconds']} s, {result['reader']}: "
                f"“{result['takeaway']}”"
            )
    question_ids = [item["id"] for item in items if item.get("kind") == "question"]
    outcome = spike2_outcome(question_ids, capture, verdicts)
    if not outcome["decided"]:
        decision = f"not decided: the rule needs all {SPIKE2_QUESTIONS} questions"
    elif outcome["keep_free_form"]:
        decision = "keep free-form HTML"
    else:
        decision = "switch direct Sol to a fixed Chart.js template"
    lines += [
        "",
        "## Spike 2: does direct Sol's HTML render reliably?",
        "",
        f"- Drew without script errors: {outcome['drew']} of {outcome['questions']}",
        f"- Showed its numbers (reviewer): {outcome['shows_numbers']} of "
        f"{outcome['questions']}",
        f"- Both: {outcome['good']} of {outcome['questions']} "
        f"(the rule needs {SPIKE2_MIN_GOOD})",
        f"- **Decision: {decision}.**",
        "",
        "## Capture problems",
        "",
    ]
    problems = _capture_problems(items, capture)
    lines += problems or ["None."]
    return "\n".join(lines) + "\n"


def _sol_drew(entry: object) -> bool:
    if not isinstance(entry, Mapping):
        return False
    sol = entry.get("sol")
    return (
        isinstance(sol, Mapping)
        and sol.get("visual_drawn") is True
        and not sol.get("script_errors")
    )


def _capture_problems(
    items: Iterable[Mapping[str, Any]], capture: Mapping[str, Any]
) -> list[str]:
    problems: list[str] = []
    for item in items:
        entry = capture.get(item["id"])
        if not isinstance(entry, Mapping):
            problems.append(f"- **{item['id']}:** not captured.")
            continue
        for setup in SETUPS:
            side = entry.get(setup)
            if not isinstance(side, Mapping) or not side.get("captured"):
                error = side.get("error") if isinstance(side, Mapping) else None
                problems.append(
                    f"- **{item['id']}**, {_LABELS[setup]}: {error or 'no screenshot'}."
                )
        sol = entry.get("sol")
        if isinstance(sol, Mapping) and sol.get("script_errors"):
            problems.append(
                f"- **{item['id']}**, Direct Sol script errors: "
                f"{_cell('; '.join(map(str, sol['script_errors'])))}"
            )
    return problems


def _cell(text: str) -> str:
    return " ".join(text.split()).replace("|", "\\|")
