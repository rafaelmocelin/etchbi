"""Rebuild a proof run's visuals from their stored rows with the current builder.

A proof run keeps, per item, the chart requests the model made (in
``records.jsonl``) and the rows each visual's query returned
(``blocks/<item>.json``). The widget spec in a blocks file is whatever the
builder wrote when the run was made. ``redraw_run`` writes a copy of the run
whose blocks carry the specs the *current* ``widget_from_result`` builds from
those same requests and rows, so a renderer or builder change can be captured
side by side with the original without a model call or a database (AV-5).

Visuals are matched by item and id. A visual whose query failed (no rows, an
``error``) is carried over unchanged: nothing was drawn then and nothing is
now. Only the output directory is written.

Pure apart from the explicit file reads and writes.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from backend.shared.jsonable import json_safe
from backend.widgets.from_result import widget_from_result

__all__ = ["RedrawFailure", "RedrawReport", "redraw_run"]

#: Files copied as they are: the capture needs the manifest, the run says what
#: the run was, and the records keep the chart requests the blocks were drawn from.
_COPIED = ("manifest.json", "run.json", "records.jsonl")


@dataclass(frozen=True)
class RedrawFailure:
    item: str
    visual: str
    error: str


@dataclass
class RedrawReport:
    items: int = 0
    visuals: int = 0
    rebuilt: int = 0
    #: Carried over untouched because their query had failed (nothing to draw).
    skipped: int = 0
    failures: list[RedrawFailure] = field(default_factory=list)


def redraw_run(run_dir: Path, out_dir: Path) -> RedrawReport:
    """Write ``out_dir``: ``run_dir``'s blocks, redrawn, plus what capture needs."""
    blocks_dir = run_dir / "blocks"
    if not blocks_dir.is_dir():
        raise FileNotFoundError(f"{run_dir} has no blocks/ directory to redraw.")
    if out_dir.resolve() == run_dir.resolve():
        raise ValueError("--out must be a different directory from --run.")

    requests = _chart_requests(run_dir / "records.jsonl")
    out_blocks = out_dir / "blocks"
    out_blocks.mkdir(parents=True, exist_ok=True)
    for name in _COPIED:
        if (run_dir / name).is_file():
            shutil.copyfile(run_dir / name, out_dir / name)

    report = RedrawReport()
    for path in sorted(blocks_dir.glob("*.json")):
        item = path.stem
        payload = json.loads(path.read_text(encoding="utf-8"))
        report.items += 1
        visuals: list[dict[str, Any]] = []
        for visual in payload.get("visuals") or []:
            report.visuals += 1
            visuals.append(_redraw_visual(item, visual, requests, report))
        (out_blocks / path.name).write_text(
            json.dumps({**payload, "visuals": visuals}, indent=2), encoding="utf-8"
        )
    return report


def _redraw_visual(
    item: str,
    visual: dict[str, Any],
    requests: dict[tuple[str, str], dict[str, Any] | None],
    report: RedrawReport,
) -> dict[str, Any]:
    visual_id = str(visual.get("id"))
    rows = visual.get("rows") or []
    if visual.get("error") or not rows:
        report.skipped += 1
        return visual
    if (item, visual_id) not in requests:
        report.failures.append(
            RedrawFailure(item, visual_id, "No chart request recorded for this visual.")
        )
        return visual
    try:
        chart = requests[(item, visual_id)]
        spec = widget_from_result(rows, chart, visual.get("title"))
    except Exception as exc:  # noqa: BLE001 - one visual never stops the run
        report.failures.append(RedrawFailure(item, visual_id, repr(exc)))
        return visual
    if spec is None:
        report.failures.append(
            RedrawFailure(item, visual_id, "The builder drew nothing from these rows.")
        )
        return visual
    report.rebuilt += 1
    return {**visual, "spec": json_safe(spec)}


def _chart_requests(records_path: Path) -> dict[tuple[str, str], dict[str, Any] | None]:
    """The chart request of each direct-model visual, by (item, visual id)."""
    requests: dict[tuple[str, str], dict[str, Any] | None] = {}
    if not records_path.is_file():
        return requests
    for line in records_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        observation = json.loads(line).get("observation") or {}
        if observation.get("arm") != "control":
            continue
        for visual in observation.get("visuals") or []:
            if not isinstance(visual, dict) or "id" not in visual:
                continue
            chart = visual.get("chart")
            requests[(str(observation.get("scenario_id")), str(visual["id"]))] = (
                chart if isinstance(chart, dict) else None
            )
    return requests
