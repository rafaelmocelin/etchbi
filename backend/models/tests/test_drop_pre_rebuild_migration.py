"""Migration 0060 drops what only the pre-rebuild path wrote, and can be undone."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from io import StringIO
from pathlib import Path

import sqlalchemy as sa
from alembic import command

from backend.models.tests.test_migrations import make_alembic_config
from backend.shared.db import get_engine, metadata_session

REPO_ROOT = Path(__file__).resolve().parents[3]
REVISION = "0060_drop_pre_rebuild_columns"
DROPPED_TABLES = (
    "dashboard_briefs",
    "build_runs",
    "build_items",
    "build_events",
    "report_proposals",
)
DROPPED_COLUMNS = (
    ("dashboards", "active_brief_id"),
    ("report_versions", "brief_id"),
    ("report_versions", "brief_version"),
    ("conversation_turns", "analysis_contract"),
    ("conversation_turns", "contract_validation"),
    ("conversations", "summary"),
    ("conversations", "summary_through_turn_seq"),
    ("pins", "parameter_bindings"),
    ("pins", "declared_date_preset"),
    ("pins", "analysis_contract"),
    ("pins", "contract_validation"),
    ("pins", "evidence_fingerprint"),
    ("kept_answer_versions", "parameter_bindings"),
    ("kept_answer_versions", "declared_date_preset"),
    ("kept_answer_versions", "analysis_contract"),
    ("kept_answer_versions", "contract_validation"),
    ("kept_answer_versions", "evidence_fingerprint"),
)


def test_the_revision_id_fits_alembic_version() -> None:
    assert len(REVISION) <= 32


def test_upgrade_renders_the_drops() -> None:
    output = StringIO()
    command.upgrade(
        make_alembic_config(output_buffer=output),
        "0059_report_period_slots:" + REVISION,
        sql=True,
    )
    sql = output.getvalue()

    for table in DROPPED_TABLES:
        assert f"DROP TABLE {table}" in sql
    for table, column in DROPPED_COLUMNS:
        assert f"ALTER TABLE {table} DROP COLUMN {column}" in sql


def test_downgrade_renders_the_tables_and_columns_back() -> None:
    output = StringIO()
    command.downgrade(
        make_alembic_config(output_buffer=output),
        REVISION + ":0059_report_period_slots",
        sql=True,
    )
    sql = output.getvalue()

    for table in DROPPED_TABLES:
        assert f"CREATE TABLE {table}" in sql
    assert "ALTER TABLE pins ADD COLUMN analysis_contract JSONB" in sql
    assert "ALTER TABLE dashboards ADD COLUMN active_brief_id UUID" in sql
    assert "uq_build_runs_active_report_revision" in sql


def _alembic(*args: str) -> None:
    subprocess.run(
        [sys.executable, "-m", "alembic", "-c", "backend/alembic.ini", *args],
        cwd=REPO_ROOT,
        env=dict(os.environ),
        check=True,
    )


async def _present() -> tuple[set[str], set[tuple[str, str]]]:
    async with metadata_session() as session:
        tables = set(
            (
                await session.scalars(
                    sa.text(
                        "SELECT table_name FROM information_schema.tables "
                        "WHERE table_schema = 'public'"
                    )
                )
            ).all()
        )
        columns = {
            (row[0], row[1])
            for row in (
                await session.execute(
                    sa.text(
                        "SELECT table_name, column_name "
                        "FROM information_schema.columns "
                        "WHERE table_schema = 'public'"
                    )
                )
            ).all()
        }
    return tables, columns


def _snapshot() -> tuple[set[str], set[tuple[str, str]]]:
    async def runner() -> tuple[set[str], set[tuple[str, str]]]:
        get_engine.cache_clear()
        try:
            return await _present()
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    return asyncio.run(runner())


def test_head_upgrade_downgrade_upgrade_on_the_test_database() -> None:
    tables, columns = _snapshot()
    assert not set(DROPPED_TABLES) & tables
    assert not set(DROPPED_COLUMNS) & columns

    # Back past 0060 by name, so later revisions do not move what this checks.
    _alembic("downgrade", "0059_report_period_slots")
    try:
        tables, columns = _snapshot()
        assert set(DROPPED_TABLES) <= tables
        assert set(DROPPED_COLUMNS) <= columns
    finally:
        _alembic("upgrade", "head")

    tables, columns = _snapshot()
    assert not set(DROPPED_TABLES) & tables
    assert not set(DROPPED_COLUMNS) & columns
