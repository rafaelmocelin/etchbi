from __future__ import annotations

import json
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

from backend.evaluation.arms.matching import match_result
from backend.evaluation.arms.schema import AcceptedReference, ArmScenario
from backend.query.pool import SupportsQueryExecutor as SupportsQueryExecutor


def _json_safe_val(v: Any) -> Any:
    if isinstance(v, Decimal):
        # If integer decimal (e.g. count)
        if v % 1 == 0:
            return int(v)
        return float(v)
    if hasattr(v, "isoformat"):
        return v.isoformat()
    return v


def _json_safe_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    clean_rows: list[dict[str, Any]] = []
    for r in rows:
        clean_rows.append({k: _json_safe_val(v) for k, v in r.items()})
    return clean_rows


async def verify_references(
    scenarios: list[ArmScenario],
    pool: SupportsQueryExecutor,
    *,
    write: bool = False,
    scenario_paths: dict[str, Path] | None = None,
) -> list[str]:
    mismatches: list[str] = []

    for scenario in scenarios:
        if scenario.human_scored and not scenario.accepted_references:
            continue

        ws_id = uuid.UUID(scenario.dataset.workspace_id)
        conn_id = uuid.UUID(scenario.dataset.connection_id)

        all_refs: list[AcceptedReference] = list(scenario.accepted_references)
        for view in scenario.views:
            all_refs.extend(view.accepted_references)

        scenario_changed = False

        for ref in all_refs:
            if not ref.reference_sql:
                continue

            res = await pool.execute(
                ws_id,
                conn_id,
                ref.reference_sql,
                purpose="verify_references",
                dataset_id=uuid.UUID(scenario.dataset.dataset_id),
            )
            safe_rows = _json_safe_rows(res.rows)

            if write:
                ref.rows = safe_rows
                scenario_changed = True
            else:
                outcome = match_result(safe_rows, ref)
                if not outcome.passed:
                    evidence_str = "; ".join(outcome.evidence)
                    msg = (
                        f"Scenario '{scenario.scenario_id}', "
                        f"reference '{ref.label}': {evidence_str}"
                    )
                    mismatches.append(msg)

        if (
            write
            and scenario_changed
            and scenario_paths
            and scenario.scenario_id in scenario_paths
        ):
            path = scenario_paths[scenario.scenario_id]
            data = scenario.to_json_dict()
            path.write_text(
                json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
            )

    return mismatches


def load_scenarios_from_dir(
    dir_path: Path,
) -> tuple[list[ArmScenario], dict[str, Path]]:
    scenarios: list[ArmScenario] = []
    paths: dict[str, Path] = {}
    for p in sorted(dir_path.glob("*.json")):
        content = json.loads(p.read_text(encoding="utf-8"))
        scenario = ArmScenario.model_validate(content)
        scenarios.append(scenario)
        paths[scenario.scenario_id] = p
    return scenarios, paths
