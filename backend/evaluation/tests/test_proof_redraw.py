from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from backend.cli import cli
from backend.evaluation.proof.redraw import redraw_run

ROWS = [{"revenue": 4942150.43, "july_revenue": 3828691.37}]
OLD_SPEC = {
    "widget": "single_number",
    "version": 1,
    "eyebrow": "Metric",
    "label": "Revenue",
    "value": "$4,942,150.43",
    "value_key": "revenue",
    "format": "currency",
    "comparison": {
        "direction": "up",
        "delta": "+29.1%",
        "label": "vs previous",
        "baseline_key": "july_revenue",
    },
}


def _record(item: str, visuals: list[dict[str, object]], arm: str = "control") -> str:
    return json.dumps(
        {"observation": {"arm": arm, "scenario_id": item, "visuals": visuals}}
    )


def _run_dir(tmp_path: Path, *, chart: dict[str, object] | None) -> Path:
    run = tmp_path / "run"
    (run / "blocks").mkdir(parents=True)
    (run / "manifest.json").write_text('{"version": 1, "items": []}')
    (run / "run.json").write_text('{"label": "run"}')
    records = [
        _record(
            "q01",
            [{"id": "answer", "chart": chart}, {"id": "broken", "chart": None}],
        ),
        # EtchBI's own arm is not drawn from blocks; its requests are not used.
        _record("q01", [{"id": "answer", "chart": {"type": "table"}}], arm="etchbi"),
    ]
    (run / "records.jsonl").write_text("\n".join(records) + "\n")
    (run / "blocks" / "q01.json").write_text(
        json.dumps(
            {
                "markdown": "Revenue was up.\n\n[[visual:answer]]",
                "visuals": [
                    {
                        "id": "answer",
                        "title": "Revenue",
                        "spec": OLD_SPEC,
                        "rows": ROWS,
                        "error": None,
                    },
                    {
                        "id": "broken",
                        "title": "Broken",
                        "spec": None,
                        "rows": [],
                        "error": "boom",
                    },
                ],
            }
        )
    )
    return run


def test_redraw_rebuilds_each_visual_with_the_current_builder(tmp_path: Path) -> None:
    run = _run_dir(
        tmp_path,
        chart={
            "type": "number",
            "y": ["revenue"],
            "compare": "july_revenue",
            "compare_label": "July",
        },
    )
    out = tmp_path / "out"

    report = redraw_run(run, out)

    assert (report.items, report.visuals, report.rebuilt, report.skipped) == (
        1,
        2,
        1,
        1,
    )
    assert report.failures == []
    blocks = json.loads((out / "blocks" / "q01.json").read_text())
    answer, broken = blocks["visuals"]
    assert answer["spec"]["comparison"]["label"] == "July"
    assert answer["rows"] == ROWS
    assert blocks["markdown"].startswith("Revenue was up.")
    assert broken["error"] == "boom"
    for name in ("manifest.json", "run.json", "records.jsonl"):
        assert (out / name).is_file()
    # The source run is untouched.
    original = json.loads((run / "blocks" / "q01.json").read_text())
    assert original["visuals"][0]["spec"]["comparison"]["label"] == "vs previous"


def test_a_visual_with_no_recorded_request_is_a_failure_and_kept(
    tmp_path: Path,
) -> None:
    run = _run_dir(tmp_path, chart={"type": "number", "y": ["revenue"]})
    (run / "records.jsonl").write_text(_record("q01", []) + "\n")

    report = redraw_run(run, tmp_path / "out")

    assert [(f.item, f.visual) for f in report.failures] == [("q01", "answer")]
    kept = json.loads((tmp_path / "out" / "blocks" / "q01.json").read_text())
    assert kept["visuals"][0]["spec"] == OLD_SPEC


def test_redraw_refuses_to_overwrite_the_run(tmp_path: Path) -> None:
    run = _run_dir(tmp_path, chart=None)
    with pytest.raises(ValueError):
        redraw_run(run, run)


def test_cli_prints_the_report_and_exits_zero(tmp_path: Path) -> None:
    run = _run_dir(tmp_path, chart={"type": "number", "y": ["revenue"]})
    result = CliRunner().invoke(
        cli, ["proof", "redraw", "--run", str(run), "--out", str(tmp_path / "out")]
    )
    assert result.exit_code == 0, result.output
    assert "1 of 2 visuals rebuilt" in result.output
