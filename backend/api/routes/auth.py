from __future__ import annotations

import asyncio
import uuid
from dataclasses import replace
from datetime import datetime

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator

from backend.api.private_validation import PrivateValidationRoute
from backend.api.routes.account_security import router as security_router
from backend.api.routes.auth_common import password_slot as _password_slot
from backend.api.routes.auth_common import (
    require_current_session as _require_current_session,
)
from backend.api.routes.auth_common import too_many_attempts as _too_many_attempts
from backend.auth.passwords import check_new_password, hash_password
from backend.auth.session_context import (
    SessionContext,
    capabilities_version,
    capability_strings,
    resolve_session_context,
)
from backend.auth.session_cookie import (
    SessionData,
    clear_session_cookie,
    set_session_cookie,
)
from backend.models.schema import users_table, workspace_members_table
from backend.shared.config import McpClient, get_settings
from backend.shared.db import metadata_session
from backend.shared.errors import (
    InvalidCredentials,
    SessionInvalidCode,
    SessionInvalidError,
    SignInThrottled,
    WorkspaceSwitchDenied,
)
from backend.storage import mcp_access
from backend.storage.account_security import lock_current_credentials
from backend.storage.browser_sessions import end_browser_session
from backend.storage.invitations import (
    accept_for_authenticated_user,
    accept_for_existing_user,
    accept_for_new_user,
    lookup_by_token,
)
from backend.storage.mfa import require_second_factor
from backend.storage.sign_in_throttle import begin_password_check
from backend.storage.workspaces import list_memberships_for_user

router = APIRouter(
    prefix="/api/auth", tags=["auth"], route_class=PrivateValidationRoute
)
router.include_router(security_router)


def _to_session_response(context: SessionContext) -> SessionResponse:
    """The one place a `SessionContext` becomes the wire `SessionResponse`.

    Used by `/session`, `/login`, and `/invitations/accept` so the three
    session-bearing endpoints can never independently drift into
    disagreeing about the shape of a session body (UX-006 Slice A).
    """
    return SessionResponse(
        user_id=context.user_id,
        workspace_id=context.workspace_id,
        workspace_name=context.workspace_name,
        user_email=context.user_email,
        role=context.role.value,
        capabilities=list(capability_strings(context.capabilities)),
        capabilities_version=capabilities_version(context.role, context.capabilities),
    )


def _issue_session(
    response: Response,
    context: SessionContext,
    *,
    previous: SessionData | None = None,
    auth_version: int = 0,
) -> SessionResponse:
    """Set the cookie for a sign-in, or carry an existing one to a new workspace.

    `auth_version` is the User's credential version read in the same
    transaction that verified the password, so a security change committed
    after that check leaves this cookie already out of date. Changing the
    active workspace is not a new authentication event: `previous` keeps its
    own version, issue time and session id.
    """
    session = previous or SessionData(
        user_id=context.user_id,
        workspace_id=context.workspace_id,
        auth_version=auth_version,
    )
    if session.user_id != context.user_id:
        raise SessionInvalidError(SessionInvalidCode.SESSION_INVALID, "Sign in again.")
    set_session_cookie(
        response,
        replace(
            session,
            workspace_id=context.workspace_id,
            membership_since=context.membership_since,
        ),
        settings=get_settings(),
    )
    return _to_session_response(context)


# Long enough for a pasted backup code with separators; short enough that an
# arbitrary body never reaches code comparison.
SECOND_FACTOR_CODE_MAX_LENGTH = 64


class LoginRequest(BaseModel):
    email: str
    password: str
    # An authenticator or backup code, sent after `second_factor_required`.
    code: str | None = Field(default=None, max_length=SECOND_FACTOR_CODE_MAX_LENGTH)


class SessionResponse(BaseModel):
    user_id: uuid.UUID
    workspace_id: uuid.UUID
    workspace_name: str
    user_email: str
    # UX-006 Slice A. `role` and `capabilities` are both derived from the
    # SAME resolved `SessionContext` — never inferred from `role` alone on
    # the client, per the ADR 0011 capability-delivery contract. `role` is
    # carried for display/audit copy only; presentation logic must branch on
    # `capabilities`.
    role: str
    capabilities: list[str]
    # A stable marker over (role, capabilities) — see
    # `backend.auth.session_context.capabilities_version` for why this is a
    # hash and not a timestamp or a membership row version.
    capabilities_version: str


