from __future__ import annotations

from collections import defaultdict
from datetime import date
from pathlib import Path

import pytest

from backend.evaluation.arms.references import load_scenarios_from_dir
from backend.evaluation.arms.schema import ArmScenario
from backend.evaluation.model_check.ids import (
    MODEL_CHECK_CONNECTION_ID,
    MODEL_CHECK_DATASET_ID,
    MODEL_CHECK_SCHEMA,
    MODEL_CHECK_WORKSPACE_ID,
)
from backend.evaluation.model_check.scenarios import prepare_wordings

SCENARIOS_ROOT = Path(__file__).resolve().parents[1] / "scenarios"
SCENARIOS_DIR = SCENARIOS_ROOT / "daily_kpis_wordings"
EXISTING_DIR = SCENARIOS_ROOT / "daily_kpis"
DEFINITION_WORDS = [
    "cpa",
    "adj",
    "is_manual",
    "manual",
    "ga4",
    "tracker",
    "import",
    "weekly",
    "sum(",
    "/",
]


def _load() -> list[ArmScenario]:
    scenarios, _ = load_scenarios_from_dir(SCENARIOS_DIR)
    return scenarios


def test_fixture_copies_change_only_ids_and_table_locations(tmp_path: Path) -> None:
    copies = tmp_path / "wordings"
    prepare_wordings(copies)
    with pytest.raises(FileExistsError):
        prepare_wordings(copies)

    scenarios, _ = load_scenarios_from_dir(copies)
    assert len(scenarios) == 24
    for original, actual in zip(_load(), scenarios, strict=True):
        original.dataset.workspace_id = str(MODEL_CHECK_WORKSPACE_ID)
        original.dataset.connection_id = str(MODEL_CHECK_CONNECTION_ID)
        original.dataset.dataset_id = str(MODEL_CHECK_DATASET_ID)
        assert original.table is not None
        original.table.schema_name = MODEL_CHECK_SCHEMA
        for ref in original.accepted_references:
            ref.reference_sql = ref.reference_sql.replace(
                'public."gold.daily_kpis"', f'"{MODEL_CHECK_SCHEMA}"."gold.daily_kpis"'
            )
        assert actual == original


def _by_family() -> dict[str, list[ArmScenario]]:
    grouped: dict[str, list[ArmScenario]] = defaultdict(list)
    for scenario in _load():
        assert scenario.family is not None
        grouped[scenario.family].append(scenario)
    return grouped


def test_twenty_four_scenarios_in_eight_families_of_three() -> None:
    scenarios = _load()
    assert len(scenarios) == 24

    grouped = _by_family()
    assert len(grouped) == 8
    for family, members in grouped.items():
        assert len(members) == 3, family
        ids = sorted(member.scenario_id for member in members)
        assert ids == [f"w-{family}-a", f"w-{family}-b", f"w-{family}-c"]


def test_family_members_share_references_and_checklist() -> None:
    for family, members in _by_family().items():
        first = members[0]
        for member in members:
            assert [ref.model_dump() for ref in member.accepted_references] == [
                ref.model_dump() for ref in first.accepted_references
            ], family
            assert [item.model_dump() for item in member.checklist] == [
                item.model_dump() for item in first.checklist
            ], family
        for ref in first.accepted_references:
            assert ref.rows, family


def test_prompts_do_not_state_a_definition() -> None:
    for scenario in _load():
        prompt = (scenario.prompt or "").lower()
        for word in DEFINITION_WORDS:
            assert word not in prompt, (scenario.scenario_id, word)


def test_every_scenario_has_family_and_august_period() -> None:
    for scenario in _load():
        assert scenario.family
        assert scenario.period is not None
        assert scenario.period.start == date(2026, 8, 1)
        assert scenario.period.end == date(2026, 9, 1)


def test_existing_scenario_without_family_round_trips_without_key() -> None:
    path = EXISTING_DIR / "s2d-by-squad-aug.v1.json"
    scenario = ArmScenario.model_validate_json(path.read_text(encoding="utf-8"))
    assert scenario.family is None

    dumped = scenario.to_json_dict()
    assert "family" not in dumped
