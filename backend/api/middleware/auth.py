from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import cast

from fastapi import Depends, HTTPException, Request, status
from fastapi.params import Depends as DependsParam
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response

from backend.auth.session_context import resolve_session_context
from backend.auth.session_cookie import (
    SESSION_COOKIE_NAME,
    InvalidSessionCookie,
    SessionData,
    clear_session_cookie,
    decode_session_cookie,
)
from backend.shared.config import Settings, get_settings
from backend.shared.errors import SessionInvalidCode, SessionInvalidError
from backend.storage.browser_sessions import browser_access

__all__ = [
    "AuthContextMiddleware",
    "require_active_session",
    "check_browser_membership",
    "require_workspace_scope",
]

MCP_PATH = "/mcp"
AUTH_HEADER_USER_ID = "x-user-id"
AUTH_HEADER_WORKSPACE_ID = "x-workspace-id"
PUBLIC_API_PATHS = frozenset(
    {
        "/api/auth/login",
        "/api/auth/reset-password",
        "/api/auth/security/replace-backup-codes",
        "/api/auth/logout",
        "/api/auth/session",
        "/api/auth/invitations/accept",
        "/api/setup/status",
        "/api/setup",
    }
)

# The share-link router (backend/api/routes/public_dashboards.py) lives entirely
# under this prefix. Every GET beneath it resolves its own Workspace/Dashboard
# from an opaque share token, and then requires a signed-in member of that
# Workspace (ADR 0011, amended 2026-10-01): nothing under it is anonymous.
# `public_dashboards.py` imports this constant back (safe direction: this module
# has no dependency on it), so the router's own path and the response headers
# below can never drift apart.
PUBLIC_DASHBOARDS_PATH_PREFIX = "/api/public/dashboards"

# Response headers for the share-link surface. The share token is a bearer
# credential that travels IN THE URL — in the path on the share router, and
# in the query string on the legacy route — so the usual browser leak paths
# apply and are worth closing explicitly:
#
# - ``no-store`` keeps a shared or intermediary cache from retaining one
#   tenant's dashboard against a URL that itself contains the credential.
# - ``no-referrer`` stops the token leaving via the Referer header when the
#   rendered page later requests any third-party resource. This is the one
#   that matters most, because a token in a path is otherwise handed to every
#   outbound request the page makes.
# - ``noindex, nofollow`` keeps a link that someone pastes somewhere public
#   out of search indexes. A share link is unguessable, not secret-forever.
PRIVATE_RESPONSE_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Robots-Tag": "noindex, nofollow",
}


class PrivateResponseHeadersMiddleware(BaseHTTPMiddleware):
    """Keep credentials and workspace responses private, including denials."""

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        response = await call_next(request)
        path = request.url.path.rstrip("/")
        if (
            path.startswith(("/api/", "/mcp/oauth/"))
            or path in {MCP_PATH, "/accept-invite", "/connect/assistant"}
            or "share_token" in request.query_params
            or "token" in request.query_params
        ):
            response.headers.update(PRIVATE_RESPONSE_HEADERS)
        if path == "/connect/assistant":
            response.headers["Content-Security-Policy"] = "frame-ancestors 'none'"
        return response


class AuthContextMiddleware(BaseHTTPMiddleware):
    """Temporary auth shim for Phase 1.

    The contract is that downstream code reads ``request.state.user_id`` and
    ``request.state.workspace_id``. Real session auth can replace this
    middleware later without changing those consumers.
    """

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        if request.url.path == MCP_PATH:
            # The MCP endpoint authenticates its own bearer credential and must
            # never see a browser session, bootstrap identity or identity headers.
            return await call_next(request)
        settings = get_settings()
        try:
            user_id, workspace_id = _resolve_auth_context(request, settings=settings)
        except SessionInvalidError as exc:
            if _requires_auth(request) or request.url.path == "/api/auth/session":
                return _session_invalid_response(exc, settings=settings)
            # A stale cookie must not block the sign-in page or a new login.
            # Enter public routes without identity or bootstrap fallback. Leave
            # any replacement cookie on the route's response untouched.
            return await call_next(request)
        except HTTPException as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"detail": exc.detail},
            )

        if user_id is not None:
            request.state.user_id = user_id
        if workspace_id is not None:
            request.state.workspace_id = workspace_id

        if _requires_auth(request) and (user_id is None or workspace_id is None):
            return _session_invalid_response(
                SessionInvalidError(
                    SessionInvalidCode.SESSION_INVALID,
                    "Not authenticated",
                ),
                settings=settings,
            )

        return await call_next(request)


async def check_browser_membership(request: Request) -> None:
    """A signed cookie for a former membership cannot authorize its replacement.

    Run before all private API handlers, including share reads, exports,
    consent and workspace switching. Missing memberships retain the existing
    scoped denials and recovery rules (including switching to another active
    workspace). Public login and invitation acceptance can replace the cookie.
    """
    cookie: SessionData | None = getattr(request.state, "browser_session", None)
    if cookie is None or not (
        _requires_auth(request) or request.url.path == "/api/auth/session"
    ):
        return
    joined, signed_out = await browser_access(
        cookie.user_id, cookie.workspace_id, cookie.session_id, cookie.auth_version
    )
    if signed_out:
        raise SessionInvalidError(
            SessionInvalidCode.SESSION_INVALID,
            "This session ended. Sign in again.",
        )
    if joined is not None and not cookie.matches_membership(joined):
        raise SessionInvalidError(
            SessionInvalidCode.SESSION_INVALID,
            "This workspace membership changed. Sign in again.",
        )


