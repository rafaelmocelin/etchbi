"""Redeem an operator-issued code without signing in or changing MFA."""

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field, field_validator

from backend.api.private_validation import PrivateValidationRoute
from backend.api.routes.auth_common import password_slot
from backend.auth.passwords import check_new_password
from backend.storage.password_recovery import reset_password

router = APIRouter(
    prefix="/api/auth", tags=["auth"], route_class=PrivateValidationRoute
)


class ResetPassword(BaseModel):
    email: str = Field(max_length=320)
    reset_code: str = Field(max_length=128)
    new_password: str

    @field_validator("new_password")
    @classmethod
    def validate_password(cls, value: str) -> str:
        return check_new_password(value)


@router.post("/reset-password", status_code=204, dependencies=[Depends(password_slot)])
async def redeem(payload: ResetPassword) -> Response:
    if not await reset_password(
        payload.email, payload.reset_code.strip(), payload.new_password
    ):
        raise HTTPException(401, "This reset code is invalid or expired.")
    return Response(status_code=204)
