"""How many recorded visuals were drawn the way the model asked (AV-4).

The faithful builder draws a chart request as requested, or a table that says
why. This counts it over every visual the harness recorded, using the same pure
classifier the builder's tests use (`widgets.requested.drawn_as_requested`), so
a silent substitution is a number in the run's summary rather than a hope.

A visual is counted when it carries a chart request and a `spec` entry. One
whose query failed (it records an `error`) is left out: nothing was drawn, and
the run already reports the failure.

Pure: no I/O.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from backend.evaluation.arms.schema import ArmRunRecord
from backend.widgets.requested import drawn_as_requested

__all__ = ["DRAWN_KINDS", "drawn_counts", "drawn_section"]

DRAWN_KINDS = ("as_requested", "stated", "silent", "no_request")

_HEADINGS = {
    "as_requested": "As requested",
    "stated": "Stated",
    "silent": "Silent",
    "no_request": "No request",
}


def drawn_counts(records: Iterable[ArmRunRecord]) -> dict[str, dict[str, int]]:
    """Per setup, how many visuals were drawn as requested, stated, silent or neither.

    The setup is `etchbi` for EtchBI's own arm and the instructions version for a
    direct-model run (`present-answer-v3-blocks`).
    """
    counts: dict[str, dict[str, int]] = {}
    for record in records:
        observation = record.observation
        setup = _setup(observation.arm, observation.instructions_version)
        for visual in observation.visuals or []:
            if not _is_countable(visual):
                continue
            spec = visual.get("spec")
            verdict = drawn_as_requested(
                visual.get("chart"), spec if isinstance(spec, Mapping) else None
            )
            row = counts.setdefault(setup, dict.fromkeys(DRAWN_KINDS, 0))
            row[verdict] += 1
    return counts


def drawn_section(counts: Mapping[str, Mapping[str, int]]) -> list[str]:
    """The summary's "Drawn as requested" section, or nothing when no visuals."""
    if not counts:
        return []
    lines = [
        "",
        "## Drawn as requested",
        "",
        "| Setup | " + " | ".join(_HEADINGS[kind] for kind in DRAWN_KINDS) + " |",
        "|---|" + "---|" * len(DRAWN_KINDS),
    ]
    for setup in sorted(counts):
        cells = " | ".join(str(counts[setup].get(kind, 0)) for kind in DRAWN_KINDS)
        lines.append(f"| {setup} | {cells} |")
    return lines


def _setup(arm: str, instructions_version: str | None) -> str:
    if arm == "etchbi":
        return "etchbi"
    return instructions_version or arm


def _is_countable(visual: Mapping[str, Any]) -> bool:
    return (
        isinstance(visual.get("chart"), Mapping)
        and "spec" in visual
        and not visual.get("error")
    )
