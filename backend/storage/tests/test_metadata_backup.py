from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import text

from backend.models.schema import memory_entries_table, workspaces_table
from backend.shared.db import get_engine, metadata_session
from backend.storage.metadata_backup import (
    ARCHIVE_FORMAT,
    MetadataBackupError,
    _decoded_row,
    assert_safe_restore_database,
    build_archive,
    decode_cell,
    encode_cell,
    restore_and_verify,
    write_archive,
)
from backend.storage.tests.test_conversations import run_conversations_test


def test_restore_refuses_the_live_database_name() -> None:
    with pytest.raises(MetadataBackupError, match="protected database"):
        assert_safe_restore_database("etchbi")
    with pytest.raises(MetadataBackupError, match="etchbi_restore_"):
        assert_safe_restore_database("analytics")


def test_bytes_and_timestamps_round_trip() -> None:
    assert decode_cell(encode_cell(b"ciphertext")) == b"ciphertext"
    stamp = datetime(2026, 9, 11, 12, 0, tzinfo=UTC)
    assert decode_cell(encode_cell(stamp)) == stamp


def test_restore_leaves_generated_columns_to_postgres() -> None:
    entry_id = uuid.uuid4()
    row = _decoded_row(
        memory_entries_table,
        {
            "id": str(entry_id),
            "key": "Revenue definition",
            "content_json": {"definition": "Net revenue"},
            "search_tsv": "'definition':2 'revenue':1",
        },
    )
    assert row == {
        "id": entry_id,
        "key": "Revenue definition",
        "content_json": {"definition": "Net revenue"},
    }


def test_isolated_restore_of_a_synthetic_workspace(tmp_path: Path) -> None:
    canary_id = uuid.uuid4()
    slug = f"canvas-slice0-{canary_id.hex[:12]}"
    archive = {
        "format": ARCHIVE_FORMAT,
        "created_at": datetime.now(UTC).isoformat(),
        "source_host": "localhost",
        "source_database": "etchbi",
        "table_order": ["workspaces"],
        "tables": {
            "workspaces": [
                {
                    "id": str(canary_id),
                    "name": "Slice 0 canary",
                    "slug": slug,
                    "tagging": "internal",
                }
            ]
        },
    }
    path = write_archive(archive, tmp_path / "canary.json.gz")

    async def scenario() -> None:
        proof = await restore_and_verify(path)
        tables_verified = proof["tables_verified"]
        assert isinstance(tables_verified, dict)
        assert tables_verified["workspaces"] == 1

    run_conversations_test(scenario())


def test_isolated_restore_upgrades_a_pre_p10_archive(tmp_path: Path) -> None:
    canary_id = uuid.uuid4()
    archive = {
        "format": ARCHIVE_FORMAT,
        "created_at": datetime.now(UTC).isoformat(),
        "source_host": "localhost",
        "source_database": "etchbi",
        "table_order": ["workspaces", "alembic_version"],
        "tables": {
            "workspaces": [{
                "id": str(canary_id),
                "name": "Pre P10 canary",
                "slug": f"pre-p10-{canary_id.hex[:12]}",
                "tagging": "internal",
            }],
            "alembic_version": [{"version_num": "0052_publication_revoked"}],
        },
    }
    path = write_archive(archive, tmp_path / "pre-p10.json.gz")

    async def scenario() -> None:
        proof = await restore_and_verify(path)
        assert proof["tables_verified"] == {"workspaces": 1}

    run_conversations_test(scenario())


def test_export_includes_a_canary_workspace() -> None:
    canary_id = uuid.uuid4()
    slug = f"canvas-slice0-export-{canary_id.hex[:12]}"

    async def scenario() -> None:
        async with metadata_session() as session:
            await session.execute(
                text(
                    "INSERT INTO workspaces (id, name, slug, tagging)"
                    " VALUES (:id, 'Slice 0 export canary', :slug, 'internal')"
                ),
                {"id": canary_id, "slug": slug},
            )
            await session.commit()
        try:
            archive = await build_archive(tables=(workspaces_table,))
            tables = archive["tables"]
            assert isinstance(tables, dict)
            rows = tables["workspaces"]
            assert isinstance(rows, list)
            assert any(
                isinstance(row, dict) and row.get("slug") == slug for row in rows
            )
        finally:
            async with metadata_session() as session:
                await session.execute(
                    text("DELETE FROM workspaces WHERE id = :id"),
                    {"id": canary_id},
                )
                await session.commit()

    try:
        run_conversations_test(scenario())
    finally:
        get_engine.cache_clear()
