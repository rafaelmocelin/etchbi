"""Personal credentials and live authorization with disposable synthetic members."""

import hashlib
from dataclasses import replace
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.api.app import create_app
from backend.api.tests.test_dashboards_api import (
    _cleanup,
    _cleanup_workspace_user,
    _seed,
    _seed_workspace_user,
    run_db,
)
from backend.auth.session_cookie import (
    SESSION_COOKIE_NAME,
    SessionData,
    encode_session_cookie,
)
from backend.shared.config import get_settings
from backend.shared.db import metadata_session
from backend.storage import mcp_access as access


@pytest.fixture
def identities(monkeypatch):
    for prefix in ("ETCHBI", "VITE"):
        for field in ("USER_ID", "WORKSPACE_ID"):
            monkeypatch.setenv(f"{prefix}_BOOTSTRAP_{field}", "")
    get_settings.cache_clear()
    ws, member, viewer, dataset = (uuid4() for _ in range(4))
    run_db(_seed(ws, member, uuid4(), dataset, role="member"))
    run_db(_seed_workspace_user(ws, viewer, role="viewer"))
    try:
        yield ws, member, viewer, dataset
    finally:
        run_db(_cleanup_workspace_user(viewer))
        run_db(_cleanup(ws, member))
        get_settings.cache_clear()


def sign_in(client, user_id, workspace_id):
    client.cookies.set(
        SESSION_COOKIE_NAME,
        encode_session_cookie(
            SessionData(user_id, workspace_id),
            secret=get_settings().etchbi_session_secret,
        ),
    )


def test_account_create_list_revoke(identities):
    ws, member, viewer, _ = identities
    client = TestClient(create_app())
    path = "/api/auth/mcp-tokens"
    assert client.get("/api/auth/session").status_code == 401
    assert client.post(path).status_code == 401
    sign_in(client, member, ws)
    created = client.post(path)
    assert created.status_code == 201
    assert created.headers["cache-control"] == "no-store"
    token_id, token = created.json()["id"], created.json()["token"]
    listed = client.get(path).json()
    assert len(listed) == 1
    assert set(listed[0]) == {"id", "created_at", "access"}
    assert listed[0]["access"] == created.json()["access"] == "read"
    assert listed[0]["id"] == token_id

    async def authenticate():
        async with metadata_session() as session:
            return await access.authenticate_token(session, token)

    principal = run_db(authenticate())
    assert principal == access.McpPrincipal(member, ws, UUID(token_id))
    sign_in(client, viewer, ws)
    assert client.get(path).json() == []
    denied = client.delete(f"{path}/{token_id}")
    missing = client.delete(f"{path}/{uuid4()}")
    assert denied.status_code == missing.status_code == 404
    assert denied.json() == missing.json()
    sign_in(client, member, ws)
    assert client.delete(f"{path}/{token_id}").status_code == 204
    assert client.get(path).json() == []
    assert run_db(authenticate()) is None

    async def verify_revoked():
        async with metadata_session() as session:
            with pytest.raises(access.McpAccessDenied):
                await access.require_current_principal(session, principal)
            with pytest.raises(access.McpAccessDenied):
                await access.require_dataset_access(session, principal, identities[3])

    run_db(verify_revoked())


def test_direct_reads_check_live_identity_role_and_grant(identities):
    ws, member, viewer, dataset = identities
    other_ws, other_admin, foreign_dataset = uuid4(), uuid4(), uuid4()
    run_db(_seed(other_ws, other_admin, uuid4(), foreign_dataset))

    async def check():
        async with metadata_session() as session:
            token_id, token = await access.create_token(session, member, ws)
            _, viewer_token = await access.create_token(session, viewer, ws)
            principal = await access.authenticate_token(session, token)
            other = await access.authenticate_token(session, viewer_token)
            assert principal and other
            assert await access.authenticate_token(session, "unknown") is None
            assert (
                await session.scalar(
                    text("SELECT digest FROM mcp_tokens WHERE id=:id"), {"id": token_id}
                )
                == hashlib.sha256(token.encode()).digest()
            )
            params = {"ws": ws, "user": member, "dataset": dataset}
            await session.execute(
                text("""
                INSERT INTO dataset_members (workspace_id,user_id,dataset_id,can_view)
                VALUES (:ws,:user,:dataset,true)
            """),
                params,
            )
            await access.require_dataset_access(session, principal, dataset)
            for denied in (
                other,
                replace(principal, user_id=viewer),
                replace(principal, workspace_id=other_ws),
            ):
                with pytest.raises(access.McpAccessDenied):
                    await access.require_dataset_access(session, denied, dataset)
            await session.execute(
                text("DELETE FROM dataset_members WHERE dataset_id=:dataset"), params
            )
            with pytest.raises(access.McpAccessDenied):
                await access.require_dataset_access(session, principal, dataset)
            await session.execute(
                text("UPDATE workspace_members SET role='admin' WHERE user_id=:user"),
                params,
            )
            await access.require_dataset_access(session, principal, dataset)
            for unknown in (foreign_dataset, uuid4()):
                with pytest.raises(access.McpAccessDenied, match="Resource not found"):
                    await access.require_dataset_access(session, principal, unknown)
            await session.execute(
                text("DELETE FROM workspace_members WHERE user_id=:user"), params
            )
            assert await access.authenticate_token(session, token) is None
            with pytest.raises(access.McpAccessDenied):
                await access.require_current_principal(session, principal)
            with pytest.raises(access.McpAccessDenied):
                await access.require_dataset_access(session, principal, dataset)

    try:
        run_db(check())
    finally:
        run_db(_cleanup(other_ws, other_admin))


