from __future__ import annotations

import asyncio
import uuid
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.permissions.dataset_access import (
    DatasetAccess,
    DatasetAccessResolution,
    require_dataset_access,
    resolve_dataset_access,
)
from backend.permissions.resolver import Role
from backend.shared.db import get_engine, metadata_session
from backend.shared.errors import PermissionDenied, SessionInvalidError


def run_dataset_access_test(body) -> None:
    async def runner() -> None:
        get_engine.cache_clear()
        try:
            await body()
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    asyncio.run(runner())


async def _seed_scenario(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    dataset_id: uuid.UUID,
    *,
    role: str | None,
    grant: tuple[bool, bool] | None,
    admin_only: bool = False,
) -> None:
    connection_id = uuid.uuid4()
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Permissions', 'permissions', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.execute(
            text(
                """
                INSERT INTO connections (
                    id,
                    workspace_id,
                    name,
                    host,
                    port,
                    database_name,
                    username,
                    password_ciphertext,
                    password_nonce,
                    password_key_version
                ) VALUES (
                    :id,
                    :workspace_id,
                    'Warehouse',
                    'warehouse.internal',
                    5432,
                    'analytics',
                    'readonly',
                    :password_ciphertext,
                    :password_nonce,
                    'v1'
                )
                """
            ),
            {
                "id": connection_id,
                "workspace_id": workspace_id,
                "password_ciphertext": b"ciphertext",
                "password_nonce": b"nonce",
            },
        )
        await session.execute(
            text(
                """
                INSERT INTO datasets (
                    id,
                    workspace_id,
                    connection_id,
                    schema_name,
                    table_name,
                    kind,
                    admin_only
                ) VALUES (
                    :dataset_id,
                    :workspace_id,
                    :connection_id,
                    'sales',
                    'orders',
                    'table',
                    :admin_only
                )
                """
            ),
            {
                "dataset_id": dataset_id,
                "workspace_id": workspace_id,
                "connection_id": connection_id,
                "admin_only": admin_only,
            },
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Permissions User', 'x')"
            ),
            {"id": user_id, "email": f"{user_id}@example.com"},
        )
        if role is not None:
            await session.execute(
                text(
                    "INSERT INTO workspace_members (workspace_id, user_id, role)"
                    " VALUES (:workspace_id, :user_id, :role)"
                ),
                {
                    "workspace_id": workspace_id,
                    "user_id": user_id,
                    "role": role,
                },
            )
        if grant is not None:
            await session.execute(
                text(
                    """
                    INSERT INTO dataset_members (
                        dataset_id,
                        user_id,
                        workspace_id,
                        can_view,
                        can_chat
                    ) VALUES (
                        :dataset_id,
                        :user_id,
                        :workspace_id,
                        :can_view,
                        :can_chat
                    )
                    """
                ),
                {
                    "dataset_id": dataset_id,
                    "user_id": user_id,
                    "workspace_id": workspace_id,
                    "can_view": grant[0],
                    "can_chat": grant[1],
                },
            )
        await session.commit()


async def _cleanup_scenario(workspace_id: uuid.UUID, user_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :workspace_id"),
            {"workspace_id": workspace_id},
        )
        await session.execute(
            text("DELETE FROM users WHERE id = :user_id"),
            {"user_id": user_id},
        )
        await session.commit()


