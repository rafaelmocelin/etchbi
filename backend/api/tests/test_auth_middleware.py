from __future__ import annotations

import uuid

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from backend.auth.session_cookie import SessionData, encode_session_cookie
from backend.shared.config import get_settings


def _assert_typed_session_invalid_response(response) -> None:
    assert response.status_code == 401
    assert response.json() == {
        "code": "session_invalid",
        "detail": "Not authenticated",
        "other_workspaces": [],
    }
    set_cookie = response.headers["set-cookie"].lower()
    assert "etchbi_session=" in set_cookie
    assert "max-age=0" in set_cookie


def _make_app() -> FastAPI:
    from backend.api.middleware.auth import (
        AuthContextMiddleware,
        require_workspace_scope,
    )

    app = FastAPI()
    app.add_middleware(AuthContextMiddleware)

    @app.get("/api/context")
    async def context(request: Request) -> dict[str, str]:
        return {
            "user_id": str(request.state.user_id),
            "workspace_id": str(request.state.workspace_id),
        }

    @app.post("/api/auth/login")
    async def login() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/api/workspaces/{workspace_id}/dashboards/{dashboard_id}")
    async def public_dashboard(
        workspace_id: uuid.UUID,
        dashboard_id: uuid.UUID,
        request: Request,
    ) -> dict[str, str | None]:
        del request
        return {
            "workspace_id": str(workspace_id),
            "dashboard_id": str(dashboard_id),
        }

    @app.get(
        "/api/workspaces/{workspace_id}/guarded",
        dependencies=[require_workspace_scope()],
    )
    async def guarded(workspace_id: uuid.UUID) -> dict[str, str]:
        return {"workspace_id": str(workspace_id)}

    return app


def test_auth_middleware_reads_explicit_headers(monkeypatch) -> None:
    monkeypatch.delenv("ETCHBI_BOOTSTRAP_USER_ID", raising=False)
    monkeypatch.delenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", raising=False)
    get_settings.cache_clear()

    try:
        client = TestClient(_make_app())
        user_id = uuid.uuid4()
        workspace_id = uuid.uuid4()

        response = client.get(
            "/api/context",
            headers={
                "x-user-id": str(user_id),
                "x-workspace-id": str(workspace_id),
            },
        )

        assert response.status_code == 200
        assert response.json() == {
            "user_id": str(user_id),
            "workspace_id": str(workspace_id),
        }
    finally:
        get_settings.cache_clear()


def test_auth_middleware_ignores_explicit_headers_outside_dev(monkeypatch) -> None:
    monkeypatch.setenv("ETCHBI_ENVIRONMENT", "production")
    monkeypatch.setenv("ETCHBI_SESSION_SECRET", "production-test-session-secret")
    monkeypatch.setenv("KMS_MASTER_KEY", "f" * 64)
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()

    try:
        client = TestClient(_make_app())
        response = client.get(
            "/api/context",
            headers={
                "x-user-id": str(uuid.uuid4()),
                "x-workspace-id": str(uuid.uuid4()),
            },
        )

        _assert_typed_session_invalid_response(response)
    finally:
        get_settings.cache_clear()


def test_auth_middleware_falls_back_to_bootstrap_env(monkeypatch) -> None:
    user_id = uuid.uuid4()
    workspace_id = uuid.uuid4()
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", str(user_id))
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", str(workspace_id))
    get_settings.cache_clear()

    try:
        client = TestClient(_make_app())

        response = client.get("/api/context")

        assert response.status_code == 200
        assert response.json() == {
            "user_id": str(user_id),
            "workspace_id": str(workspace_id),
        }
    finally:
        get_settings.cache_clear()


def test_auth_middleware_ignores_bootstrap_env_outside_dev(monkeypatch) -> None:
    monkeypatch.setenv("ETCHBI_ENVIRONMENT", "production")
    monkeypatch.setenv("ETCHBI_SESSION_SECRET", "production-test-session-secret")
    monkeypatch.setenv("KMS_MASTER_KEY", "f" * 64)
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", str(uuid.uuid4()))
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", str(uuid.uuid4()))
    get_settings.cache_clear()

    try:
        client = TestClient(_make_app())
        response = client.get("/api/context")

        _assert_typed_session_invalid_response(response)
    finally:
        get_settings.cache_clear()


