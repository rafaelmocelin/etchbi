"""Check client attribution and downgrade with both historical grant types."""

import secrets
from uuid import uuid4

from alembic import command
from sqlalchemy import text

from backend.models.tests.test_migrations import make_alembic_config
from backend.reports.tests.test_build_report import _cleanup, _seed, run_db
from backend.shared.db import metadata_session


def test_web_grants_keep_their_client_through_upgrade_and_downgrade():
    config = make_alembic_config()
    workspace, user, personal, chatgpt, claude = (uuid4() for _ in range(5))
    owner = {"ws": workspace, "user": user}
    resource = "https://assistant.example.test/mcp"

    async def seed() -> None:
        async with metadata_session() as db, db.begin():
            await db.execute(
                text("""
                    INSERT INTO mcp_tokens
                      (workspace_id,user_id,id,digest,oauth_resource,expires_at,refresh_hash)
                    VALUES (:ws,:user,:a,:one,NULL,NULL,NULL),
                           (:ws,:user,:b,:two,:resource,now(),:refresh)
                """),
                dict(
                    **owner,
                    a=personal,
                    b=chatgpt,
                    one=secrets.token_bytes(32),
                    two=secrets.token_bytes(32),
                    refresh=secrets.token_bytes(32),
                    resource=resource,
                ),
            )
            await db.execute(
                text("""
                INSERT INTO mcp_consents
                  (workspace_id,user_id,request_hash,resource,challenge,code_hash)
                VALUES (:ws,:user,:request,:resource,'challenge',:code)
            """),
                dict(
                    **owner,
                    request=secrets.token_bytes(32),
                    code=secrets.token_bytes(32),
                    resource=resource,
                ),
            )

    async def upgrade() -> None:
        async with metadata_session() as db, db.begin():
            grants = await db.execute(
                text("SELECT id, oauth_client FROM mcp_tokens WHERE workspace_id=:ws"),
                owner,
            )
            assert {row.id: row.oauth_client for row in grants} == {
                personal: None,
                chatgpt: "ChatGPT",
            }
            assert (
                await db.scalar(
                    text(
                        "SELECT oauth_client FROM mcp_consents WHERE workspace_id=:ws"
                    ),
                    owner,
                )
                == "ChatGPT"
            )
            await db.execute(
                text("""
                INSERT INTO mcp_tokens
                  (workspace_id,user_id,id,digest,oauth_resource,expires_at,refresh_hash,oauth_client)
                VALUES (:ws,:user,:id,:digest,:resource,now(),:refresh,'Claude')
            """),
                dict(
                    **owner,
                    id=claude,
                    digest=secrets.token_bytes(32),
                    resource=resource,
                    refresh=secrets.token_bytes(32),
                ),
            )
            await db.execute(
                text("""
                INSERT INTO mcp_consents
                  (workspace_id,user_id,request_hash,resource,challenge,code_hash,oauth_client)
                VALUES (:ws,:user,:request,:resource,'second',:code,'Claude')
            """),
                dict(
                    **owner,
                    request=secrets.token_bytes(32),
                    code=secrets.token_bytes(32),
                    resource=resource,
                ),
            )

    async def downgrade() -> None:
        async with metadata_session() as db:
            kept = await db.scalars(
                text("SELECT id FROM mcp_tokens WHERE workspace_id=:ws"), owner
            )
            assert set(kept) == {personal, chatgpt}
            approvals = await db.scalars(
                text("SELECT challenge FROM mcp_consents WHERE workspace_id=:ws"), owner
            )
            assert approvals.all() == ["challenge"]

    command.downgrade(config, "0076_membership_grants")
    try:
        run_db(_seed(workspace, user, uuid4()))
        run_db(seed())
        command.upgrade(config, "0077_mcp_web_clients")
        run_db(upgrade())
        command.downgrade(config, "0076_membership_grants")
        run_db(downgrade())
    finally:
        command.upgrade(config, "head")
        run_db(_cleanup(workspace, user))