class InvitationLookupResponse(BaseModel):
    workspace_id: uuid.UUID
    workspace_name: str
    email: str
    role: str
    expires_at: datetime
    account_exists: bool


class AcceptInvitationRequest(BaseModel):
    token: str
    existing_account: bool = False
    display_name: str | None = Field(default=None, validate_default=True)
    password: str
    # Existing accounts only; see `LoginRequest.code`.
    code: str | None = Field(default=None, max_length=SECOND_FACTOR_CODE_MAX_LENGTH)

    @field_validator("display_name")
    @classmethod
    def display_name_not_empty_after_strip(
        cls,
        v: str | None,
        info: ValidationInfo,
    ) -> str | None:
        if info.data.get("existing_account"):
            return v
        if v is None or not v.strip():
            raise ValueError("Display name is required.")
        return v

    @field_validator("password")
    @classmethod
    def new_account_password_long_enough(
        cls,
        v: str,
        info: ValidationInfo,
    ) -> str:
        # Only a new account sets a password here. An existing account signs in with
        # the nonempty password it already has.
        if info.data.get("existing_account", False):
            return v
        return check_new_password(v)


class AcceptInvitationAuthenticatedRequest(BaseModel):
    """UX-004's signed-in acceptance body: no password, no display name —
    identity comes from the session (`_require_current_session`), never
    from this payload."""

    token: str


class MembershipResponse(BaseModel):
    workspace_id: uuid.UUID
    workspace_name: str
    role: str
    is_current: bool


class SwitchWorkspaceRequest(BaseModel):
    workspace_id: uuid.UUID


@router.get("/invitations/accept", response_model=InvitationLookupResponse)
async def get_invitation(token: str) -> InvitationLookupResponse:
    invitation = await lookup_by_token(token)

    async with metadata_session() as session:
        existing_user_row = await session.execute(
            sa.select(users_table.c.id).where(
                sa.func.lower(users_table.c.email) == invitation.email
            )
        )
        existing_user = existing_user_row.scalar_one_or_none()

    return InvitationLookupResponse(
        workspace_id=invitation.workspace_id,
        workspace_name=invitation.workspace_name,
        email=invitation.email,
        role=invitation.role,
        expires_at=invitation.expires_at,
        account_exists=existing_user is not None,
    )


@router.get("/session", response_model=SessionResponse)
async def get_session(request: Request) -> SessionResponse:
    user_id = getattr(request.state, "user_id", None)
    workspace_id = getattr(request.state, "workspace_id", None)
    if user_id is None or workspace_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )

    # UX-016: the single `resolve_session_context` resolver is what actually
    # decides whether this session is still usable — User exists, Workspace
    # exists, and an ACTIVE `workspace_members` row backs this pair. A
    # `SessionInvalidError` here propagates to the app-level exception
    # handler (`backend/api/app.py`), which is what clears the cookie and
    # shapes the typed 401 body; this route does not duplicate that logic, so
    # it can never drift from what `require_active_session` enforces on
    # every other protected request. `emit_audit_on_invalidation=True`
    # because this is the bounded-cadence hydration call (app boot, tab
    # refocus) rather than every protected request.
    context = await resolve_session_context(
        user_id,
        workspace_id,
        emit_audit_on_invalidation=True,
    )

    return _to_session_response(context)


@router.get("/memberships", response_model=list[MembershipResponse])
async def list_memberships(request: Request) -> list[MembershipResponse]:
    """UX-004: every Workspace the signed-in User actually belongs to.

    Reuses `_require_current_session` only to confirm the caller is a
    genuine, currently-active identity (and to learn which membership is
    "current" for `is_current`) — the actual listing comes from
    `list_memberships_for_user`, a direct query, not from `SessionContext.
    other_memberships` (see that function's docstring for why).
    """
    context = await _require_current_session(request)
    memberships = await list_memberships_for_user(context.user_id)
    return [
        MembershipResponse(
            workspace_id=membership.workspace_id,
            workspace_name=membership.workspace_name,
            role=membership.role,
            is_current=membership.workspace_id == context.workspace_id,
        )
        for membership in memberships
    ]


