from __future__ import annotations

import uuid

import pytest
from alembic import command
from sqlalchemy import text

from backend.models.tests.test_migrations import make_alembic_config
from backend.reports.tests.test_build_report import _cleanup, _seed, run_db
from backend.shared.db import metadata_session
from backend.storage.conversations import create_conversation


async def _live_report_ids(conversation_id: uuid.UUID) -> list[uuid.UUID]:
    async with metadata_session() as session:
        rows = await session.scalars(
            text(
                "SELECT id FROM dashboards "
                "WHERE authoring_conversation_id = :conversation_id "
                "AND soft_deleted_at IS NULL AND archived_at IS NULL "
                "ORDER BY id"
            ),
            {"conversation_id": conversation_id},
        )
        return list(rows)


def test_0066_duplicate_preflight_is_actionable_and_leaves_reports_unchanged() -> None:
    workspace_id, user_id, dataset_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    command.downgrade(make_alembic_config(), "0065_group_pin_origin")
    run_db(_seed(workspace_id, user_id, dataset_id))

    async def add_duplicate_reports() -> tuple[uuid.UUID, list[uuid.UUID]]:
        conversation = await create_conversation(workspace_id, dataset_id)
        report_ids = [uuid.uuid4(), uuid.uuid4()]
        async with metadata_session() as session:
            for index, report_id in enumerate(report_ids):
                await session.execute(
                    text(
                        "INSERT INTO dashboards "
                        "(id, workspace_id, dataset_id, title, "
                        "authoring_conversation_id) "
                        "VALUES (:id, :workspace_id, :dataset_id, :title, "
                        ":conversation_id)"
                    ),
                    {
                        "id": report_id,
                        "workspace_id": workspace_id,
                        "dataset_id": dataset_id,
                        "title": f"Report {index + 1}",
                        "conversation_id": conversation.id,
                    },
                )
            await session.commit()
        return conversation.id, report_ids

    conversation_id, report_ids = run_db(add_duplicate_reports())
    try:
        with pytest.raises(RuntimeError, match="multiple live Reports") as caught:
            command.upgrade(make_alembic_config(), "head")
        diagnostic = str(caught.value)
        assert str(conversation_id) in diagnostic
        assert all(str(report_id) in diagnostic for report_id in report_ids)
        assert "No Reports were changed" in diagnostic

        async def check_failed_upgrade() -> None:
            async with metadata_session() as session:
                versions = set(
                    await session.scalars(
                        text("SELECT version_num FROM alembic_version")
                    )
                )
                assert "0065_group_pin_origin" in versions
                assert await session.scalar(
                    text("SELECT to_regclass('public.message_submissions') IS NULL")
                )
                assert (
                    await session.scalar(
                        text(
                            "SELECT count(*) FROM dashboards "
                            "WHERE (id = :first_id OR id = :second_id) "
                            "AND soft_deleted_at IS NULL AND archived_at IS NULL"
                        ),
                        {"first_id": report_ids[0], "second_id": report_ids[1]},
                    )
                    == 2
                )

        run_db(check_failed_upgrade())

        async def remediate_then_upgrade() -> None:
            async with metadata_session() as session:
                await session.execute(
                    text("UPDATE dashboards SET archived_at = now() WHERE id = :id"),
                    {"id": report_ids[1]},
                )
                await session.commit()

        run_db(remediate_then_upgrade())
        command.upgrade(make_alembic_config(), "head")
        assert run_db(_live_report_ids(conversation_id)) == [report_ids[0]]
    finally:
        # Restore the disposable database to its head state for later tests.
        versions = run_db(_migration_versions())
        if "0065_group_pin_origin" in versions:
            command.upgrade(make_alembic_config(), "head")
        run_db(_cleanup(workspace_id, user_id))


async def _migration_versions() -> set[str]:
    async with metadata_session() as session:
        return set(
            await session.scalars(text("SELECT version_num FROM alembic_version"))
        )


def test_merged_head_contains_both_feature_schemas() -> None:
    from alembic.script import ScriptDirectory

    heads = ScriptDirectory.from_config(make_alembic_config()).get_heads()
    assert len(heads) == 1

    async def check_schema() -> None:
        async with metadata_session() as session:
            assert await session.scalar(
                text("SELECT to_regclass('kept_answer_groups') IS NOT NULL")
            )
            assert await session.scalar(
                text(
                    "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
                    "WHERE table_name = 'pins' AND column_name = 'breakdown')"
                )
            )
            assert set(
                await session.scalars(text("SELECT version_num FROM alembic_version"))
            ) == set(heads)

    run_db(check_schema())
