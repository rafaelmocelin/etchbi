from __future__ import annotations

from io import StringIO

from alembic import command
from sqlalchemy import text

from backend.models.tests.test_migrations import make_alembic_config
from backend.reports.tests.test_build_report import run_db
from backend.shared.db import metadata_session


def test_0068_offline_sql_adds_and_drops_cost_unknown() -> None:
    upgrade = StringIO()
    command.upgrade(
        make_alembic_config(output_buffer=upgrade),
        "0067_merge_answer_breakdown:0068_llm_call_cost_unknown",
        sql=True,
    )
    assert "ALTER TABLE llm_calls ADD COLUMN cost_unknown BOOLEAN" in upgrade.getvalue()

    downgrade = StringIO()
    command.downgrade(
        make_alembic_config(output_buffer=downgrade),
        "0068_llm_call_cost_unknown:0067_merge_answer_breakdown",
        sql=True,
    )
    assert "ALTER TABLE llm_calls DROP COLUMN cost_unknown" in downgrade.getvalue()


def test_0068_head_has_cost_unknown_column_not_null_false_default() -> None:
    async def check() -> None:
        async with metadata_session() as session:
            row = (
                await session.execute(
                    text(
                        "SELECT is_nullable, column_default"
                        " FROM information_schema.columns"
                        " WHERE table_name = 'llm_calls'"
                        " AND column_name = 'cost_unknown'"
                    )
                )
            ).one()
            assert row.is_nullable == "NO"
            assert row.column_default == "false"

    run_db(check())