@pytest.mark.parametrize(
    ("role", "grant", "access", "expected"),
    [
        (None, None, DatasetAccess.VIEW, False),
        ("admin", None, DatasetAccess.VIEW, True),
        ("admin", None, DatasetAccess.CHAT, True),
        ("member", None, DatasetAccess.VIEW, False),
        ("member", None, DatasetAccess.CHAT, False),
        ("member", (True, False), DatasetAccess.VIEW, True),
        ("member", (True, False), DatasetAccess.CHAT, False),
        ("member", (True, True), DatasetAccess.CHAT, True),
        ("member", (False, False), DatasetAccess.VIEW, False),
        ("viewer", None, DatasetAccess.VIEW, False),
        ("viewer", (True, False), DatasetAccess.VIEW, True),
        ("viewer", (True, True), DatasetAccess.CHAT, False),
    ],
)
def test_resolve_dataset_access_matches_role_grant_matrix(
    role: str | None,
    grant: tuple[bool, bool] | None,
    access: DatasetAccess,
    expected: bool,
) -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        user_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_scenario(
            workspace_id,
            user_id,
            dataset_id,
            role=role,
            grant=grant,
        )
        try:
            assert (
                await resolve_dataset_access(
                    workspace_id,
                    user_id,
                    dataset_id,
                    access,
                )
                is expected
            )
        finally:
            await _cleanup_scenario(workspace_id, user_id)

    run_dataset_access_test(scenario)


def test_resolve_dataset_access_denies_non_admins_for_admin_only_datasets() -> None:
    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        user_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_scenario(
            workspace_id,
            user_id,
            dataset_id,
            role="member",
            grant=(True, True),
            admin_only=True,
        )
        try:
            assert (
                await resolve_dataset_access(
                    workspace_id,
                    user_id,
                    dataset_id,
                    DatasetAccess.VIEW,
                )
                is False
            )
            assert (
                await resolve_dataset_access(
                    workspace_id,
                    user_id,
                    dataset_id,
                    DatasetAccess.CHAT,
                )
                is False
            )
        finally:
            await _cleanup_scenario(workspace_id, user_id)

    run_dataset_access_test(scenario)


def _make_app_with_protected_route(access: DatasetAccess) -> FastAPI:
    app = FastAPI()

    @app.exception_handler(PermissionDenied)
    async def _permission_denied_handler(request, exc):
        from fastapi.responses import JSONResponse

        return JSONResponse(status_code=403, content={"detail": str(exc)})

    @app.exception_handler(SessionInvalidError)
    async def _session_invalid_handler(request, exc):
        from fastapi.responses import JSONResponse

        # Mirrors the app-level handler's shape (typed code, 401) closely
        # enough to exercise the contract; cookie clearing is that handler's
        # own, separately covered concern.
        return JSONResponse(
            status_code=401,
            content={"code": exc.code.value, "detail": str(exc)},
        )

    @app.get(
        "/workspaces/{workspace_id}/datasets/{dataset_id}/test",
        dependencies=[require_dataset_access(access)],
    )
    async def protected_route(
        workspace_id: uuid.UUID,
        dataset_id: uuid.UUID,
    ) -> dict[str, str]:
        del workspace_id, dataset_id
        return {"status": "ok"}

    return app


def test_require_dataset_access_allows_authorized_user() -> None:
    """UX-016 split `require_dataset_access`'s single `resolve_dataset_access`
    bool check into `resolve_dataset_access_resolution` (role + granted), so
    this (and the two tests below) now patch that function — the one the
    dependency actually calls — rather than the now-unused
    `resolve_dataset_access` mock.
    """
    app = _make_app_with_protected_route(DatasetAccess.VIEW)

    import backend.permissions.dataset_access as access_module

    original = access_module.resolve_dataset_access_resolution
    access_module.resolve_dataset_access_resolution = AsyncMock(
        return_value=DatasetAccessResolution(role=Role.MEMBER, granted=True)
    )

    try:
        client = TestClient(app)
        workspace_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        user_id = uuid.uuid4()

        @app.middleware("http")
        async def inject_user_id(request, call_next):
            request.state.user_id = user_id
            return await call_next(request)

        response = client.get(f"/workspaces/{workspace_id}/datasets/{dataset_id}/test")
        assert response.status_code == 200
    finally:
        access_module.resolve_dataset_access_resolution = original


