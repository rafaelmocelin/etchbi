from __future__ import annotations

import asyncio
import uuid
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.models.schema import WorkspaceRole
from backend.permissions.decorators import require_capability
from backend.permissions.resolver import Capability, Role, has_capability, resolve
from backend.shared.db import get_engine, metadata_session
from backend.shared.errors import PermissionDenied, SessionInvalidError

# ---------------------------------------------------------------------------
# Unit tests — enums, matrix, has_capability
# ---------------------------------------------------------------------------


def test_capability_enum_has_thirteen_values() -> None:
    assert len(Capability) == 14


def test_role_enum_has_three_values() -> None:
    assert set(Role) == {Role.ADMIN, Role.MEMBER, Role.VIEWER}


def test_role_is_workspace_role_alias() -> None:
    """Role should be the same enum as WorkspaceRole to prevent drift."""
    assert Role is WorkspaceRole


# fmt: off
@pytest.mark.parametrize("role, capability, expected", [
    # Admin has every capability
    (Role.ADMIN, Capability.MANAGE_WORKSPACE,   True),
    (Role.ADMIN, Capability.MANAGE_CONNECTIONS, True),
    (Role.ADMIN, Capability.VIEW_CONNECTIONS,   True),
    (Role.ADMIN, Capability.MANAGE_DATASETS,    True),
    (Role.ADMIN, Capability.VIEW_DATASET,       True),
    (Role.ADMIN, Capability.VIEW_TRACE,         True),
    (Role.ADMIN, Capability.CHAT_DATASET,        True),
    (Role.ADMIN, Capability.PIN_CREATE,          True),
    (Role.ADMIN, Capability.DASHBOARD_EDIT,      True),
    (Role.ADMIN, Capability.DASHBOARD_VIEW,      True),
    (Role.ADMIN, Capability.VIEW_AUDIT_LOG,      True),
    (Role.ADMIN, Capability.VIEW_OPERATIONS,     True),
    (Role.ADMIN, Capability.RUN_CONFIGURATOR,    True),
    (Role.ADMIN, Capability.EDIT_SEMANTIC_LAYER, True),
    # Member can use datasets and dashboards but cannot manage or audit
    (Role.MEMBER, Capability.MANAGE_WORKSPACE,   False),
    (Role.MEMBER, Capability.MANAGE_CONNECTIONS, False),
    (Role.MEMBER, Capability.VIEW_CONNECTIONS,   True),
    (Role.MEMBER, Capability.MANAGE_DATASETS,    False),
    (Role.MEMBER, Capability.VIEW_DATASET,       True),
    (Role.MEMBER, Capability.VIEW_TRACE,         False),
    (Role.MEMBER, Capability.CHAT_DATASET,       True),
    (Role.MEMBER, Capability.PIN_CREATE,          True),
    (Role.MEMBER, Capability.DASHBOARD_EDIT,      True),
    (Role.MEMBER, Capability.DASHBOARD_VIEW,      True),
    (Role.MEMBER, Capability.VIEW_AUDIT_LOG,     False),
    (Role.MEMBER, Capability.VIEW_OPERATIONS,     False),
    (Role.MEMBER, Capability.RUN_CONFIGURATOR,    False),
    (Role.MEMBER, Capability.EDIT_SEMANTIC_LAYER, False),
    # Viewer is read-only: can see datasets and dashboards only
    (Role.VIEWER, Capability.MANAGE_WORKSPACE,   False),
    (Role.VIEWER, Capability.MANAGE_CONNECTIONS, False),
    (Role.VIEWER, Capability.VIEW_CONNECTIONS,   True),
    (Role.VIEWER, Capability.MANAGE_DATASETS,    False),
    (Role.VIEWER, Capability.VIEW_DATASET,       True),
    (Role.VIEWER, Capability.VIEW_TRACE,         False),
    (Role.VIEWER, Capability.CHAT_DATASET,        False),
    (Role.VIEWER, Capability.PIN_CREATE,          False),
    (Role.VIEWER, Capability.DASHBOARD_EDIT,      False),
    (Role.VIEWER, Capability.DASHBOARD_VIEW,      True),
    (Role.VIEWER, Capability.VIEW_AUDIT_LOG,      False),
    (Role.VIEWER, Capability.VIEW_OPERATIONS,     False),
    (Role.VIEWER, Capability.RUN_CONFIGURATOR,    False),
    (Role.VIEWER, Capability.EDIT_SEMANTIC_LAYER, False),
])
# fmt: on
def test_role_capability_matrix(
    role: Role, capability: Capability, expected: bool
) -> None:
    assert has_capability(role, capability) == expected