@router.post("/switch-workspace", response_model=SessionResponse)
async def switch_workspace(
    payload: SwitchWorkspaceRequest,
    request: Request,
    response: Response,
) -> SessionResponse:
    """UX-004: revalidate membership in the requested Workspace server-side,
    rotate the signed cookie to it, and return the new session context in
    the SAME shape `_to_session_response` produces everywhere else.

    Deliberately does not require the CALLER's CURRENT Workspace to still
    be valid (unlike `_require_current_session`): a member revoked from
    their current Workspace mid-session must still be able to switch INTO
    another Workspace they remain active in — that is the whole point of
    shipping this endpoint (see UX-016/UX-004 evidence: without it, that
    User's only way back is a full re-login). Only `request.state.user_id`
    — the identity claim itself — is required.

    `resolve_session_context(user_id, payload.workspace_id)` is the same
    resolver `/session` and `require_active_session` use, just pointed at
    the TARGET Workspace instead of the signed one — so "is this a valid
    switch target" can never drift from "is this a valid session" for any
    other pair. `workspace_unavailable`/`membership_revoked` on the TARGET
    are re-wrapped as `WorkspaceSwitchDenied` so the app's
    `SessionInvalidError` handler — which unconditionally clears the
    cookie — never fires for a rejected switch attempt; the caller's
    existing session in its CURRENT Workspace must survive untouched.
    `session_invalid` (the caller's own User row is gone) is re-raised
    as-is: that IS a dead session, independent of any switch target, and
    the standard clear-cookie 401 path is exactly right for it.
    """
    user_id = getattr(request.state, "user_id", None)
    if user_id is None:
        raise SessionInvalidError(
            SessionInvalidCode.SESSION_INVALID,
            "Not authenticated",
        )

    try:
        context = await resolve_session_context(user_id, payload.workspace_id)
    except SessionInvalidError as exc:
        if exc.code is SessionInvalidCode.SESSION_INVALID:
            raise
        raise WorkspaceSwitchDenied(exc.code, str(exc)) from exc

    return _issue_session(
        response, context, previous=getattr(request.state, "browser_session", None)
    )


@router.post("/invitations/accept-authenticated", response_model=SessionResponse)
async def accept_invitation_authenticated(
    payload: AcceptInvitationAuthenticatedRequest,
    request: Request,
    response: Response,
) -> SessionResponse:
    """UX-004's signed-in acceptance path.

    Identity is derived from the CALLER's session (`_require_current_
    session`), never from the request body — `AcceptInvitationAuthenticated
    Request` doesn't even carry an email/password field to derive it from.
    `accept_for_authenticated_user` is the SAME atomic storage command the
    signed-out paths use (`backend/storage/invitations.py::
    _accept_invitation_atomic`), so acceptance can't drift into a second
    near-identical implementation. On success the cookie rotates to the
    accepted Workspace, exactly like `switch_workspace` above.
    """
    context = await _require_current_session(request)

    accepted = await accept_for_authenticated_user(
        payload.token,
        user_id=context.user_id,
        user_email=context.user_email,
    )

    new_context = await resolve_session_context(
        accepted.user_id,
        accepted.workspace_id,
    )
    return _issue_session(
        response,
        new_context,
        previous=getattr(request.state, "browser_session", None),
        auth_version=accepted.auth_version,
    )


@router.post(
    "/login", response_model=SessionResponse, dependencies=[Depends(_password_slot)]
)
async def login(payload: LoginRequest, response: Response) -> SessionResponse:
    normalized_email = payload.email.strip().lower()

    async with metadata_session() as session:
        try:
            check = await begin_password_check(session, normalized_email)
        except SignInThrottled as exc:
            raise _too_many_attempts(exc) from None
        row = await session.execute(
            sa.select(
                users_table.c.id,
                users_table.c.email,
                users_table.c.hashed_password,
                users_table.c.auth_version,
                workspace_members_table.c.workspace_id,
            )
            .outerjoin(
                workspace_members_table,
                workspace_members_table.c.user_id == users_table.c.id,
            )
            .where(sa.func.lower(users_table.c.email) == normalized_email)
            .order_by(
                workspace_members_table.c.created_at.asc(),
                workspace_members_table.c.workspace_id.asc(),
            )
            # Hold the credential version steady until this sign-in commits.
            .with_for_update(read=True, of=users_table)
        )
        member = row.mappings().first()

        stored_hash = member["hashed_password"] if member is not None else None
        # Unknown emails do the same hashing work and spend the same budget.
        verified = await check.password_matches(payload.password, stored_hash)
        if not verified or member is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password",
            )
        try:
            await require_second_factor(check, member["id"], payload.code)
        except SignInThrottled as exc:
            raise _too_many_attempts(exc) from None
        except InvalidCredentials as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)
            ) from None
        # A removed user can still accept a new invitation. Correct
        # credentials clear failures, but confer no workspace access.
        await check.succeed()
        await session.commit()
        if member["workspace_id"] is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password",
            )

    # UX-006: login and `/session` must agree on shape, so both build from
    # the same `resolve_session_context` resolver rather than login
    # composing its own smaller body. This membership row was just verified
    # by the join above, so this cannot raise `SessionInvalidError`.
    context = await resolve_session_context(member["id"], member["workspace_id"])
    return _issue_session(response, context, auth_version=member["auth_version"])


