"""A Dataset or Report grant cannot survive the membership it belongs to."""

from uuid import UUID, uuid4

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from backend.models.tests.test_migrations import make_alembic_config
from backend.reports.tests.test_build_report import _cleanup, _seed, run_db
from backend.shared.db import metadata_session


def test_upgrade_drops_stale_grants_and_removal_cascades_only_in_one_workspace() -> (
    None
):
    config = make_alembic_config()
    a, b, admin, member, other, dataset_a, dataset_b, report_a, report_b = (
        uuid4() for _ in range(9)
    )

    async def seed_grants() -> None:
        async with metadata_session() as db, db.begin():
            await db.execute(
                text(
                    "INSERT INTO users (id,email,display_name,hashed_password) "
                    "VALUES (:id,:email,'Former user','x')"
                ),
                {"id": other, "email": f"{other}@example.test"},
            )
            await db.execute(
                text(
                    "INSERT INTO workspace_members (workspace_id,user_id,role) "
                    "VALUES (:ws,:u,'viewer')"
                ),
                {"ws": a, "u": member},
            )
            await db.execute(
                text(
                    "INSERT INTO dashboards (id,workspace_id,dataset_id,title) "
                    "VALUES (:id,:ws,:ds,'Unchanged')"
                ),
                [
                    {"ws": a, "ds": dataset_a, "id": report_a},
                    {"ws": b, "ds": dataset_b, "id": report_b},
                ],
            )
            # Same user, separate memberships. One still-current grant, one orphan,
            # and one from before the user rejoined.
            grants = [
                {
                    "ws": a,
                    "ds": dataset_a,
                    "report": report_a,
                    "u": member,
                    "old": False,
                },
                {
                    "ws": b,
                    "ds": dataset_b,
                    "report": report_b,
                    "u": member,
                    "old": False,
                },
                {
                    "ws": a,
                    "ds": dataset_a,
                    "report": report_a,
                    "u": other,
                    "old": False,
                },
                {"ws": a, "ds": dataset_a, "report": report_a, "u": admin, "old": True},
            ]
            await db.execute(
                text(
                    "INSERT INTO dataset_members"
                    " (dataset_id,workspace_id,user_id,created_at) "
                    "VALUES (:ds,:ws,:u,"
                    "CASE WHEN :old THEN now()-interval '1 day' ELSE now() END)"
                ),
                grants,
            )
            await db.execute(
                text(
                    "INSERT INTO dashboard_members"
                    " (dashboard_id,workspace_id,user_id,created_at) "
                    "VALUES (:report,:ws,:u,"
                    "CASE WHEN :old THEN now()-interval '1 day' ELSE now() END)"
                ),
                grants,
            )

    async def check(expected: set[UUID]) -> None:
        async with metadata_session() as db:
            for read in [
                "SELECT workspace_id,user_id FROM dataset_members"
                " WHERE workspace_id IN (:a,:b)",
                "SELECT workspace_id,user_id FROM dashboard_members"
                " WHERE workspace_id IN (:a,:b)",
            ]:
                pairs = await db.execute(text(read), {"a": a, "b": b})
                assert set(pairs.tuples()) == {(ws, member) for ws in expected}
            assert (
                await db.scalar(
                    text(
                        "SELECT count(*) FROM dashboards WHERE id IN (:a,:b)"
                        " AND title='Unchanged'"
                    ),
                    {"a": report_a, "b": report_b},
                )
                == 2
            )

    async def remove() -> None:
        async with metadata_session() as db, db.begin():
            await db.execute(
                text(
                    "DELETE FROM workspace_members WHERE workspace_id=:ws"
                    " AND user_id=:u"
                ),
                {"ws": a, "u": member},
            )
        async with metadata_session() as db:
            with pytest.raises(IntegrityError):
                await db.execute(
                    text(
                        "INSERT INTO dataset_members (workspace_id,user_id,dataset_id) "
                        "VALUES (:ws,:u,:ds)"
                    ),
                    {"ws": a, "u": member, "ds": dataset_a},
                )

    async def tidy() -> None:
        async with metadata_session() as db, db.begin():
            await db.execute(text("DELETE FROM users WHERE id=:id"), {"id": other})

    command.downgrade(config, "0075_mcp_chatgpt_consent")
    try:
        run_db(_seed(a, admin, dataset_a))
        run_db(_seed(b, member, dataset_b))
        run_db(seed_grants())
        command.upgrade(config, "head")
        run_db(check({a, b}))
        run_db(remove())
        run_db(check({b}))
        command.downgrade(config, "0075_mcp_chatgpt_consent")
        run_db(check({b}))
    finally:
        command.upgrade(config, "head")
        run_db(_cleanup(a, admin))
        run_db(_cleanup(b, member))
        run_db(tidy())
