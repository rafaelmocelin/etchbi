"""Exercise upgrades from existing personal tokens and the OAuth downgrade."""

import secrets
import uuid

from alembic import command
from sqlalchemy import text

from backend.models.tests.test_migrations import make_alembic_config
from backend.reports.tests.test_build_report import _cleanup, _seed, run_db
from backend.shared.db import metadata_session


def test_personal_tokens_keep_read_access_and_oauth_cannot_outlive_a_downgrade() -> (
    None
):
    config = make_alembic_config()
    workspace, user, original, oauth = (uuid.uuid4() for _ in range(4))

    async def insert_legacy_token() -> None:
        async with metadata_session() as session, session.begin():
            await session.execute(
                text(
                    "INSERT INTO mcp_tokens (id, workspace_id, user_id, digest)"
                    " VALUES (:id, :workspace, :user_id, :digest)"
                ),
                dict(
                    id=original,
                    workspace=workspace,
                    user_id=user,
                    digest=secrets.token_bytes(32),
                ),
            )

    async def check_upgrade() -> None:
        async with metadata_session() as session, session.begin():
            assert await session.scalar(
                text("SELECT to_regclass('mcp_consents') IS NOT NULL")
            )
            assert (
                await session.scalar(
                    text(
                        "SELECT access FROM mcp_tokens"
                        " WHERE id = :id AND oauth_resource IS NULL"
                    ),
                    {"id": original},
                )
                == "read"
            )
            await session.execute(
                text(
                    "INSERT INTO mcp_tokens (id, workspace_id, user_id, digest,"
                    " oauth_resource, refresh_hash, expires_at)"
                    " VALUES (:id, :workspace, :user_id, :digest,"
                    " 'https://assistant.example.test/mcp', :refresh,"
                    " now() + interval '1 hour')"
                ),
                dict(
                    id=oauth,
                    workspace=workspace,
                    user_id=user,
                    digest=secrets.token_bytes(32),
                    refresh=secrets.token_bytes(32),
                ),
            )

    async def check_downgrade() -> None:
        async with metadata_session() as session:
            ids = await session.scalars(
                text("SELECT id FROM mcp_tokens WHERE workspace_id = :workspace"),
                {"workspace": workspace},
            )
            assert list(ids) == [original]

    command.downgrade(config, "0073_file_sources")
    try:
        run_db(_seed(workspace, user, uuid.uuid4()))
        run_db(insert_legacy_token())
        command.upgrade(config, "0075_mcp_chatgpt_consent")
        run_db(check_upgrade())
        command.downgrade(config, "0073_file_sources")
        run_db(check_downgrade())
    finally:
        command.upgrade(config, "head")
        run_db(_cleanup(workspace, user))
