"""M2-6 paired ask experiment against the disposable model-check installation."""

import argparse
import asyncio
import json
from decimal import Decimal
from pathlib import Path

import httpx
from sqlalchemy.engine import make_url

from backend.agents.model_config import install_model_config
from backend.evaluation.arms.control_arm import (
    build_control_dependencies,
    run_control_case,
)
from backend.evaluation.arms.etchbi_arm import EtchBIMetadataReader, run_etchbi_case
from backend.evaluation.arms.runner import run_comparison
from backend.evaluation.arms.schema import (
    AcceptedReference,
    ArmObservation,
    ArmScenario,
    DatasetTable,
    ProseValueSpec,
    ProseValuesPresentCheck,
    ScenarioDataset,
)
from backend.evaluation.model_check.data import TABLE, quoted_relation
from backend.evaluation.model_check.identity import mint_model_check_session
from backend.evaluation.model_check.ids import (
    MODEL_CHECK_CONNECTION_ID,
    MODEL_CHECK_DATASET_ID,
    MODEL_CHECK_SCHEMA,
    MODEL_CHECK_WORKSPACE_ID,
)
from backend.evaluation.model_check.run import _SessionDriver
from backend.query.pool import CustomerPool
from backend.shared.config import get_settings


async def measure(out: Path) -> None:
    settings = get_settings()
    database = make_url(settings.database_url)
    if (database.host, database.port, database.database) != (
        "127.0.0.1",
        56546,
        "spike",
    ):
        raise ValueError("Start the disposable spike database on loopback port 56546.")
    config = install_model_config()
    if settings.etchbi_model_fake or (
        config.preset,
        config.model_id,
        config.reasoning_effort,
    ) != ("opper", "openai/gpt-6.1-sol", "low"):
        raise ValueError(
            "The spike requires the real install default GPT-6.1 Sol at low effort."
        )
    if out.exists():
        raise ValueError(
            "Choose a fresh output directory for independent measurements."
        )
    pool = CustomerPool()
    relation = quoted_relation(MODEL_CHECK_SCHEMA)
    scenarios = []
    for case, period, predicate in [
        ("covered", "across all dates", ""),
        (
            "uncovered",
            "in August 2026",
            " WHERE date >= DATE '2026-08-01' AND date < DATE '2026-09-01'",
        ),
    ]:
        prompt = f"How many total sessions were there {period}?"
        sql = f"SELECT sum(sessions) AS sessions FROM {relation}{predicate}"
        rows = (
            await pool.execute(
                MODEL_CHECK_WORKSPACE_ID,
                MODEL_CHECK_CONNECTION_ID,
                sql,
                purpose="evaluation_reference",
            )
        ).rows
        total = rows[0]["sessions"]
        if not isinstance(total, int | Decimal):
            raise TypeError(f"{case}: expected a numeric sessions total")
        value = int(total)
        scenarios.append(
            ArmScenario(
                scenario_id=case,
                version="1",
                title=case,
                kind="question",
                prompt=prompt,
                dataset=ScenarioDataset(
                    workspace_id=str(MODEL_CHECK_WORKSPACE_ID),
                    dataset_id=str(MODEL_CHECK_DATASET_ID),
                    connection_id=str(MODEL_CHECK_CONNECTION_ID),
                ),
                table=DatasetTable(schema_name=MODEL_CHECK_SCHEMA, table_name=TABLE),
                accepted_references=[
                    AcceptedReference(
                        label="sessions",
                        reference_sql=sql,
                        rows=[{"sessions": value}],
                        value_columns=["sessions"],
                    )
                ],
                checklist=[
                    ProseValuesPresentCheck(
                        values=[ProseValueSpec(value=value, tolerance_rel=0)]
                    )
                ],
            )
        )
    out.mkdir(parents=True)
    (out / "cases.json").write_text(
        json.dumps([s.model_dump(mode="json") for s in scenarios], indent=2)
    )
    knowledge, _, chat, resolved = await build_control_dependencies(
        MODEL_CHECK_DATASET_ID, MODEL_CHECK_WORKSPACE_ID
    )
    if (
        resolved.model_id != config.model_id
        or resolved.reasoning_effort != config.reasoning_effort
        or resolved.source != "install"
    ):
        raise ValueError("Workspace model must match the install default.")
    base_url = "http://127.0.0.1:58046"
    async with httpx.AsyncClient(base_url=base_url, timeout=600) as client:
        name, cookie = await mint_model_check_session()
        client.cookies.set(name, cookie, domain="127.0.0.1")
        driver = _SessionDriver(base_url, "", "", http=client)
        reader = EtchBIMetadataReader()

        async def control(case: ArmScenario, rep: int) -> ArmObservation:
            return await run_control_case(
                case,
                chat=chat,
                pool=pool,
                knowledge=knowledge,
                rep=rep,
                instructions_version="control-v1",
                reasoning_effort="low",
            )

        async def etchbi(case: ArmScenario, rep: int) -> ArmObservation:
            return await run_etchbi_case(case, driver=driver, reader=reader, rep=rep)

        await run_comparison(
            scenarios,
            reps=2,
            out_dir=out,
            executor_pool=pool,
            control_runner=control,
            etchbi_runner=etchbi,
            model_id=config.model_id,
            effort="low",
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_dir", type=Path)
    asyncio.run(measure(parser.parse_args().output_dir))