# ---------------------------------------------------------------------------
# DB integration tests — resolve() reads workspace_members
# ---------------------------------------------------------------------------


def run_resolve_test(body):
    async def runner():
        get_engine.cache_clear()
        try:
            await body()
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    asyncio.run(runner())


async def _seed(workspace_id: uuid.UUID, user_id: uuid.UUID, role: str | None) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces"
                " (id, name, slug, tagging)"
                " VALUES (:id, 'T', 'T', 'internal')"
            ),
            {"id": workspace_id},
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'T', 'x')"
            ),
            {"id": user_id, "email": f"{user_id}@test.com"},
        )
        if role is not None:
            await session.execute(
                text(
                    "INSERT INTO workspace_members (workspace_id, user_id, role)"
                    " VALUES (:ws, :u, :role)"
                ),
                {"ws": workspace_id, "u": user_id, "role": role},
            )
        await session.commit()


async def _cleanup(workspace_id: uuid.UUID, user_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM workspace_members WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :id"), {"id": workspace_id}
        )
        await session.execute(
            text("DELETE FROM users WHERE id = :id"), {"id": user_id}
        )
        await session.commit()


def test_non_member_gets_false_for_every_capability() -> None:
    async def scenario() -> None:
        ws_id = uuid.uuid4()
        u_id = uuid.uuid4()
        await _seed(ws_id, u_id, role=None)
        try:
            for cap in Capability:
                result = await resolve(ws_id, u_id, cap)
                assert result is False, f"Expected False for non-member / {cap}"
        finally:
            await _cleanup(ws_id, u_id)

    run_resolve_test(scenario)


def test_resolve_respects_admin_role() -> None:
    async def scenario() -> None:
        ws_id = uuid.uuid4()
        u_id = uuid.uuid4()
        await _seed(ws_id, u_id, role="admin")
        try:
            for cap in Capability:
                result = await resolve(ws_id, u_id, cap)
                assert result is True, f"Admin should have {cap}"
        finally:
            await _cleanup(ws_id, u_id)

    run_resolve_test(scenario)


def test_resolve_respects_viewer_role() -> None:
    async def scenario() -> None:
        ws_id = uuid.uuid4()
        u_id = uuid.uuid4()
        await _seed(ws_id, u_id, role="viewer")
        try:
            assert await resolve(ws_id, u_id, Capability.VIEW_DATASET) is True
            assert await resolve(ws_id, u_id, Capability.DASHBOARD_VIEW) is True
            assert await resolve(ws_id, u_id, Capability.CHAT_DATASET) is False
            assert await resolve(ws_id, u_id, Capability.VIEW_CONNECTIONS) is True
            assert await resolve(ws_id, u_id, Capability.MANAGE_WORKSPACE) is False
        finally:
            await _cleanup(ws_id, u_id)

    run_resolve_test(scenario)


# ---------------------------------------------------------------------------
# Decorator tests — require_capability FastAPI dependency
# ---------------------------------------------------------------------------


def _make_app_with_protected_route(cap: Capability) -> FastAPI:
    """Build a minimal FastAPI app with a route protected by require_capability."""

    app = FastAPI()

    @app.exception_handler(PermissionDenied)
    async def _permission_denied_handler(request, exc):
        from fastapi.responses import JSONResponse

        return JSONResponse(status_code=403, content={"detail": str(exc)})

    @app.exception_handler(SessionInvalidError)
    async def _session_invalid_handler(request, exc):
        from fastapi.responses import JSONResponse

        # Mirrors the shape of the app-level handler in `backend/api/app.py`
        # closely enough to exercise the same contract (typed code, 401)
        # without pulling in the full app (cookie clearing is that handler's
        # own, separately covered concern).
        return JSONResponse(
            status_code=401,
            content={"code": exc.code.value, "detail": str(exc)},
        )

    @app.get("/workspaces/{workspace_id}/test", dependencies=[require_capability(cap)])
    async def protected_route(workspace_id: uuid.UUID) -> dict[str, str]:
        return {"status": "ok"}

    return app