def require_workspace_scope() -> DependsParam:
    async def dependency(workspace_id: uuid.UUID, request: Request) -> None:
        request_workspace_id = getattr(request.state, "workspace_id", None)
        if request_workspace_id != workspace_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Workspace path does not match authenticated workspace",
            )

    return cast(DependsParam, Depends(dependency))


def _session_invalid_response(
    exc: SessionInvalidError,
    *,
    settings: Settings,
) -> JSONResponse:
    response = JSONResponse(
        status_code=status.HTTP_401_UNAUTHORIZED,
        content={
            "code": exc.code.value,
            "detail": str(exc),
            "other_workspaces": list(exc.other_workspaces),
        },
    )
    clear_session_cookie(response, settings=settings)
    return response


def require_active_session() -> DependsParam:
    """FastAPI dependency: the signed session must resolve to an active member.

    UX-016. `AuthContextMiddleware` above only extracts an identity claim from
    the cookie/header/bootstrap fallback — it is a deliberately DB-free shim
    (see its own docstring) and several existing unit tests exercise exactly
    that header/cookie-parsing behavior with synthetic ids that were never
    seeded into any database, so that extraction step must stay DB-free.

    This dependency is the actual enforcement point: it calls the single
    `resolve_session_context` resolver (the same one `GET /api/auth/session`
    uses) so a route that adopts this dependency and the session-hydration
    endpoint can never disagree about what a valid session is. On success it
    stores the resolved `SessionContext` at `request.state.session_context`.
    On failure it raises `SessionInvalidError`, mapped by the app's
    `SessionInvalidError` exception handler to a 401 with a machine-readable
    `code` and a cleared session cookie.

    Adopted incrementally — see UX-016 report for which routes carry it
    today and which still rely only on `require_capability`'s pre-existing
    (and already membership-aware, just not typed-code-aware) 403 denial.
    """

    async def dependency(workspace_id: uuid.UUID, request: Request) -> None:
        user_id = getattr(request.state, "user_id", None)
        if user_id is None:
            raise SessionInvalidError(
                SessionInvalidCode.SESSION_INVALID,
                "Not authenticated",
            )
        request.state.session_context = await resolve_session_context(
            user_id,
            workspace_id,
        )

    return cast(DependsParam, Depends(dependency))


def _requires_auth(request: Request) -> bool:
    return (
        request.url.path.startswith("/api/")
        and request.url.path not in PUBLIC_API_PATHS
    )


def _is_public_dashboard_path(path: str) -> bool:
    return path.startswith(f"{PUBLIC_DASHBOARDS_PATH_PREFIX}/")


def _resolve_auth_context(
    request: Request,
    *,
    settings: Settings,
) -> tuple[uuid.UUID | None, uuid.UUID | None]:
    # A share-link read resolves its Workspace/Dashboard from the opaque token
    # alone (the session's active Workspace never decides it, ADR 0011), but it
    # still needs the caller's identity: the router and the dashboard routes
    # check the caller is a member of the token's Workspace.
    # Explicit identity headers are a trusted local/test seam, not a public
    # authentication mechanism. Accepting them in production would let a
    # caller impersonate any known User/Workspace pair and, on session-bearing
    # endpoints, exchange that claim for a signed cookie.
    if settings.etchbi_development_auth_enabled:
        header_user_id = request.headers.get(AUTH_HEADER_USER_ID)
        header_workspace_id = request.headers.get(AUTH_HEADER_WORKSPACE_ID)
        if header_user_id is not None or header_workspace_id is not None:
            return (
                _parse_uuid(header_user_id, fallback=None),
                _parse_uuid(header_workspace_id, fallback=None),
            )

    cookie_value = request.cookies.get(SESSION_COOKIE_NAME)
    if cookie_value:
        try:
            cookie_session = decode_session_cookie(
                cookie_value,
                secret=settings.etchbi_session_secret,
            )
            if not cookie_session.is_current(
                datetime.now(UTC), settings.etchbi_session_hours
            ):
                raise InvalidSessionCookie("Session expired")
        except InvalidSessionCookie as exc:
            raise SessionInvalidError(
                SessionInvalidCode.SESSION_INVALID,
                "Not authenticated",
            ) from exc
        request.state.browser_session = cookie_session
        return cookie_session.user_id, cookie_session.workspace_id

    # A share-link visitor must hold a real session: never elevate a share
    # request via the dev bootstrap fallback, or local/dev behavior diverges
    # from production (an unauthenticated visitor opening the link as the
    # bootstrap admin).
    if request.query_params.get("share_token") or _is_public_dashboard_path(
        request.url.path
    ):
        return None, None

    if settings.etchbi_development_auth_enabled:
        return (
            settings.etchbi_bootstrap_user_id,
            settings.etchbi_bootstrap_workspace_id,
        )
    return None, None


def _parse_uuid(
    value: str | uuid.UUID | None,
    *,
    fallback: uuid.UUID | None,
) -> uuid.UUID | None:
    if value is None:
        return fallback
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid auth context",
        ) from exc
