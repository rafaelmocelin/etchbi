"""Build paired control-arm scenarios on two disposable local databases.

Run after setup and the sample workspace claim. Never connect to a customer
database. The StarRocks sandbox is the loopback-only one used by the driver
tests. The first run creates gold.daily_kpis and a random SELECT-only reader.
Subsequent runs verify the existing fixture without changing it. No model calls.
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import json
import re
import secrets
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import aiomysql  # type: ignore[import-untyped]
import sqlalchemy as sa
from sqlalchemy.engine import make_url

from backend.auth.bootstrap import BOOTSTRAP_WORKSPACE_ID as WORKSPACE
from backend.evaluation.arms.references import (
    load_scenarios_from_dir,
    verify_references,
)
from backend.evaluation.arms.schema import ArmScenario, scenario_source
from backend.evaluation.model_check.data import COLUMNS, generate_rows, rows_checksum
from backend.evaluation.model_check.fixture import rewrite_table_references
from backend.evaluation.model_check.ids import MODEL_CHECK_SCHEMA
from backend.evaluation.model_check.scenarios import SCENARIO_DIR
from backend.models.schema import datasets_table
from backend.query.dialect import Dialect
from backend.query.pool import CustomerPool
from backend.shared.config import get_settings
from backend.shared.database_isolation import validate_disposable_database_url
from backend.shared.db import metadata_session
from backend.storage import connections, datasets
from backend.storage.sample_daily_kpis import daily_kpis_dataset_id

_HOST, _PORT = "127.0.0.1", 59030
_NAME = "M5 synthetic StarRocks"
_SOURCE = 'public."gold.daily_kpis"'
_TARGET = "`gold`.`daily_kpis`"


def _native_reference(sql: str) -> str:
    """Only the repository's frozen reference queries, never user or model SQL."""
    if _SOURCE not in sql:
        raise ValueError("Unexpected reference relation in daily_kpis.")
    sql = (
        sql.replace(_SOURCE, _TARGET)
        .replace("to_char(date, 'YYYY-MM')", "date_format(date, '%Y-%m')")
        .replace("extract(week FROM date)::int", "week(date, 3)")
        .replace("date_trunc('week', date)::date", "date_trunc('week', date)")
        .replace("date::text", "date")
        .replace("::numeric", "")
    )
    sql = re.sub(
        r"sum\((signups|ftd)\) FILTER \(WHERE ([^()]+)\)",
        r"sum(CASE WHEN \2 THEN \1 END)",
        sql,
    )
    Dialect.STARROCKS.check(sql)
    return sql


def scenarios_for(dataset: datasets.StoredDataset) -> list[ArmScenario]:
    scenarios, _ = load_scenarios_from_dir(SCENARIO_DIR)
    for case in scenarios:
        case.dataset, case.table = scenario_source(dataset)
        refs = list(case.accepted_references)
        for view in case.views:
            refs.extend(view.accepted_references)
        for ref in refs:
            if case.dataset.engine is Dialect.STARROCKS:
                ref.reference_sql = _native_reference(ref.reference_sql)
            else:
                ref.reference_sql, count = rewrite_table_references(
                    ref.reference_sql, schema=dataset.schema_name
                )
                if not count:
                    raise ValueError("Missing daily_kpis reference.")
    return scenarios


def _column_type(column: str) -> str:
    if column == "date":
        return "DATE"
    if column in {"created_at", "updated_at"}:
        return "DATETIME"
    if column == "is_manual":
        return "BOOLEAN"
    if column in {"sessions", "clicks", "signups", "ftd", "ga4_clicks"}:
        return "BIGINT"
    if column in {"cpa", "rs", "sls", "adj"}:
        return "DECIMAL(14, 2)"
    return "VARCHAR(128)"


async def _seed_starrocks() -> connections.StoredConnection:
    username = "m5_reader_" + secrets.token_hex(6)
    password = secrets.token_urlsafe(32)
    identity = (username, "%")
    columns = ", ".join(f"`{name}` {_column_type(name)}" for name in COLUMNS)
    rows = generate_rows()
    async with (
        aiomysql.connect(
            host=_HOST, port=_PORT, user="root", autocommit=True, connect_timeout=5
        ) as db,
        db.cursor() as cursor,
    ):
        # An interrupted first run can have loaded the rows before creating
        # the reader. Neither overwrite nor grant access to other data.
        await cursor.execute("SHOW DATABASES LIKE 'gold'")
        if await cursor.fetchone() is None:
            await cursor.execute("CREATE DATABASE gold")
            # Fixed fixture relation, columns from COLUMNS and literal types
            # from _column_type. The generated rows are bound separately.
            await cursor.execute(
                f"CREATE TABLE {_TARGET} ({columns}) DUPLICATE KEY(id) "
                "DISTRIBUTED BY HASH(id) BUCKETS 1 PROPERTIES ('replication_num' = '1')"
            )
            placeholders = ", ".join(["%s"] * len(COLUMNS))
            for offset in range(0, len(rows), 500):
                await cursor.executemany(
                    f"INSERT INTO {_TARGET} VALUES ({placeholders})",
                    rows[offset : offset + 500],
                )
        # _TARGET is the fixed fixture. Only the bound row limit varies.
        # nosemgrep: sqlalchemy-execute-raw-query
        await cursor.execute(f"SELECT * FROM {_TARGET} LIMIT %s", (len(rows) + 1,))
        stored = await cursor.fetchall()
        if rows_checksum(
            tuple(_canonical(c, v) for c, v in zip(COLUMNS, row, strict=True))
            for row in stored
        ) != rows_checksum(rows):
            raise ValueError("Expected the unmodified synthetic table.")
        await cursor.execute(
            "CREATE USER %s@%s IDENTIFIED BY %s", (*identity, password)
        )
        # Same fixed fixture. Both parts of the reader identity are bound.
        # nosemgrep: sqlalchemy-execute-raw-query
        await cursor.execute(f"GRANT SELECT ON TABLE {_TARGET} TO USER %s@%s", identity)
    return await connections.create(
        WORKSPACE,
        connections.ConnectionDraft(
            _NAME,
            _HOST,
            _PORT,
            "gold",
            username,
            password,
            engine="starrocks",
            tls=False,
        ),
    )


