from __future__ import annotations

from io import StringIO

from alembic import command
from sqlalchemy import text

from backend.models.tests.test_migrations import make_alembic_config
from backend.reports.tests.test_build_report import run_db
from backend.shared.db import metadata_session


def test_0070_offline_sql_creates_and_drops_model_checks() -> None:
    upgrade = StringIO()
    command.upgrade(
        make_alembic_config(output_buffer=upgrade),
        "0069_model_providers:0070_model_checks",
        sql=True,
    )
    sql = upgrade.getvalue()
    assert "CREATE TABLE model_checks" in sql
    assert "ck_model_checks_state" in sql
    assert "ix_model_checks_workspace_id" in sql

    downgrade = StringIO()
    command.downgrade(
        make_alembic_config(output_buffer=downgrade),
        "0070_model_checks:0069_model_providers",
        sql=True,
    )
    downgrade_sql = downgrade.getvalue()
    assert "DROP INDEX ix_model_checks_workspace_id" in downgrade_sql
    assert "DROP TABLE model_checks" in downgrade_sql


def test_0070_head_has_model_checks_columns_and_state_check() -> None:
    async def check() -> None:
        async with metadata_session() as session:
            rows = (
                await session.execute(
                    text(
                        "SELECT column_name, is_nullable, column_default"
                        " FROM information_schema.columns"
                        " WHERE table_name = 'model_checks'"
                    )
                )
            ).all()
            columns = {row.column_name: row for row in rows}
            assert columns["workspace_id"].is_nullable == "NO"
            assert columns["config_fingerprint"].is_nullable == "NO"
            assert columns["model_id"].is_nullable == "NO"
            assert columns["state"].is_nullable == "NO"
            assert columns["result"].is_nullable == "YES"
            assert columns["total_cost"].is_nullable == "YES"
            assert columns["started_at"].is_nullable == "YES"
            assert columns["finished_at"].is_nullable == "YES"
            assert columns["created_by"].is_nullable == "YES"
            assert columns["created_at"].column_default == "now()"
            assert columns["updated_at"].column_default == "now()"
            assert await session.scalar(
                text(
                    "SELECT EXISTS (SELECT 1 FROM pg_indexes "
                    "WHERE tablename = 'model_checks' "
                    "AND indexname = 'ix_model_checks_workspace_id')"
                )
            )
            assert await session.scalar(
                text(
                    "SELECT EXISTS (SELECT 1 FROM pg_constraint "
                    "WHERE conname = 'ck_model_checks_state')"
                )
            )

    run_db(check())
