"""
MP-6a: `model-check setup` is idempotent, the system workspace stays hidden, and the
reader works.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Iterator
from typing import Any

import asyncpg  # type: ignore[import-untyped]
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import make_url

from backend.api.app import create_app
from backend.auth.session_context import resolve_session_context
from backend.auth.session_cookie import (
    SESSION_COOKIE_NAME,
    SessionData,
    decode_session_cookie,
    encode_session_cookie,
)
from backend.evaluation.model_check import ids
from backend.evaluation.model_check.data import TABLE, quoted_relation
from backend.evaluation.model_check.identity import mint_model_check_session
from backend.evaluation.model_check.setup import (
    metadata_connect_kwargs,
    setup_model_check,
)
from backend.query.connection_validator import (
    ConnectionTarget,
    ConnectionValidator,
    ValidationStatus,
)
from backend.shared.config import get_settings
from backend.shared.db import get_engine, metadata_session
from backend.shared.errors import SessionInvalidCode, SessionInvalidError
from backend.storage import connections as connections_storage
from backend.storage.credentials import CredentialVault, EncryptedBlob
from backend.storage.workspaces import list_memberships_for_user

ROW_COUNT = 5674
ORDINARY_WORKSPACE = uuid.uuid4()
ORDINARY_USER = uuid.uuid4()


def run_db[T](awaitable: Awaitable[T]) -> T:
    async def runner() -> T:
        get_engine.cache_clear()
        try:
            return await awaitable
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    return asyncio.run(runner())


async def _meta_execute(statements: list[tuple[str, dict[str, Any]]]) -> None:
    async with metadata_session() as session:
        for sql, params in statements:
            await session.execute(text(sql), params)
        await session.commit()


async def _reset() -> None:
    """Remove everything the model check and the ordinary-user test create."""
    ws, user, conn, ds = (
        ids.MODEL_CHECK_WORKSPACE_ID,
        ids.MODEL_CHECK_USER_ID,
        ids.MODEL_CHECK_CONNECTION_ID,
        ids.MODEL_CHECK_DATASET_ID,
    )
    await _meta_execute(
        [
            ("DELETE FROM dataset_members WHERE dataset_id = :ds", {"ds": ds}),
            ("DELETE FROM datasets WHERE id = :ds", {"ds": ds}),
            ("DELETE FROM connections WHERE id = :c", {"c": conn}),
            ("DELETE FROM workspace_members WHERE workspace_id = :ws", {"ws": ws}),
            (
                "DELETE FROM workspace_members WHERE workspace_id = :ows",
                {"ows": ORDINARY_WORKSPACE},
            ),
            ("DELETE FROM users WHERE id = :u", {"u": user}),
            ("DELETE FROM users WHERE id = :ou", {"ou": ORDINARY_USER}),
            ("DELETE FROM workspaces WHERE id = :ws", {"ws": ws}),
            ("DELETE FROM workspaces WHERE id = :ows", {"ows": ORDINARY_WORKSPACE}),
        ]
    )
    conn_pg = await asyncpg.connect(
        **metadata_connect_kwargs(make_url(get_settings().database_url))
    )
    try:
        await conn_pg.execute(
            f'DROP SCHEMA IF EXISTS "{ids.MODEL_CHECK_SCHEMA}" CASCADE'
        )
    finally:
        await conn_pg.close()


@pytest.fixture
def clean_model_check() -> Iterator[None]:
    run_db(_reset())
    try:
        yield
    finally:
        run_db(_reset())


async def _row_counts() -> dict[str, int]:
    queries = {
        "workspaces": (
            "SELECT count(*) FROM workspaces WHERE id = :k",
            ids.MODEL_CHECK_WORKSPACE_ID,
        ),
        "connections": (
            "SELECT count(*) FROM connections WHERE id = :k",
            ids.MODEL_CHECK_CONNECTION_ID,
        ),
        "datasets": (
            "SELECT count(*) FROM datasets WHERE id = :k",
            ids.MODEL_CHECK_DATASET_ID,
        ),
        "users": ("SELECT count(*) FROM users WHERE id = :k", ids.MODEL_CHECK_USER_ID),
        "workspace_members": (
            "SELECT count(*) FROM workspace_members WHERE workspace_id = :k",
            ids.MODEL_CHECK_WORKSPACE_ID,
        ),
        "dataset_members": (
            "SELECT count(*) FROM dataset_members WHERE dataset_id = :k",
            ids.MODEL_CHECK_DATASET_ID,
        ),
    }
    counts: dict[str, int] = {}
    async with metadata_session() as session:
        for name, (sql, key) in queries.items():
            counts[name] = int(
                (await session.execute(text(sql), {"k": key})).scalar_one()
            )
    return counts


async def _table_xmins() -> list[str]:
    conn = await asyncpg.connect(
        **metadata_connect_kwargs(make_url(get_settings().database_url))
    )
    try:
        rows = await conn.fetch(
            "SELECT DISTINCT xmin::text AS x"
            f" FROM {quoted_relation(ids.MODEL_CHECK_SCHEMA)} ORDER BY 1"
        )
        return [row["x"] for row in rows]
    finally:
        await conn.close()


async def _stored_secret() -> tuple[bytes, bytes]:
    async with metadata_session() as session:
        row = (
            await session.execute(
                text(
                    "SELECT password_ciphertext, password_nonce"
                    " FROM connections WHERE id = :c"
                ),
                {"c": ids.MODEL_CHECK_CONNECTION_ID},
            )
        ).one()
    return bytes(row[0]), bytes(row[1])


def test_setup_is_idempotent_and_does_not_reload_rows(clean_model_check: None) -> None:
    first = run_db(setup_model_check())
    xmins = run_db(_table_xmins())
    secret = run_db(_stored_secret())

    second = run_db(setup_model_check())

    assert first.table_rows == second.table_rows == ROW_COUNT
    assert second.table_action == "unchanged"
    assert run_db(_table_xmins()) == xmins, "the rows were reloaded"
    assert run_db(_stored_secret()) != secret, "the reader password was not rotated"
    assert run_db(_row_counts()) == {
        "workspaces": 1,
        "connections": 1,
        "datasets": 1,
        "users": 1,
        "workspace_members": 1,
        "dataset_members": 1,
    }


def test_setup_reloads_rows_that_differ(clean_model_check: None) -> None:
    run_db(setup_model_check())

    async def drop_one_row() -> None:
        conn = await asyncpg.connect(
            **metadata_connect_kwargs(make_url(get_settings().database_url))
        )
        try:
            await conn.execute(
                f"DELETE FROM {quoted_relation(ids.MODEL_CHECK_SCHEMA)}"
                f" WHERE id = (SELECT id FROM {quoted_relation(ids.MODEL_CHECK_SCHEMA)}"
                f" LIMIT 1)"
            )
        finally:
            await conn.close()

    run_db(drop_one_row())
    report = run_db(setup_model_check())

    assert report.table_action == "loaded"
    assert report.table_rows == ROW_COUNT


def test_reader_role_selects_through_the_stored_connection(
    clean_model_check: None,
) -> None:
    run_db(setup_model_check())

    async def read_through_connection() -> tuple[int, ValidationStatus]:
        async with metadata_session() as session:
            row = (
                await session.execute(
                    text(
                        "SELECT host, port, database_name, username,"
                        " password_ciphertext, password_nonce, password_key_version"
                        " FROM connections WHERE id = :c"
                    ),
                    {"c": ids.MODEL_CHECK_CONNECTION_ID},
                )
            ).one()
        blob = EncryptedBlob(bytes(row[4]), bytes(row[5]), row[6])
        password = (
            CredentialVault().decrypt(ids.MODEL_CHECK_WORKSPACE_ID, blob).decode()
        )
        target = ConnectionTarget(
            host=row[0],
            port=row[1],
            database_name=row[2],
            username=row[3],
            password=password,
        )
        verdict = await ConnectionValidator().validate(target)
        conn = await asyncpg.connect(
            host=row[0], port=row[1], database=row[2], user=row[3], password=password
        )
        try:
            count = await conn.fetchval(
                f"SELECT count(*) FROM {quoted_relation(ids.MODEL_CHECK_SCHEMA)}"
            )
            with pytest.raises(asyncpg.PostgresError):
                await conn.execute(
                    f"DELETE FROM {quoted_relation(ids.MODEL_CHECK_SCHEMA)}"
                )
        finally:
            await conn.close()
        return int(count), verdict.status

    count, status = run_db(read_through_connection())

    assert count == ROW_COUNT
    assert status is ValidationStatus.OK


def test_dataset_is_chat_ready_on_the_built_in_table(clean_model_check: None) -> None:
    run_db(setup_model_check())

    async def read_dataset() -> Any:
        async with metadata_session() as session:
            return (
                await session.execute(
                    text(
                        "SELECT schema_name, table_name, configurator_state,"
                        " admin_only,"
                        " soft_deleted_at, connection_id FROM datasets WHERE id = :d"
                    ),
                    {"d": ids.MODEL_CHECK_DATASET_ID},
                )
            ).one()

    row = run_db(read_dataset())

    assert row.schema_name == ids.MODEL_CHECK_SCHEMA
    assert row.table_name == TABLE
    assert row.configurator_state == "ready"
    assert row.admin_only is False
    assert row.soft_deleted_at is None
    assert row.connection_id == ids.MODEL_CHECK_CONNECTION_ID


def test_system_workspace_is_never_listed_to_an_ordinary_user(
    clean_model_check: None,
) -> None:
    run_db(setup_model_check())
    run_db(
        _meta_execute(
            [
                (
                    "INSERT INTO users (id, email, display_name, hashed_password)"
                    " VALUES (:u, :e, 'Ordinary', 'x')",
                    {"u": ORDINARY_USER, "e": f"ordinary-{ORDINARY_USER.hex}@mc.test"},
                ),
                (
                    "INSERT INTO workspaces (id, name, slug, tagging)"
                    " VALUES (:ws, 'Ordinary Co', :slug, 'internal')",
                    {
                        "ws": ORDINARY_WORKSPACE,
                        "slug": f"ordinary-{ORDINARY_WORKSPACE.hex}",
                    },
                ),
                (
                    "INSERT INTO workspace_members (workspace_id, user_id, role)"
                    " VALUES (:ws, :u, 'member')",
                    {"ws": ORDINARY_WORKSPACE, "u": ORDINARY_USER},
                ),
            ]
        )
    )

    memberships = run_db(list_memberships_for_user(ORDINARY_USER))
    assert [m.workspace_id for m in memberships] == [ORDINARY_WORKSPACE]

    with pytest.raises(SessionInvalidError) as denied:
        run_db(resolve_session_context(ORDINARY_USER, ids.MODEL_CHECK_WORKSPACE_ID))
    assert denied.value.code is SessionInvalidCode.MEMBERSHIP_REVOKED

    client = TestClient(create_app())
    client.cookies.set(
        SESSION_COOKIE_NAME,
        encode_session_cookie(
            SessionData(user_id=ORDINARY_USER, workspace_id=ORDINARY_WORKSPACE),
            secret=get_settings().etchbi_session_secret,
        ),
    )
    response = client.get("/api/auth/memberships")
    assert response.status_code == 200
    assert str(ids.MODEL_CHECK_WORKSPACE_ID) not in response.text


def test_internal_session_resolves_as_a_chat_capable_member(
    clean_model_check: None,
) -> None:
    run_db(setup_model_check())

    name, value = run_db(mint_model_check_session())

    assert name == SESSION_COOKIE_NAME
    session = decode_session_cookie(value, secret=get_settings().etchbi_session_secret)
    assert session.user_id == ids.MODEL_CHECK_USER_ID
    assert session.workspace_id == ids.MODEL_CHECK_WORKSPACE_ID
    context = run_db(
        resolve_session_context(ids.MODEL_CHECK_USER_ID, ids.MODEL_CHECK_WORKSPACE_ID)
    )
    assert str(context.role) == "member"
    assert "chat_dataset" in {str(c) for c in context.capabilities}


def test_minting_before_setup_fails_with_a_typed_error(clean_model_check: None) -> None:
    with pytest.raises(SessionInvalidError):
        run_db(mint_model_check_session())


def test_stored_connection_points_at_the_metadata_database_as_the_reader(
    clean_model_check: None,
) -> None:
    run_db(setup_model_check())

    stored = run_db(
        connections_storage.get(
            ids.MODEL_CHECK_WORKSPACE_ID, ids.MODEL_CHECK_CONNECTION_ID
        )
    )

    assert stored is not None
    assert stored.username == ids.reader_role_for(stored.database_name)
    assert stored.database_name == make_url(get_settings().database_url).database
    assert stored.password


def test_each_database_gets_its_own_reader_role() -> None:
    first = ids.reader_role_for("etchbi")
    assert first == ids.reader_role_for("etchbi")
    assert first != ids.reader_role_for("etchbi_test")
    assert first.startswith(ids.MODEL_CHECK_READER_ROLE)
    assert len(first) <= 63