async def _starrocks_dataset(sample: datasets.StoredDataset) -> datasets.StoredDataset:
    connection = next(
        (
            c
            for c in await connections.list_for_workspace(WORKSPACE)
            if c.name == _NAME and c.engine == "starrocks"
        ),
        None,
    )
    if connection is None:
        connection = await _seed_starrocks()
    if (connection.host, connection.port, connection.database_name) != (
        _HOST,
        _PORT,
        "gold",
    ):
        raise ValueError("Expected the local StarRocks sandbox.")
    existing = await datasets.get_by_connection_table(
        WORKSPACE, connection.id, "gold", "daily_kpis"
    )
    if existing is not None:
        return existing

    layer = copy.deepcopy(sample.semantic_layer)
    metrics = layer.get("metrics")
    if isinstance(metrics, list):
        for metric in metrics:
            metric["expression_sql"] = metric["expression_sql"].replace("::numeric", "")
    async with metadata_session() as session:
        key = await session.scalar(
            sa.insert(datasets_table)
            .values(
                workspace_id=WORKSPACE,
                connection_id=connection.id,
                schema_name="gold",
                table_name="daily_kpis",
                kind="table",
                semantic_layer=layer,
                profiling=sample.profiling,
                quality_score=sample.quality_score,
                starter_questions=sample.starter_questions,
                schema_version=sample.schema_version,
                configurator_state="ready",
                latest_data_date=sample.latest_data_date,
                latest_data_date_computed_at=sample.latest_data_date_computed_at,
            )
            .returning(datasets_table.c.id)
        )
        if key is None:
            raise ValueError("No Dataset ID returned.")
        await session.commit()
    native = await datasets.get(WORKSPACE, key)
    if native is None:
        raise ValueError("The synthetic StarRocks Dataset could not be loaded.")
    return native


def _canonical(column: str, value: object) -> object:
    if column == "is_manual" and value in (0, 1):
        return bool(value)
    if isinstance(value, datetime) and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


async def _check_and_export(dataset: datasets.StoredDataset, out: Path) -> None:
    dialect = Dialect.of(dataset)
    relation = dialect.relation(dataset.schema_name, dataset.table_name)
    pool = CustomerPool()
    try:
        rows = (
            await pool.execute(
                WORKSPACE,
                dataset.connection_id,
                f"SELECT * FROM {relation}",
                purpose="verify_references",
                dataset_id=dataset.id,
            )
        ).rows
        digest = rows_checksum(
            tuple(_canonical(c, row[c]) for c in COLUMNS) for row in rows
        )
        if digest != rows_checksum(generate_rows()):
            raise ValueError(f"Unexpected {dialect.label} synthetic table checksum.")
        total = (
            await pool.execute(
                WORKSPACE,
                dataset.connection_id,
                f"SELECT SUM(cpa + rs + sls + adj) AS revenue FROM {relation} "
                "WHERE date >= '2026-08-01' AND date < '2026-09-01' AND NOT is_manual",
                purpose="verify_references",
                dataset_id=dataset.id,
            )
        ).rows[0]["revenue"]
        if Decimal(str(total)) != Decimal("4780605.46"):
            raise ValueError("Unexpected August total.")
        cases = scenarios_for(dataset)
        mismatches = await verify_references(cases, pool)
        if mismatches:
            raise ValueError("\n".join(mismatches))
    finally:
        await pool.close()
    directory = out / dialect.value
    directory.mkdir(parents=True, exist_ok=True)
    for case in cases:
        path = directory / f"{case.scenario_id}.v1.json"
        path.write_text(
            json.dumps(case.to_json_dict(), indent=2) + "\n", encoding="utf-8"
        )
    print(f"{dialect.label}: {len(rows)} rows, {digest}, {len(cases)} cases verified")


async def prepare(out: Path) -> None:
    settings = get_settings()
    validate_disposable_database_url(settings.database_url, purpose="acceptance")
    sample = await datasets.get(WORKSPACE, daily_kpis_dataset_id(WORKSPACE))
    if sample is None:
        raise ValueError(
            "Run model-check setup and claim the disposable install first."
        )
    metadata = make_url(settings.database_url)
    connection = await connections.get(WORKSPACE, sample.connection_id)
    if (
        connection is None
        or connection.engine != "postgresql"
        or (connection.host, connection.port, connection.database_name)
        != (metadata.host, metadata.port or 5432, metadata.database)
        or (sample.schema_name, sample.table_name)
        != (MODEL_CHECK_SCHEMA, "gold.daily_kpis")
    ):
        raise ValueError("Expected the local installation’s synthetic sample.")
    await _check_and_export(sample, out)
    await _check_and_export(await _starrocks_dataset(sample), out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    asyncio.run(prepare(parser.parse_args().out))
