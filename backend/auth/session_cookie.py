from __future__ import annotations

import base64
import hashlib
import hmac
import json
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi import Response

from backend.shared.config import Settings

SESSION_COOKIE_NAME = "etchbi_session"
SESSION_COOKIE_VERSION = 1


class InvalidSessionCookie(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class SessionData:
    user_id: UUID
    workspace_id: UUID
    issued_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    # Stable across role changes, different on a fresh invitation. Older
    # cookies carry only an issue time.
    membership_since: datetime | None = None
    # Both values follow the sign-in across workspace changes.
    session_id: UUID = field(default_factory=uuid4)
    expires_at: datetime | None = None
    # A pre-upgrade sign-in is valid until the first account security change.
    auth_version: int = 0

    def deadline(self, hours: int) -> datetime:
        maximum = self.issued_at + timedelta(hours=hours)
        return min(maximum, self.expires_at) if self.expires_at else maximum

    def is_current(self, now: datetime, hours: int) -> bool:
        return self.issued_at <= now + timedelta(minutes=1) and now < self.deadline(
            hours
        )

    def matches_membership(self, joined: datetime) -> bool:
        if self.membership_since is not None:
            return joined == self.membership_since
        return joined <= self.issued_at


def encode_session_cookie(session: SessionData, *, secret: str) -> str:
    payload = json.dumps(
        {
            "v": SESSION_COOKIE_VERSION,
            "user_id": str(session.user_id),
            "workspace_id": str(session.workspace_id),
            "session_id": str(session.session_id),
            "auth_version": session.auth_version,
            "expires_at": session.expires_at.isoformat()
            if session.expires_at
            else None,
            "membership_since": (
                session.membership_since.isoformat()
                if session.membership_since
                else None
            ),
            "issued_at": (
                session.issued_at.astimezone(UTC).isoformat().replace("+00:00", "Z")
            ),
        },
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    payload_part = _urlsafe_b64encode(payload)
    signature = hmac.new(
        secret.encode("utf-8"),
        payload_part.encode("ascii"),
        hashlib.sha256,
    ).digest()
    return f"{payload_part}.{_urlsafe_b64encode(signature)}"


def decode_session_cookie(cookie_value: str, *, secret: str) -> SessionData:
    try:
        payload_part, signature_part = cookie_value.split(".", 1)
    except ValueError as exc:
        raise InvalidSessionCookie("Malformed session cookie") from exc

    expected_signature = hmac.new(
        secret.encode("utf-8"),
        payload_part.encode("ascii"),
        hashlib.sha256,
    ).digest()
    actual_signature = _urlsafe_b64decode(signature_part)
    if not hmac.compare_digest(actual_signature, expected_signature):
        raise InvalidSessionCookie("Invalid session cookie signature")

    try:
        payload = json.loads(_urlsafe_b64decode(payload_part))
        if not isinstance(payload, dict) or payload.get("v") != SESSION_COOKIE_VERSION:
            raise InvalidSessionCookie("Unsupported session cookie version")
        issued_at = datetime.fromisoformat(payload["issued_at"].replace("Z", "+00:00"))
        joined = payload.get("membership_since")
        membership_since = (
            datetime.fromisoformat(joined) if joined is not None else None
        )
        expiry = payload.get("expires_at")
        expires_at = datetime.fromisoformat(expiry) if expiry is not None else None
        if issued_at.tzinfo is None or (expires_at and expires_at.tzinfo is None):
            raise InvalidSessionCookie("Session times must include a timezone")
        # Older signed cookies lack a random ID. Derive a stable reference
        # from the authenticated payload so logout covers every copy.
        session_id = (
            UUID(payload["session_id"])
            if "session_id" in payload
            else UUID(bytes=hashlib.sha256(payload_part.encode("ascii")).digest()[:16])
        )
        return SessionData(
            user_id=UUID(payload["user_id"]),
            workspace_id=UUID(payload["workspace_id"]),
            issued_at=issued_at,
            membership_since=membership_since,
            session_id=session_id,
            expires_at=expires_at,
            auth_version=int(payload.get("auth_version", 0)),
        )
    except (KeyError, AttributeError, TypeError, ValueError) as exc:
        raise InvalidSessionCookie("Invalid session cookie payload") from exc


def set_session_cookie(
    response: Response,
    session: SessionData,
    *,
    settings: Settings,
) -> None:
    bounded = replace(
        session, expires_at=session.deadline(settings.etchbi_session_hours)
    )
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=encode_session_cookie(bounded, secret=settings.etchbi_session_secret),
        httponly=True,
        samesite="lax",
        path="/",
        secure=settings.etchbi_session_cookie_secure,
    )


def clear_session_cookie(response: Response, *, settings: Settings) -> None:
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        secure=settings.etchbi_session_cookie_secure,
        httponly=True,
        samesite="lax",
    )


def _urlsafe_b64encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _urlsafe_b64decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    try:
        return base64.urlsafe_b64decode(f"{value}{padding}")
    except ValueError as exc:
        raise InvalidSessionCookie("Invalid base64 session cookie encoding") from exc
