"""Downgrade may only cross the account revisions before their state is used."""

from uuid import uuid4

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from backend.models.tests.test_migrations import make_alembic_config
from backend.reports.tests.test_build_report import _cleanup, _seed, run_db
from backend.shared.db import metadata_session


@pytest.mark.parametrize(
    "statement,revision",
    [
        (
            "INSERT INTO user_mfa (user_id, seed_ciphertext, seed_nonce, key_version,"
            " enabled_at) VALUES (:id, 'a', 'b', 'trial', now())",
            "0081",
        ),
        ("UPDATE users SET auth_version = 1 WHERE id = :id", "0080"),
        ("INSERT INTO password_resets VALUES (:id, 'a', now())", "0080"),
    ],
)
def test_refuse_account_data_loss(statement: str, revision: str) -> None:
    config = make_alembic_config()
    workspace, user = uuid4(), uuid4()

    async def insert() -> None:
        async with metadata_session() as session, session.begin():
            await session.execute(text(statement), {"id": user})

    async def current() -> str | None:
        async with metadata_session() as session:
            return await session.scalar(text("SELECT version_num FROM alembic_version"))

    run_db(_seed(workspace, user, uuid4()))
    before = run_db(current())
    try:
        run_db(insert())
        with pytest.raises(DBAPIError, match=f"Cannot downgrade {revision}"):
            command.downgrade(config, "0079_sign_in_throttles")
        assert run_db(current()) == before
    finally:
        command.upgrade(config, "head")
        run_db(_cleanup(workspace, user))
