"""What the capture step needs for each proof item, built from the run's records.

A proof run leaves one record per setup per item in `records.jsonl`: EtchBI's
(`arm == "etchbi"`, with the conversation it drove) and the direct model's
(`arm == "control"` on a presentation version such as `present-v1`, with its markdown
and HTML visual). The manifest pairs them per item for the browser capture, and
`write_sol_pages` writes each direct answer as the page it is judged in.

A missing record or conversation is recorded on its item, never dropped: the
capture and the review show every item, failures included.

Pure apart from the explicit `out_dir` writes.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from backend.evaluation.arms.control_arm import PRESENT_BASES
from backend.evaluation.arms.schema import ArmObservation, ArmRunRecord, ArmScenario
from backend.evaluation.proof.sol_page import compose_sol_page

__all__ = [
    "MANIFEST_VERSION",
    "blocks_path",
    "build_manifest",
    "sol_page_path",
    "write_sol_pages",
]

MANIFEST_VERSION = 1


def sol_page_path(item_id: str) -> str:
    """The direct answer's page, relative to the run directory."""
    return f"sol/{item_id}.html"


def blocks_path(item_id: str) -> str:
    """An EtchBI-drawn answer's text and widgets, relative to the run directory."""
    return f"blocks/{item_id}.json"


def _is_blocks(observation: ArmObservation) -> bool:
    """The visuals are EtchBI chart requests drawn by the widget builder."""
    return bool(observation.visuals) and all(
        "spec" in visual for visual in observation.visuals or []
    )


def build_manifest(
    records: Iterable[ArmRunRecord],
    scenarios: Mapping[str, ArmScenario],
    *,
    dataset_id: str,
) -> dict[str, Any]:
    """One entry per proof item, sorted by id."""
    etchbi, sol = _by_setup(records)
    items = []
    for item_id in sorted(scenarios):
        scenario = scenarios[item_id]
        items.append(
            {
                "id": item_id,
                "kind": scenario.kind,
                "question": scenario.final_prompt,
                "turns": len(scenario.all_turns),
                "etchbi": _etchbi_entry(etchbi.get(item_id), dataset_id),
                "sol": _sol_entry(item_id, sol.get(item_id)),
            }
        )
    return {"version": MANIFEST_VERSION, "items": items}


def write_sol_pages(records: Iterable[ArmRunRecord], out_dir: Path) -> list[Path]:
    """Write each direct answer's page under `out_dir/sol/`.

    An answer whose visuals EtchBI drew (`present-answer-v3-blocks`) is written
    as `blocks/<id>.json` instead, for the app's renderers to draw.
    """
    _etchbi, sol = _by_setup(records)
    written: list[Path] = []
    for item_id, observation in sorted(sol.items()):
        if _is_blocks(observation):
            path = out_dir / blocks_path(item_id)
            path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "markdown": observation.answer_text or "",
                "visuals": [
                    {
                        "id": visual.get("id"),
                        "title": visual.get("title"),
                        "spec": visual.get("spec"),
                        "rows": visual.get("rows") or [],
                        "error": visual.get("error"),
                    }
                    for visual in observation.visuals or []
                ],
            }
            path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            written.append(path)
            continue
        path = out_dir / sol_page_path(item_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            compose_sol_page(
                observation.answer_text,
                observation.visual_html,
                observation.visuals,
            ),
            encoding="utf-8",
        )
        written.append(path)
    return written


def _by_setup(
    records: Iterable[ArmRunRecord],
) -> tuple[dict[str, ArmObservation], dict[str, ArmObservation]]:
    etchbi: dict[str, ArmObservation] = {}
    sol: dict[str, ArmObservation] = {}
    for record in records:
        observation = record.observation
        if observation.arm == "etchbi":
            etchbi[observation.scenario_id] = observation
        elif (
            observation.arm == "control"
            and observation.instructions_version in PRESENT_BASES
        ):
            sol[observation.scenario_id] = observation
    return etchbi, sol


def _etchbi_entry(
    observation: ArmObservation | None, dataset_id: str
) -> dict[str, Any]:
    if observation is None:
        return {"path": None, "completed": False, "error": "No EtchBI record."}
    conversation_id = observation.conversation_id
    return {
        "conversation_id": conversation_id,
        "path": (
            f"/datasets/{dataset_id}/conversations/{conversation_id}"
            if conversation_id
            else None
        ),
        "completed": observation.completed,
        "error": observation.error
        or (None if conversation_id else "The run recorded no conversation."),
    }


def _sol_entry(item_id: str, observation: ArmObservation | None) -> dict[str, Any]:
    if observation is None:
        return {
            "page": None,
            "completed": False,
            "has_visual": False,
            "error": "No direct-model record.",
        }
    if _is_blocks(observation):
        return {
            "page": None,
            "blocks": blocks_path(item_id),
            "completed": observation.completed,
            "has_visual": True,
            "error": observation.error,
        }
    return {
        "page": sol_page_path(item_id),
        "completed": observation.completed,
        "has_visual": bool(
            (observation.visual_html and observation.visual_html.strip())
            or observation.visuals
        ),
        "error": observation.error,
    }
