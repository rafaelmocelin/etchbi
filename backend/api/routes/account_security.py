"""Account security: authenticator setup, recovery, removal and password change.

Every change re-checks the current password and, once an authenticator is on,
a code. Each runs in one transaction that first takes the same throttle row
lock as sign-in and invitation acceptance for this email, then locks the User
row. Signed-in changes check the credential version in the cookie. A request
from a session that an earlier change already ended is refused, so two
concurrent changes cannot both apply and a code cannot be used twice.

Wrong passwords and codes spend the shared sign-in budget. A successful
confirmation, removal or password change ends every browser sign-in and
assistant connection of the User, including the caller's own cookie.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.private_validation import PrivateValidationRoute
from backend.api.routes.auth_common import (
    password_slot,
    require_current_session,
    too_many_attempts,
)
from backend.auth import totp
from backend.auth.passwords import check_new_password, hash_password
from backend.auth.session_cookie import SessionData, clear_session_cookie
from backend.models.schema import users_table
from backend.shared.config import get_settings
from backend.shared.db import metadata_session
from backend.shared.errors import (
    InvalidCredentials,
    InvalidSecondFactor,
    SecondFactorStateConflict,
    SessionInvalidCode,
    SessionInvalidError,
    SignInThrottled,
)
from backend.storage import mfa
from backend.storage.account_security import invalidate_access
from backend.storage.sign_in_throttle import PasswordCheck, begin_password_check

router = APIRouter(prefix="/security", route_class=PrivateValidationRoute)

CODE_MAX_LENGTH = 64
INCORRECT_PASSWORD = "Incorrect password"


class SecurityStatus(BaseModel):
    mfa_enabled: bool
    backup_codes_remaining: int


class PasswordConfirmation(BaseModel):
    password: str


class PasswordAndCode(BaseModel):
    password: str
    code: str = Field(max_length=CODE_MAX_LENGTH)


class BackupReplacement(PasswordAndCode):
    email: str


class PasswordChange(BaseModel):
    password: str
    new_password: str
    code: str | None = Field(default=None, max_length=CODE_MAX_LENGTH)

    @field_validator("new_password")
    @classmethod
    def new_password_long_enough(cls, value: str) -> str:
        return check_new_password(value)


class Enrollment(BaseModel):
    secret: str
    uri: str


class BackupCodes(BaseModel):
    backup_codes: list[str]


@dataclass(frozen=True, slots=True)
class _Change:
    session: AsyncSession
    check: PasswordCheck
    user_id: uuid.UUID
    email: str


@asynccontextmanager
async def _security_change(request: Request, password: str) -> AsyncIterator[_Change]:
    """Lock the account for one change after the current password is checked."""
    cookie: SessionData | None = getattr(request.state, "browser_session", None)
    if cookie is None:
        # Security changes need a real sign-in, never a development identity.
        raise SessionInvalidError(SessionInvalidCode.SESSION_INVALID, "Sign in again.")
    context = await require_current_session(request)
    async with metadata_session() as session:
        try:
            check = await begin_password_check(session, context.user_email)
        except SignInThrottled as exc:
            raise too_many_attempts(exc) from None
        user = (
            (
                await session.execute(
                    sa.select(users_table.c.hashed_password, users_table.c.auth_version)
                    .where(users_table.c.id == context.user_id)
                    .with_for_update()
                )
            )
            .mappings()
            .one_or_none()
        )
        if user is None or user["auth_version"] != cookie.auth_version:
            raise SessionInvalidError(
                SessionInvalidCode.SESSION_INVALID,
                "This session ended. Sign in again.",
            )
        if not await check.password_matches(password, user["hashed_password"]):
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail=INCORRECT_PASSWORD)
        try:
            yield _Change(session, check, context.user_id, context.user_email)
        except SignInThrottled as exc:
            raise too_many_attempts(exc) from None
        except InvalidCredentials as exc:
            # `second_factor_required` or `invalid_second_factor`. Not 401:
            # the caller's session is still valid.
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail=str(exc)) from None
        except SecondFactorStateConflict as exc:
            raise HTTPException(status.HTTP_409_CONFLICT, detail=str(exc)) from None


async def _finish(change: _Change, response: Response) -> None:
    """Commit a completed change and end every sign-in, this one included."""
    await change.check.succeed()
    await invalidate_access(change.session, change.user_id)
    await change.session.commit()
    clear_session_cookie(response, settings=get_settings())


@router.get("", response_model=SecurityStatus)
async def security_status(request: Request, response: Response) -> SecurityStatus:
    context = await require_current_session(request)
    async with metadata_session() as session:
        factor = await mfa.status(session, context.user_id)
    response.headers["Cache-Control"] = "no-store"
    return SecurityStatus(
        mfa_enabled=factor.enabled,
        backup_codes_remaining=factor.backup_codes_remaining,
    )


@router.post(
    "/enroll", response_model=Enrollment, dependencies=[Depends(password_slot)]
)
async def enroll(
    payload: PasswordConfirmation, request: Request, response: Response
) -> Enrollment:
    """Start setup with a new secret. Nothing changes until it is confirmed."""
    async with _security_change(request, payload.password) as change:
        seed = await mfa.start_enrollment(
            change.session, change.user_id, now=change.check.now
        )
        await change.check.succeed()
        await change.session.commit()
    response.headers["Cache-Control"] = "no-store"
    return Enrollment(
        secret=totp.seed_to_base32(seed),
        uri=totp.provisioning_uri(seed, change.email),
    )


@router.post(
    "/confirm", response_model=BackupCodes, dependencies=[Depends(password_slot)]
)
async def confirm(
    payload: PasswordAndCode, request: Request, response: Response
) -> BackupCodes:
    """Turn the authenticator on once a code proves the secret was saved."""
    async with _security_change(request, payload.password) as change:
        codes = await mfa.confirm_enrollment(
            change.session, change.user_id, payload.code, now=change.check.now
        )
        if codes is None:
            await change.check.fail()
            raise InvalidSecondFactor()
        await _finish(change, response)
    response.headers["Cache-Control"] = "no-store"
    return BackupCodes(backup_codes=codes)


@router.post(
    "/disable",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(password_slot)],
)
async def disable(payload: PasswordAndCode, request: Request) -> Response:
    """Turn the authenticator off with a current or backup code."""
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    async with _security_change(request, payload.password) as change:
        if not await mfa.require_second_factor(
            change.check, change.user_id, payload.code, allow_last_backup=True
        ):
            raise SecondFactorStateConflict("Two-step verification is off.")
        await mfa.remove(change.session, change.user_id)
        await _finish(change, response)
    return response


@router.post(
    "/password",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(password_slot)],
)
async def change_password(payload: PasswordChange, request: Request) -> Response:
    """Replace the password; with an authenticator on, a code is required too."""
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    async with _security_change(request, payload.password) as change:
        await mfa.require_second_factor(change.check, change.user_id, payload.code)
        hashed = await asyncio.to_thread(hash_password, payload.new_password)
        await change.session.execute(
            sa.update(users_table)
            .where(users_table.c.id == change.user_id)
            .values(hashed_password=hashed)
        )
        await _finish(change, response)
    return response


@router.post(
    "/replace-backup-codes",
    response_model=BackupCodes,
    dependencies=[Depends(password_slot)],
)
async def replace_backup_codes(
    payload: BackupReplacement, response: Response
) -> BackupCodes:
    """Recover with the password and an unused backup. Never mint a session."""
    email = payload.email.strip().lower()
    invalid = HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")
    async with metadata_session() as session:
        try:
            check = await begin_password_check(session, email)
        except SignInThrottled as exc:
            raise too_many_attempts(exc) from None
        matches = (
            await session.execute(
                sa.select(users_table.c.id, users_table.c.hashed_password)
                .where(sa.func.lower(users_table.c.email) == email)
                .limit(2)
                .with_for_update()
            )
        ).all()
        user = matches[0] if len(matches) == 1 else None
        if (
            not await check.password_matches(
                payload.password, user.hashed_password if user else None
            )
            or user is None
        ):
            raise invalid
        code = totp.normalize_code(payload.code)
        if (
            not totp.looks_like_backup_code(code)
            or await mfa.verify(
                session, user.id, code, now=check.now, allow_last_backup=True
            )
            is not mfa.FactorOutcome.VERIFIED
        ):
            await check.fail()
            raise invalid
        codes = await mfa.issue_backup_codes(session, user.id)
        await _finish(_Change(session, check, user.id, email), response)
    response.headers["Cache-Control"] = "no-store"
    return BackupCodes(backup_codes=codes)
