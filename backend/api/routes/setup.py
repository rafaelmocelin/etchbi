"""First-run setup: tell the page whether the install needs claiming, and claim it.

Both routes are public (`PUBLIC_API_PATHS`), because nobody can sign in before the
claim. The claim is one-shot: once an admin with a usable login exists, `POST` answers
409.
"""

from __future__ import annotations

import logging
import re
from typing import Annotated

from fastapi import APIRouter, Response
from pydantic import BaseModel, StringConstraints, field_validator

from backend.api.private_validation import PrivateValidationRoute
from backend.api.routes.auth import SessionResponse, _issue_session
from backend.auth.passwords import check_new_password
from backend.auth.session_context import resolve_session_context
from backend.storage.setup import claim_install, needs_setup, provision_after_setup

# The claim body carries the first Admin's password, so its 422s echo no input.
router = APIRouter(
    prefix="/api/setup", tags=["setup"], route_class=PrivateValidationRoute
)

logger = logging.getLogger(__name__)

_EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_EMAIL_MAX_LENGTH = 320

TrimmedName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=100),
]


class SetupStatusResponse(BaseModel):
    needs_setup: bool


class SetupRequest(BaseModel):
    workspace_name: TrimmedName
    display_name: TrimmedName
    email: str
    # Not trimmed: a password is exactly what the user typed.
    password: str

    @field_validator("email")
    @classmethod
    def _valid_email(cls, value: str) -> str:
        trimmed = value.strip()
        if len(trimmed) > _EMAIL_MAX_LENGTH or not _EMAIL_PATTERN.match(trimmed):
            raise ValueError("Enter a valid email address.")
        return trimmed

    @field_validator("password")
    @classmethod
    def _password_long_enough(cls, value: str) -> str:
        return check_new_password(value)


@router.get("/status", response_model=SetupStatusResponse)
async def get_setup_status() -> SetupStatusResponse:
    return SetupStatusResponse(needs_setup=await needs_setup())


@router.post("", response_model=SessionResponse)
async def claim_setup(payload: SetupRequest, response: Response) -> SessionResponse:
    user_id, workspace_id = await claim_install(
        workspace_name=payload.workspace_name,
        display_name=payload.display_name,
        email=payload.email,
        password=payload.password,
    )

    try:
        await provision_after_setup(workspace_id)
    except Exception:
        # Setup has already committed. A broken hook must not turn that into a failure.
        logger.exception(
            "post-setup provisioning failed", extra={"workspace_id": str(workspace_id)}
        )

    # Same as login: the session body is built from the shared resolver.
    context = await resolve_session_context(user_id, workspace_id)
    return _issue_session(response, context)
