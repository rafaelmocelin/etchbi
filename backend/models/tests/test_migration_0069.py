from __future__ import annotations

from io import StringIO

from alembic import command
from sqlalchemy import text

from backend.models.tests.test_migrations import make_alembic_config
from backend.reports.tests.test_build_report import run_db
from backend.shared.db import metadata_session


def test_0069_offline_sql_creates_and_drops_model_providers() -> None:
    upgrade = StringIO()
    command.upgrade(
        make_alembic_config(output_buffer=upgrade),
        "0068_llm_call_cost_unknown:0069_model_providers",
        sql=True,
    )
    sql = upgrade.getvalue()
    assert "CREATE TABLE model_providers" in sql
    assert "ck_model_providers_kind" in sql
    assert "uq_model_providers_workspace_id" in sql

    downgrade = StringIO()
    command.downgrade(
        make_alembic_config(output_buffer=downgrade),
        "0069_model_providers:0068_llm_call_cost_unknown",
        sql=True,
    )
    assert "DROP TABLE model_providers" in downgrade.getvalue()


def test_0069_head_has_model_providers_defaults_and_not_null_columns() -> None:
    async def check() -> None:
        async with metadata_session() as session:
            rows = (
                await session.execute(
                    text(
                        "SELECT column_name, is_nullable, column_default"
                        " FROM information_schema.columns"
                        " WHERE table_name = 'model_providers'"
                    )
                )
            ).all()
            columns = {row.column_name: row for row in rows}
            assert columns["workspace_id"].is_nullable == "NO"
            assert columns["kind"].is_nullable == "NO"
            assert columns["auth_mode"].is_nullable == "NO"
            assert columns["model_id"].is_nullable == "NO"
            assert columns["max_output_tokens"].column_default == "32768"
            assert columns["strict_tools"].column_default == "true"
            assert columns["cache_points"].column_default == "true"
            assert columns["version"].column_default == "1"
            assert columns["secret_ciphertext"].is_nullable == "YES"
            assert columns["reasoning_effort"].is_nullable == "YES"
            assert columns["created_at"].column_default == "now()"

    run_db(check())
