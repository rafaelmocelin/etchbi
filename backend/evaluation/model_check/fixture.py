"""
The model check's Dataset fixture: export from a metadata DB, load, and rewrite for the
built-in table.

`export_dataset_fixture` reads one Dataset's semantic layer and metadata. It keeps only
the fields the chat reads from the Dataset row (no workspace, connection, member or
conversation data) and refuses to write anything that looks like an email address.
`load_fixture` reads the committed copy in `fixtures/daily_kpis_dataset.json`, which
`setup` installs on the built-in table.
"""

from __future__ import annotations

import json
import re
import uuid
from pathlib import Path
from typing import Any

import sqlalchemy as sa

from backend.evaluation.model_check.data import TABLE
from backend.evaluation.model_check.ids import MODEL_CHECK_SCHEMA
from backend.models.schema import datasets_table
from backend.shared.db import metadata_session
from backend.shared.errors import ModelCheckFixtureError

FIXTURE_FORMAT = "etchbi-model-check-dataset/v1"
DEFAULT_FIXTURE_PATH = (
    Path(__file__).resolve().parent / "fixtures" / "daily_kpis_dataset.json"
)
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# Table references the fixture may carry, in the forms a semantic layer writes them.
_SOURCE_SCHEMA = "public"
_TABLE_REFERENCE = re.compile(
    rf'(?:"{_SOURCE_SCHEMA}"|(?<![\w"]){_SOURCE_SCHEMA})\.(?:"{re.escape(TABLE)}"|{re.escape(TABLE)})'
)


async def export_dataset_fixture(dataset_id: uuid.UUID) -> dict[str, Any]:
    """The synthetic-safe subset of one Dataset, as the committed fixture is shaped."""
    async with metadata_session() as session:
        row = (
            (
                await session.execute(
                    sa.select(datasets_table).where(datasets_table.c.id == dataset_id)
                )
            )
            .mappings()
            .one_or_none()
        )
    if row is None:
        raise ModelCheckFixtureError(f"Dataset {dataset_id} does not exist.")

    latest = row["latest_data_date"]
    payload: dict[str, Any] = {
        "format": FIXTURE_FORMAT,
        "source_dataset_id": str(dataset_id),
        "table": {
            "schema_name": row["schema_name"],
            "table_name": row["table_name"],
            "kind": row["kind"],
        },
        "dataset": {
            "schema_version": row["schema_version"],
            "quality_score": row["quality_score"],
            "starter_questions": row["starter_questions"],
            "profiling": row["profiling"],
            "semantic_layer": row["semantic_layer"],
            "latest_data_date": latest.isoformat() if latest is not None else None,
        },
    }
    validate_fixture(payload)
    return payload


def validate_fixture(payload: dict[str, Any]) -> None:
    """Refuse a fixture that is not the expected shape or carries an email address."""
    if payload.get("format") != FIXTURE_FORMAT:
        raise ModelCheckFixtureError("Unsupported model-check fixture format.")
    if not isinstance(payload.get("dataset"), dict) or not isinstance(
        payload.get("table"), dict
    ):
        raise ModelCheckFixtureError(
            "Model-check fixture needs table and dataset blocks."
        )
    text = json.dumps(payload, sort_keys=True, default=str)
    if _EMAIL.search(text):
        raise ModelCheckFixtureError(
            "Model-check fixture must not contain an email address."
        )


def write_fixture(path: Path, payload: dict[str, Any]) -> None:
    validate_fixture(payload)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def load_fixture(path: Path = DEFAULT_FIXTURE_PATH) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ModelCheckFixtureError(
            f"Cannot read model-check fixture at {path}."
        ) from exc
    if not isinstance(payload, dict):
        raise ModelCheckFixtureError("Model-check fixture must be a JSON object.")
    validate_fixture(payload)
    return payload


def rewrite_table_references(
    value: Any,
    *,
    schema: str = MODEL_CHECK_SCHEMA,
) -> tuple[Any, int]:
    """Point every ``public."gold.daily_kpis"`` reference at ``schema`` instead.

    Returns the rewritten value and how many references were rewritten. Dict keys and
    non-string values pass through unchanged.
    """
    count = 0
    replacement = f'"{schema}"."{TABLE}"'

    def rewrite(item: Any) -> Any:
        nonlocal count
        if isinstance(item, str):
            new, n = _TABLE_REFERENCE.subn(replacement, item)
            count += n
            return new
        if isinstance(item, list):
            return [rewrite(child) for child in item]
        if isinstance(item, dict):
            return {key: rewrite(child) for key, child in item.items()}
        return item

    return rewrite(value), count
