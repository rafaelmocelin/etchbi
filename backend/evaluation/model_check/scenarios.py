"""
The model-check ladder, and the daily_kpis scenarios re-pointed at the built-in table.

The scenario files name the customer Dataset. `load_model_check_scenarios` loads the
same case files and returns copies whose dataset block names the model-check workspace,
Dataset and Connection, and whose table location names the built-in schema. Nothing else
changes, and the JSON files are never edited. The reference rows stay as they are:
scoring compares against them, and the built-in table reproduces them (see tests).
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from backend.evaluation.arms.schema import ArmScenario, DatasetTable, ScenarioDataset
from backend.evaluation.model_check.data import TABLE
from backend.evaluation.model_check.ids import (
    MODEL_CHECK_CONNECTION_ID,
    MODEL_CHECK_DATASET_ID,
    MODEL_CHECK_SCHEMA,
    MODEL_CHECK_WORKSPACE_ID,
)

SCENARIO_DIR = Path(__file__).resolve().parents[1] / "scenarios" / "daily_kpis"

#: The screen's ladder, easiest first: (case, time limit in seconds). Questions get
#: 120 seconds and Reports 300; tests check the order and limits against the scenarios.
LADDER: list[tuple[str, int]] = [
    ("s2d-by-squad-aug-overall", 120),
    ("weekly-revenue-aug-total", 120),
    ("top10-sites-aug-revenue", 120),
    ("c2d-by-region-ex-brazil", 120),
    ("squad-share-of-signups-aug", 120),
    ("report-comparison-filtered-squads", 300),
    ("report-edit-weekly-and-drop", 300),
    ("add-to-report-then-july", 300),
]
LADDER_CASES: tuple[str, ...] = tuple(case for case, _ in LADDER)
TIME_LIMITS: dict[str, int] = dict(LADDER)


def scenario_path(case: str) -> Path:
    return SCENARIO_DIR / f"{case}.v1.json"


def _on_fixture(path: Path) -> ArmScenario:
    scenario = ArmScenario.model_validate_json(path.read_bytes())
    scenario.dataset = ScenarioDataset(
        workspace_id=str(MODEL_CHECK_WORKSPACE_ID),
        dataset_id=str(MODEL_CHECK_DATASET_ID),
        connection_id=str(MODEL_CHECK_CONNECTION_ID),
    )
    scenario.table = DatasetTable(schema_name=MODEL_CHECK_SCHEMA, table_name=TABLE)
    return scenario


def load_model_check_scenarios(
    cases: Sequence[str] = LADDER_CASES,
) -> list[ArmScenario]:
    """The named daily_kpis cases, in order, pointed at the model-check data."""
    return [_on_fixture(scenario_path(case)) for case in cases]


def prepare_wordings(output: Path) -> None:
    """Copy the wording benchmark to a fresh directory for control-arm commands."""
    from backend.evaluation.model_check.fixture import rewrite_table_references

    files = sorted((SCENARIO_DIR.parent / "daily_kpis_wordings").glob("*.json"))
    if len(files) != 24:
        raise ValueError(f"Expected 24 wording cases, found {len(files)}")
    copies = {}
    for path in files:
        case = _on_fixture(path)
        for ref in case.accepted_references:
            ref.reference_sql, count = rewrite_table_references(ref.reference_sql)
            if not count:
                raise ValueError(f"Missing daily_kpis reference in {path.name}")
        copies[path.name] = case.model_dump_json(indent=2, exclude_unset=True)
    output.mkdir()
    for name, contents in copies.items():
        (output / name).write_text(contents + "\n", encoding="utf-8")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=prepare_wordings.__doc__)
    parser.add_argument("output", type=Path)
    prepare_wordings(parser.parse_args().output)
