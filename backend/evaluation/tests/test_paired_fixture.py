"""The two fixture copies have the same questions, answers and scoring rules."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import cast

import pytest

from backend.evaluation.arms.references import load_scenarios_from_dir
from backend.evaluation.model_check.paired import scenarios_for
from backend.evaluation.model_check.scenarios import SCENARIO_DIR
from backend.query.dialect import Dialect
from backend.storage.datasets import StoredDataset


@pytest.mark.parametrize("dialect", list(Dialect))
def test_paired_fixture_changes_only_target_and_reference_sql(dialect: Dialect) -> None:
    schema, table = (
        ("gold", "daily_kpis")
        if dialect is Dialect.STARROCKS
        else ("etchbi_model_check", "gold.daily_kpis")
    )
    dataset = cast(
        StoredDataset,
        SimpleNamespace(
            workspace_id=uuid.uuid4(),
            id=uuid.uuid4(),
            connection_id=uuid.uuid4(),
            schema_name=schema,
            table_name=table,
            engine=dialect.value,
        ),
    )
    original, _ = load_scenarios_from_dir(SCENARIO_DIR)
    cases = scenarios_for(dataset)
    for actual, expected in zip(cases, original, strict=True):
        assert actual.dataset.engine == dialect
        assert actual.dataset.dataset_id == str(dataset.id)
        assert actual.dataset.connection_id == str(dataset.connection_id)
        assert (actual.table.schema_name, actual.table.table_name) == (schema, table)
        for current, before in zip(
            [
                actual.accepted_references,
                *(v.accepted_references for v in actual.views),
            ],
            [
                expected.accepted_references,
                *(v.accepted_references for v in expected.views),
            ],
            strict=True,
        ):
            for ref, frozen in zip(current, before, strict=True):
                dialect.check(ref.reference_sql)
                assert dialect.reads_relation(
                    ref.reference_sql, schema_name=schema, table_name=table
                )
                ref.reference_sql = frozen.reference_sql
        actual.dataset, actual.table = expected.dataset, expected.table
        assert actual == expected