def test_auth_middleware_reads_signed_cookie_before_bootstrap_env(monkeypatch) -> None:
    cookie_user_id = uuid.uuid4()
    cookie_workspace_id = uuid.uuid4()
    bootstrap_user_id = uuid.uuid4()
    bootstrap_workspace_id = uuid.uuid4()
    monkeypatch.setenv("ETCHBI_SESSION_SECRET", "test-session-secret")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", str(bootstrap_user_id))
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", str(bootstrap_workspace_id))
    get_settings.cache_clear()

    try:
        client = TestClient(_make_app())
        cookie = encode_session_cookie(
            SessionData(
                user_id=cookie_user_id,
                workspace_id=cookie_workspace_id,
            ),
            secret="test-session-secret",
        )
        client.cookies.set("etchbi_session", cookie)

        response = client.get("/api/context")

        assert response.status_code == 200
        assert response.json() == {
            "user_id": str(cookie_user_id),
            "workspace_id": str(cookie_workspace_id),
        }
    finally:
        get_settings.cache_clear()


def test_auth_middleware_uses_signed_cookie_instead_of_spoofed_headers_outside_dev(
    monkeypatch,
) -> None:
    cookie_user_id = uuid.uuid4()
    cookie_workspace_id = uuid.uuid4()
    cookie = encode_session_cookie(
        SessionData(user_id=cookie_user_id, workspace_id=cookie_workspace_id),
        secret="production-test-session-secret",
    )
    monkeypatch.setenv("ETCHBI_ENVIRONMENT", "production")
    monkeypatch.setenv("ETCHBI_SESSION_SECRET", "production-test-session-secret")
    monkeypatch.setenv("KMS_MASTER_KEY", "f" * 64)
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()

    try:
        client = TestClient(_make_app())
        client.cookies.set("etchbi_session", cookie)
        response = client.get(
            "/api/context",
            headers={
                "x-user-id": str(uuid.uuid4()),
                "x-workspace-id": str(uuid.uuid4()),
            },
        )

        assert response.status_code == 200
        assert response.json() == {
            "user_id": str(cookie_user_id),
            "workspace_id": str(cookie_workspace_id),
        }
    finally:
        get_settings.cache_clear()


def test_auth_middleware_prefers_explicit_headers_over_cookie(monkeypatch) -> None:
    header_user_id = uuid.uuid4()
    header_workspace_id = uuid.uuid4()
    cookie = encode_session_cookie(
        SessionData(
            user_id=uuid.uuid4(),
            workspace_id=uuid.uuid4(),
        ),
        secret="test-session-secret",
    )
    monkeypatch.setenv("ETCHBI_SESSION_SECRET", "test-session-secret")
    monkeypatch.delenv("ETCHBI_BOOTSTRAP_USER_ID", raising=False)
    monkeypatch.delenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", raising=False)
    get_settings.cache_clear()

    try:
        client = TestClient(_make_app())
        client.cookies.set("etchbi_session", cookie)

        response = client.get(
            "/api/context",
            headers={
                "x-user-id": str(header_user_id),
                "x-workspace-id": str(header_workspace_id),
            },
        )

        assert response.status_code == 200
        assert response.json() == {
            "user_id": str(header_user_id),
            "workspace_id": str(header_workspace_id),
        }
    finally:
        get_settings.cache_clear()


def test_auth_middleware_rejects_requests_without_auth_context(monkeypatch) -> None:
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()

    try:
        client = TestClient(_make_app())

        response = client.get("/api/context")

        _assert_typed_session_invalid_response(response)
    finally:
        get_settings.cache_clear()


def test_auth_middleware_rejects_invalid_header_values(monkeypatch) -> None:
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()

    try:
        client = TestClient(_make_app())

        response = client.get(
            "/api/context",
            headers={
                "x-user-id": "not-a-uuid",
                "x-workspace-id": str(uuid.uuid4()),
            },
        )

        assert response.status_code == 401
        assert response.json() == {"detail": "Invalid auth context"}
    finally:
        get_settings.cache_clear()


