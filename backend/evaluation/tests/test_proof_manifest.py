from __future__ import annotations

from pathlib import Path

from backend.evaluation.arms.schema import (
    ArmObservation,
    ArmRunRecord,
    ArmScenario,
    CaseScore,
    ScenarioDataset,
)
from backend.evaluation.proof.manifest import build_manifest, write_sol_pages

DATASET = ScenarioDataset(
    workspace_id="11111111-1111-1111-1111-111111111111",
    dataset_id="56877037-634a-41f8-b54c-1c2f3211cf11",
    connection_id="ce218cda-d054-4d2b-b8bb-961760949cd7",
)


def _scenario(item_id: str, kind: str = "question") -> ArmScenario:
    return ArmScenario(
        scenario_id=item_id,
        version="v1",
        title=item_id,
        kind=kind,  # type: ignore[arg-type]
        prompt=f"Question {item_id}?",
        dataset=DATASET,
        human_scored=True,
    )


def _record(**fields: object) -> ArmRunRecord:
    observation = ArmObservation.model_validate({"rep": 1, "completed": True, **fields})
    return ArmRunRecord(observation=observation, score=CaseScore())


def test_each_item_pairs_etchbis_conversation_with_the_direct_answer() -> None:
    scenarios = {"q01": _scenario("q01"), "r01": _scenario("r01", "report")}
    records = [
        _record(arm="etchbi", scenario_id="q01", conversation_id="c-1"),
        _record(
            arm="control",
            instructions_version="present-v1",
            scenario_id="q01",
            answer_text="A",
            visual_html="<p>v</p>",
        ),
        _record(arm="etchbi", scenario_id="r01", conversation_id="c-2"),
        _record(
            arm="control",
            instructions_version="present-v1",
            scenario_id="r01",
            answer_text="B",
        ),
    ]

    manifest = build_manifest(records, scenarios, dataset_id=DATASET.dataset_id)

    assert manifest["version"] == 1
    q01, r01 = manifest["items"]
    assert q01["id"] == "q01" and r01["id"] == "r01"
    assert q01["question"] == "Question q01?"
    assert q01["etchbi"]["path"] == (
        f"/datasets/{DATASET.dataset_id}/conversations/c-1"
    )
    assert q01["etchbi"]["error"] is None
    assert q01["sol"] == {
        "page": "sol/q01.html",
        "completed": True,
        "has_visual": True,
        "error": None,
    }
    assert r01["kind"] == "report"
    assert r01["sol"]["has_visual"] is False


def test_missing_records_and_conversations_are_kept_as_errors() -> None:
    scenarios = {"q01": _scenario("q01"), "q02": _scenario("q02")}
    records = [
        _record(arm="etchbi", scenario_id="q01", completed=False, error="timeout"),
    ]

    items = build_manifest(records, scenarios, dataset_id="d")["items"]

    assert [item["id"] for item in items] == ["q01", "q02"]
    assert items[0]["etchbi"]["path"] is None
    assert items[0]["etchbi"]["error"] == "timeout"
    assert items[1]["etchbi"]["error"] == "No EtchBI record."
    assert items[0]["sol"]["error"] == "No direct-model record."


def test_only_presentation_runs_count_as_the_direct_answer() -> None:
    scenarios = {"q01": _scenario("q01")}
    records = [
        _record(
            arm="control",
            instructions_version="control-v1",
            scenario_id="q01",
            answer_text="text only",
        ),
    ]

    item = build_manifest(records, scenarios, dataset_id="d")["items"][0]

    assert item["sol"]["page"] is None


def test_direct_answers_are_written_as_pages(tmp_path: Path) -> None:
    records = [
        _record(
            arm="control",
            instructions_version="present-v1",
            scenario_id="q02",
            answer_text="Two",
            visual_html="<p>two</p>",
        ),
        _record(
            arm="control",
            instructions_version="present-v1",
            scenario_id="q01",
            answer_text="One",
        ),
        _record(arm="etchbi", scenario_id="q01", conversation_id="c-1"),
    ]

    written = write_sol_pages(records, tmp_path)

    assert written == [tmp_path / "sol/q01.html", tmp_path / "sol/q02.html"]
    assert "No visual returned." in written[0].read_text(encoding="utf-8")
    assert "srcdoc=" in written[1].read_text(encoding="utf-8")