def test_require_dataset_access_rejects_active_member_without_grant() -> None:
    """An ACTIVE member (a real `workspace_members` row exists) who lacks the
    dataset-scoped grant still gets a plain 403 — the ordinary, legitimate
    denial UX-016 is careful not to weaken.
    """
    app = _make_app_with_protected_route(DatasetAccess.CHAT)

    import backend.permissions.dataset_access as access_module

    original = access_module.resolve_dataset_access_resolution
    access_module.resolve_dataset_access_resolution = AsyncMock(
        return_value=DatasetAccessResolution(role=Role.MEMBER, granted=False)
    )

    try:
        client = TestClient(app)
        workspace_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        user_id = uuid.uuid4()

        @app.middleware("http")
        async def inject_user_id(request, call_next):
            request.state.user_id = user_id
            return await call_next(request)

        response = client.get(f"/workspaces/{workspace_id}/datasets/{dataset_id}/test")
        assert response.status_code == 403
        assert response.json() == {"detail": "Missing dataset access: chat"}
    finally:
        access_module.resolve_dataset_access_resolution = original


def test_require_dataset_access_rejects_revoked_membership() -> None:
    """No active `workspace_members` row at all (`resolution.role is None`)
    is a dead session, not an ordinary dataset-access denial — it must raise
    the typed 401 (`code: "membership_revoked"`), never the plain 403 this
    used to return before `require_dataset_access` could tell the two cases
    apart.
    """
    app = _make_app_with_protected_route(DatasetAccess.VIEW)

    import backend.permissions.dataset_access as access_module

    original = access_module.resolve_dataset_access_resolution
    access_module.resolve_dataset_access_resolution = AsyncMock(
        return_value=DatasetAccessResolution(role=None, granted=False)
    )

    try:
        client = TestClient(app)
        workspace_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        user_id = uuid.uuid4()

        @app.middleware("http")
        async def inject_user_id(request, call_next):
            request.state.user_id = user_id
            return await call_next(request)

        response = client.get(f"/workspaces/{workspace_id}/datasets/{dataset_id}/test")
        assert response.status_code == 401
        assert response.json()["code"] == "membership_revoked"
    finally:
        access_module.resolve_dataset_access_resolution = original


def test_require_dataset_access_revoked_membership_reaches_privacy_safe_telemetry(
    monkeypatch,
) -> None:
    """A real-DB (unmocked) version of
    `test_require_dataset_access_rejects_revoked_membership` above: no
    `workspace_members` row is seeded at all, so
    `resolve_dataset_access_resolution`'s own query — not a mock — is what
    resolves `role=None`. Confirms the query itself distinguishes the two
    cases correctly, and that the denial event still fires for the
    membership-revoked branch with no entity identifier reaching it —
    mirroring the non-disclosure assertions in
    `backend/api/tests/test_pins_api.py`.
    """
    app = _make_app_with_protected_route(DatasetAccess.VIEW)

    async def scenario() -> None:
        workspace_id = uuid.uuid4()
        user_id = uuid.uuid4()
        dataset_id = uuid.uuid4()
        await _seed_scenario(
            workspace_id,
            user_id,
            dataset_id,
            role=None,
            grant=None,
        )
        try:
            denial_log = Mock()
            monkeypatch.setattr(
                "backend.permissions.denial_telemetry.logger.info",
                denial_log,
            )

            client = TestClient(app)

            @app.middleware("http")
            async def inject_user_id(request, call_next):
                request.state.user_id = user_id
                return await call_next(request)

            response = client.get(
                f"/workspaces/{workspace_id}/datasets/{dataset_id}/test"
            )
            assert response.status_code == 401
            assert response.json()["code"] == "membership_revoked"
            denial_log.assert_called_once_with(
                "conversation_authorization_denied",
                extra={
                    "authorization_action": "require_dataset_access:view",
                    "required_dataset_access": "view",
                    "required_workspace_capability": None,
                    "route_category": "route",
                },
            )
            serialized_log = str(denial_log.call_args)
            assert str(workspace_id) not in serialized_log
            assert str(user_id) not in serialized_log
            assert str(dataset_id) not in serialized_log
        finally:
            await _cleanup_scenario(workspace_id, user_id)

    run_dataset_access_test(scenario)
