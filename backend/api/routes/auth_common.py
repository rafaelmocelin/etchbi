"""Helpers shared by the sign-in, invitation and account security routes."""

from __future__ import annotations

from collections.abc import AsyncIterator

from fastapi import HTTPException, Request, status

from backend.auth.session_context import SessionContext, resolve_session_context
from backend.shared.errors import (
    SessionInvalidCode,
    SessionInvalidError,
    SignInThrottled,
)


def too_many_attempts(exc: SignInThrottled) -> HTTPException:
    """The same generic 429 from every password entry point, with no session."""
    headers = {"Retry-After": str(exc.retry_after_seconds)}
    if exc.authenticator_only:
        headers["X-EtchBI-Limit"] = "authenticator"
    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail=str(exc),
        headers=headers,
    )


async def require_current_session(request: Request) -> SessionContext:
    """Confirm the CALLER's own current session is genuinely alive.

    UX-004: `GET /memberships`, `POST /invitations/accept-authenticated`,
    need a real signed identity but carry no `{workspace_id}` path
    parameter for `require_active_session()`'s factory (`backend/api/
    middleware/auth.py`) to bind to — that dependency is written to pull
    `workspace_id` from the path. This reuses the exact same
    `resolve_session_context` resolver those routes and `/session` already
    funnel through, so none of these call sites can independently drift on
    what "signed in" means. On failure it raises `SessionInvalidError`,
    handled by the app's one handler (401, cleared cookie) — correct here,
    because this validates the caller's OWN current session, not a switch
    target (contrast `switch_workspace` in `auth.py`, which must NOT clear the
    cookie on a rejected target).
    """
    user_id = getattr(request.state, "user_id", None)
    workspace_id = getattr(request.state, "workspace_id", None)
    if user_id is None or workspace_id is None:
        raise SessionInvalidError(
            SessionInvalidCode.SESSION_INVALID,
            "Not authenticated",
        )
    return await resolve_session_context(user_id, workspace_id)


async def password_slot(request: Request) -> AsyncIterator[None]:
    # Wait before opening a database connection, including when many requests
    # target the same identity and would all wait on its row lock.
    async with request.app.state.password_slots:
        yield