def test_admin_only_dataset_is_hidden_from_granted_member_but_not_admin(identities):
    ws, member, viewer, dataset = identities

    async def check():
        async with metadata_session() as session:
            _, token = await access.create_token(session, member, ws)
            principal = await access.authenticate_token(session, token)
            assert principal
            params = {"ws": ws, "user": member, "dataset": dataset}
            await session.execute(
                text("""
                INSERT INTO dataset_members (workspace_id,user_id,dataset_id,can_view)
                VALUES (:ws,:user,:dataset,true)
            """),
                params,
            )
            await session.execute(
                text("UPDATE datasets SET admin_only=true WHERE id=:dataset"), params
            )
            with pytest.raises(access.McpAccessDenied, match="Resource not found"):
                await access.require_dataset_access(session, principal, dataset)
            await session.execute(
                text("UPDATE workspace_members SET role='admin' WHERE user_id=:user"),
                params,
            )
            await access.require_dataset_access(session, principal, dataset)

    run_db(check())


def test_token_creation_is_explicit_and_restricted_to_the_current_role(identities):
    ws, member, viewer, _ = identities
    client = TestClient(create_app())
    path = "/api/auth/mcp-tokens"
    sign_in(client, viewer, ws)
    for scope in ("analyze", "draft"):
        assert client.post(path, json={"access": scope}).status_code == 403
    assert client.get(path).json() == []
    assert client.post(path, json={}).json()["access"] == "read"

    sign_in(client, member, ws)
    for bad in [
        {"access": "publish"},
        {"access": True},
        {"access": "draft", "user_id": str(viewer)},
        {"scope": "analyze"},
    ]:
        assert client.post(path, json=bad).status_code == 422
    for scope in ("analyze", "draft"):
        created = client.post(path, json={"access": scope})
        assert created.status_code == 201
        assert created.json()["access"] == scope
        assert created.headers["cache-control"] == "no-store"
    assert [item["access"] for item in client.get(path).json()] == ["draft", "analyze"]


def test_analysis_requires_both_a_live_scoped_credential_and_chat_access(identities):
    ws, member, viewer, dataset = identities

    async def check():
        async with metadata_session() as session:

            async def issue(scope):
                _, value = await access.create_token(session, member, ws, access=scope)
                principal = await access.authenticate_token(session, value)
                assert principal and principal.access == scope
                return principal, value

            read, _ = await issue("read")
            analyze, _ = await issue("analyze")
            draft, token = await issue("draft")
            params = {"ws": ws, "user": member, "dataset": dataset}

            async def denied(principal, **options):
                with pytest.raises(access.McpAccessDenied):
                    await access.require_analysis_access(
                        session, principal, dataset, **options
                    )

            await denied(draft)
            await session.execute(
                text("""
                INSERT INTO dataset_members
                    (workspace_id,user_id,dataset_id,can_view,can_chat)
                VALUES (:ws,:user,:dataset,true,false)
                """),
                params,
            )
            await access.require_dataset_access(session, draft, dataset)
            await denied(analyze)
            await denied(draft, draft=True)
            await session.execute(
                text(
                    "UPDATE dataset_members SET can_chat=true WHERE dataset_id=:dataset"
                ),
                params,
            )
            await denied(read)
            await denied(replace(read, access="draft"))
            await denied(replace(draft, user_id=viewer))
            await denied(replace(draft, workspace_id=uuid4()))
            await denied(analyze, draft=True)
            await denied(replace(analyze, access="draft"), draft=True)
            await access.require_analysis_access(session, analyze, dataset)
            await access.require_analysis_access(session, draft, dataset)
            await access.require_analysis_access(session, draft, dataset, draft=True)
            await session.execute(
                text("UPDATE datasets SET admin_only=true WHERE id=:dataset"), params
            )
            await denied(draft, draft=True)
            await session.execute(
                text("UPDATE workspace_members SET role='admin' WHERE user_id=:user"),
                params,
            )
            await access.require_analysis_access(session, draft, dataset, draft=True)
            await denied(read)
            with pytest.raises(access.McpAccessDenied):
                await access.require_analysis_access(
                    session, draft, uuid4(), draft=True
                )
            await session.execute(
                text("UPDATE datasets SET admin_only=false WHERE id=:dataset"), params
            )
            await session.execute(
                text("UPDATE workspace_members SET role='viewer' WHERE user_id=:user"),
                params,
            )
            assert await access.authenticate_token(session, token) == replace(
                draft, access="read"
            )
            await access.require_dataset_access(session, draft, dataset)
            await denied(draft)
            await denied(draft, draft=True)
            await session.execute(
                text("UPDATE workspace_members SET role='member' WHERE user_id=:user"),
                params,
            )
            assert await access.revoke_token(session, member, ws, draft.token_id)
            await denied(draft, draft=True)
            assert await access.authenticate_token(session, token) is None

    run_db(check())