def test_require_capability_allows_authorized_user() -> None:
    """An active member whose role carries the capability succeeds.

    UX-016 split `require_capability`'s single `resolve()` bool check into
    a role lookup (`resolve_role`) plus a `has_capability` check, so this
    (and the two tests below) now patch `resolve_role` — the function the
    dependency actually calls — rather than the now-unused `resolve` mock.
    """
    app = _make_app_with_protected_route(Capability.VIEW_DATASET)

    import backend.permissions.decorators as dec_mod

    original = dec_mod.resolve_role
    dec_mod.resolve_role = AsyncMock(return_value=Role.MEMBER)

    try:
        client = TestClient(app)
        ws_id = uuid.uuid4()
        user_id = uuid.uuid4()

        # Simulate auth middleware setting user_id on request state
        @app.middleware("http")
        async def inject_user_id(request, call_next):
            request.state.user_id = user_id
            return await call_next(request)

        resp = client.get(f"/workspaces/{ws_id}/test")
        assert resp.status_code == 200
    finally:
        dec_mod.resolve_role = original


def test_require_capability_rejects_active_member_without_capability() -> None:
    """An ACTIVE member whose role lacks the capability still gets a plain
    403 `PermissionDenied` — the ordinary, legitimate denial UX-016 is
    careful not to weaken. `Role.VIEWER` stands in for "a real membership
    row exists," distinguishing this from the no-membership-at-all case
    covered by `test_require_capability_rejects_revoked_membership` below.
    """
    app = _make_app_with_protected_route(Capability.MANAGE_WORKSPACE)

    import backend.permissions.decorators as dec_mod

    original = dec_mod.resolve_role
    dec_mod.resolve_role = AsyncMock(return_value=Role.VIEWER)

    try:
        client = TestClient(app)
        ws_id = uuid.uuid4()
        user_id = uuid.uuid4()

        @app.middleware("http")
        async def inject_user_id(request, call_next):
            request.state.user_id = user_id
            return await call_next(request)

        resp = client.get(f"/workspaces/{ws_id}/test")
        assert resp.status_code == 403
        assert "Missing capability" in resp.json()["detail"]
    finally:
        dec_mod.resolve_role = original


def test_require_capability_rejects_revoked_membership() -> None:
    """UX-016's actual widening: no active `workspace_members` row at all
    (`resolve_role` returning `None`) is a dead session, not an ordinary
    capability denial — it must raise the typed 401
    (`code: "membership_revoked"`), never the plain 403 this used to return
    before `require_capability` could tell the two cases apart.
    """
    app = _make_app_with_protected_route(Capability.VIEW_DATASET)

    import backend.permissions.decorators as dec_mod

    original = dec_mod.resolve_role
    dec_mod.resolve_role = AsyncMock(return_value=None)

    try:
        client = TestClient(app)
        ws_id = uuid.uuid4()
        user_id = uuid.uuid4()

        @app.middleware("http")
        async def inject_user_id(request, call_next):
            request.state.user_id = user_id
            return await call_next(request)

        resp = client.get(f"/workspaces/{ws_id}/test")
        assert resp.status_code == 401
        assert resp.json()["code"] == "membership_revoked"
    finally:
        dec_mod.resolve_role = original


def test_require_capability_rejects_unauthenticated_request() -> None:
    """When request.state.user_id is missing, the request should be 403."""
    app = _make_app_with_protected_route(Capability.VIEW_DATASET)

    import backend.permissions.decorators as dec_mod

    original = dec_mod.resolve_role
    dec_mod.resolve_role = AsyncMock(return_value=Role.ADMIN)

    try:
        client = TestClient(app)
        ws_id = uuid.uuid4()

        # No middleware注入 user_id — simulates unauthenticated request
        resp = client.get(f"/workspaces/{ws_id}/test")
        assert resp.status_code == 403
        assert "Unauthenticated" in resp.json()["detail"]
    finally:
        dec_mod.resolve_role = original


def test_require_capability_returns_depends() -> None:
    """require_capability returns a Depends"
    """
    dep = require_capability(Capability.CHAT_DATASET)
    assert isinstance(dep, object)  # Depends is a params object
    assert hasattr(dep, "dependency")
