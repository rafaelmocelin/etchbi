"""
MP-6a: the ladder, the scenario override that points it at the built-in data, and the
fixture.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.evaluation.arms.schema import ArmScenario
from backend.evaluation.model_check import ids
from backend.evaluation.model_check.fixture import (
    DEFAULT_FIXTURE_PATH,
    ModelCheckFixtureError,
    load_fixture,
    rewrite_table_references,
    validate_fixture,
)
from backend.evaluation.model_check.scenarios import (
    LADDER,
    LADDER_CASES,
    load_model_check_scenarios,
    scenario_path,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
VERIFIED_MODELS = REPO_ROOT / "shared/verified-models.json"

#: Time limits by what the final turn asks for: a question or a Report.
LIMIT_BY_KIND = {"question": 120, "report": 300}


def _scenario(case: str) -> ArmScenario:
    return ArmScenario.model_validate(
        json.loads(scenario_path(case).read_text(encoding="utf-8"))
    )


def test_ladder_is_eight_distinct_daily_kpis_cases() -> None:
    assert len(LADDER) == 8
    assert len(set(LADDER_CASES)) == len(LADDER_CASES)
    for case in LADDER_CASES:
        scenario = _scenario(case)
        assert scenario.scenario_id == case
        # Every case is scored automatically: a model check has no human reviewer.
        assert scenario.human_scored is False


def test_ladder_runs_questions_before_reports_with_their_time_limits() -> None:
    kinds = [_scenario(case).kind for case, _ in LADDER]

    assert kinds == sorted(kinds, key=list(LIMIT_BY_KIND).index)
    assert set(kinds) == set(LIMIT_BY_KIND)
    for (case, limit), kind in zip(LADDER, kinds, strict=True):
        assert limit == LIMIT_BY_KIND[kind], case


def test_ladder_cases_are_in_the_published_verified_benchmark() -> None:
    # The ladder judges a model against the verified model's results, so each
    # case must be one that benchmark ran.
    entries = json.loads(VERIFIED_MODELS.read_text(encoding="utf-8"))
    assert entries
    for entry in entries:
        summary = json.loads(
            (REPO_ROOT / entry["evidence"]).read_text(encoding="utf-8")
        )
        assert set(LADDER_CASES) <= set(summary["scenarios"])


def test_override_changes_only_the_ids_and_the_table_location() -> None:
    overridden = load_model_check_scenarios(LADDER_CASES)

    assert [s.scenario_id for s in overridden] == list(LADDER_CASES)
    for case, scenario in zip(LADDER_CASES, overridden, strict=True):
        original = ArmScenario.model_validate(
            json.loads(scenario_path(case).read_text(encoding="utf-8"))
        )
        assert scenario.dataset.workspace_id == str(ids.MODEL_CHECK_WORKSPACE_ID)
        assert scenario.dataset.dataset_id == str(ids.MODEL_CHECK_DATASET_ID)
        assert scenario.dataset.connection_id == str(ids.MODEL_CHECK_CONNECTION_ID)
        assert scenario.table.schema_name == ids.MODEL_CHECK_SCHEMA
        assert scenario.table.table_name == "gold.daily_kpis"

        before = original.model_dump(exclude={"dataset", "table"})
        after = scenario.model_dump(exclude={"dataset", "table"})
        assert before == after


def test_override_does_not_touch_the_json_files() -> None:
    path = scenario_path("s2d-by-squad-aug-overall")
    before = path.read_bytes()

    load_model_check_scenarios(["s2d-by-squad-aug-overall"])

    assert path.read_bytes() == before
    assert "66666666" not in path.read_text(encoding="utf-8")


def test_override_defaults_to_the_ladder() -> None:
    assert [s.scenario_id for s in load_model_check_scenarios()] == list(LADDER_CASES)


def test_rewrite_points_every_daily_kpis_reference_at_the_schema() -> None:
    value = {
        "a": 'SELECT 1 FROM public."gold.daily_kpis"',
        "b": (
            'SELECT 1 FROM "public"."gold.daily_kpis" x JOIN public."gold.daily_kpis" y'
        ),
        "c": "SELECT 1 FROM public.gold.daily_kpis",
        "d": "SELECT publicity FROM elsewhere",
        "n": 3,
    }

    rewritten, count = rewrite_table_references(value, schema="etchbi_model_check")

    assert count == 4
    assert rewritten["a"] == 'SELECT 1 FROM "etchbi_model_check"."gold.daily_kpis"'
    assert rewritten["c"] == 'SELECT 1 FROM "etchbi_model_check"."gold.daily_kpis"'
    assert rewritten["d"] == "SELECT publicity FROM elsewhere"
    assert rewritten["n"] == 3


def test_committed_fixture_loads_and_holds_no_email_or_customer_reference() -> None:
    payload = load_fixture(DEFAULT_FIXTURE_PATH)

    assert payload["source_dataset_id"] == "56877037-634a-41f8-b54c-1c2f3211cf11"
    assert set(payload) == {"dataset", "format", "source_dataset_id", "table"}
    text = DEFAULT_FIXTURE_PATH.read_text(encoding="utf-8")
    assert "@" not in text
    assert "supabase" not in text.lower()


def test_fixture_refuses_an_email_address() -> None:
    payload = load_fixture(DEFAULT_FIXTURE_PATH)
    payload["dataset"]["business_context"] = "Ask owner@example.com about this."

    with pytest.raises(ModelCheckFixtureError):
        validate_fixture(payload)