def test_auth_middleware_returns_typed_error_and_clears_invalid_session_cookie(
    monkeypatch,
) -> None:
    monkeypatch.setenv("ETCHBI_ENVIRONMENT", "production")
    monkeypatch.setenv("ETCHBI_SESSION_SECRET", "production-test-session-secret")
    monkeypatch.setenv("KMS_MASTER_KEY", "f" * 64)
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()

    try:
        client = TestClient(_make_app())
        invalid_cookie = encode_session_cookie(
            SessionData(user_id=uuid.uuid4(), workspace_id=uuid.uuid4()),
            secret="different-test-session-secret",
        )
        client.cookies.set("etchbi_session", invalid_cookie)

        response = client.get("/api/context")

        _assert_typed_session_invalid_response(response)
    finally:
        get_settings.cache_clear()


def test_auth_middleware_leaves_login_available_without_session(monkeypatch) -> None:
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()

    try:
        client = TestClient(_make_app())

        response = client.post("/api/auth/login")

        assert response.status_code == 200
        assert response.json() == {"ok": True}
    finally:
        get_settings.cache_clear()


def test_workspace_scope_guard_rejects_mismatched_path(monkeypatch) -> None:
    user_id = uuid.uuid4()
    workspace_id = uuid.uuid4()
    other_workspace_id = uuid.uuid4()
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", str(user_id))
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", str(workspace_id))
    get_settings.cache_clear()

    try:
        client = TestClient(_make_app())

        response = client.get(f"/api/workspaces/{other_workspace_id}/guarded")

        assert response.status_code == 403
        assert response.json() == {
            "detail": "Workspace path does not match authenticated workspace"
        }
    finally:
        get_settings.cache_clear()


def test_a_share_token_never_lets_an_anonymous_request_through(monkeypatch) -> None:
    """A share link opens for a signed-in member only (ADR 0011, amended).

    Neither the token on a legacy dashboard route nor the dedicated public router
    is exempt from auth any more: without a session both get the usual 401, so a
    visitor is sent to sign in and comes back to the link.
    """
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()

    try:
        client = TestClient(_make_app())
        workspace_id = uuid.uuid4()
        dashboard_id = uuid.uuid4()

        legacy = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{dashboard_id}"
            "?share_token=test-token"
        )
        public = client.get("/api/public/dashboards/test-token")

        for response in (legacy, public):
            _assert_typed_session_invalid_response(response)
    finally:
        get_settings.cache_clear()


def test_a_signed_in_request_with_a_share_token_carries_its_session(
    monkeypatch,
) -> None:
    monkeypatch.setenv("ETCHBI_SESSION_SECRET", "test-session-secret")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()

    try:
        client = TestClient(_make_app())
        user_id = uuid.uuid4()
        workspace_id = uuid.uuid4()
        cookie = encode_session_cookie(
            SessionData(user_id=user_id, workspace_id=workspace_id),
            secret="test-session-secret",
        )
        client.cookies.set("etchbi_session", cookie)
        dashboard_id = uuid.uuid4()

        response = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{dashboard_id}"
            "?share_token=test-token",
        )

        assert response.status_code == 200
    finally:
        get_settings.cache_clear()


def test_share_requests_never_use_bootstrap_fallback(monkeypatch) -> None:
    """A share-link visitor must hold a real session: the dev bootstrap fallback
    must not elevate a share request, or an unauthenticated visitor could open
    the link as the bootstrap admin in local/dev environments."""
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", str(uuid.uuid4()))
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", str(uuid.uuid4()))
    get_settings.cache_clear()

    try:
        client = TestClient(_make_app())
        workspace_id = uuid.uuid4()
        dashboard_id = uuid.uuid4()

        legacy = client.get(
            f"/api/workspaces/{workspace_id}/dashboards/{dashboard_id}"
            "?share_token=test-token"
        )
        public = client.get("/api/public/dashboards/test-token")

        assert legacy.status_code == 401
        assert public.status_code == 401
    finally:
        get_settings.cache_clear()


def test_stale_cookie_does_not_prevent_a_fresh_login(monkeypatch) -> None:
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()
    try:
        client = TestClient(_make_app())
        response = client.post(
            "/api/auth/login", headers={"cookie": "etchbi_session=expired"}
        )
        assert response.status_code == 200
        assert response.json() == {"ok": True}
        assert "set-cookie" not in response.headers
    finally:
        get_settings.cache_clear()