@router.post(
    "/invitations/accept",
    response_model=SessionResponse,
    dependencies=[Depends(_password_slot)],
)
async def accept_invitation(
    payload: AcceptInvitationRequest,
    response: Response,
) -> SessionResponse:
    if payload.existing_account:
        try:
            accepted = await accept_for_existing_user(
                payload.token,
                password=payload.password,
                code=payload.code,
            )
        except InvalidCredentials as exc:
            # Includes `second_factor_required` and `invalid_second_factor`.
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=str(exc),
            ) from None
        except SignInThrottled as exc:
            raise _too_many_attempts(exc) from None
    else:
        accepted = await accept_for_new_user(
            payload.token,
            display_name=payload.display_name or "",
            hashed_password=await asyncio.to_thread(hash_password, payload.password),
        )
    # Same rationale as `login` above: build from the shared resolver so
    # every session-bearing endpoint agrees on shape. The accept flow just
    # inserted (or reused) the `workspace_members` row, so this resolves.
    context = await resolve_session_context(accepted.user_id, accepted.workspace_id)
    return _issue_session(response, context, auth_version=accepted.auth_version)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(request: Request, response: Response) -> Response:
    session: SessionData | None = getattr(request.state, "browser_session", None)
    if session is not None:
        await end_browser_session(
            session.user_id, session.session_id, session.issued_at
        )
    clear_session_cookie(response, settings=get_settings())
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


class CreateMcpToken(BaseModel):
    model_config = ConfigDict(extra="forbid")

    access: mcp_access.TokenAccess = "read"


class CreatedMcpToken(BaseModel):
    id: uuid.UUID
    token: str
    access: mcp_access.TokenAccess


@router.post("/mcp-tokens", status_code=201)
async def create_mcp_token(
    request: Request, response: Response, payload: CreateMcpToken | None = None
) -> CreatedMcpToken:
    context = await _require_current_session(request)
    access = payload.access if payload is not None else "read"
    async with metadata_session() as session:
        try:
            await lock_current_credentials(
                session,
                context.user_id,
                getattr(request.state, "browser_session", None),
            )
            token_id, token = await mcp_access.create_token(
                session, context.user_id, context.workspace_id, access=access
            )
        except mcp_access.McpAccessDenied as exc:
            raise HTTPException(
                403, detail="Your workspace role does not allow this access."
            ) from exc
        await session.commit()
    response.headers["Cache-Control"] = "no-store"
    return CreatedMcpToken(id=token_id, token=token, access=access)


@router.get("/mcp-connection")
async def assistant_connection(
    request: Request, response: Response
) -> dict[str, str | None]:
    await _require_current_session(request)
    response.headers["Cache-Control"] = "no-store"
    settings = get_settings()
    enabled = settings.enabled_mcp_clients
    resource = settings.mcp_oauth_resource
    # Existing clients interpret oauth_endpoint as ChatGPT availability.
    result = {"oauth_endpoint": resource if McpClient.CHATGPT in enabled else None}
    if McpClient.CLAUDE in enabled:
        result["claude_oauth_endpoint"] = resource
    return result


@router.get("/mcp-tokens", response_model_exclude_none=True)
async def list_mcp_tokens(
    request: Request, response: Response
) -> list[mcp_access.TokenInfo]:
    context = await _require_current_session(request)
    response.headers["Cache-Control"] = "no-store"
    async with metadata_session() as session:
        return await mcp_access.list_tokens(
            session, context.user_id, context.workspace_id
        )


@router.delete("/mcp-tokens/{token_id}", status_code=204)
async def revoke_mcp_token(request: Request, token_id: uuid.UUID) -> Response:
    context = await _require_current_session(request)
    async with metadata_session() as session:
        if not await mcp_access.revoke_token(
            session, context.user_id, context.workspace_id, token_id
        ):
            raise HTTPException(404, detail="Resource not found")
        await session.commit()
    return Response(status_code=204)
