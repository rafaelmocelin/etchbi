"""One-time approvals and rotating Read access for registered web clients."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from dataclasses import dataclass
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.shared.config import McpClient, get_settings
from backend.storage.mcp_access import create_token

APPROVAL_SECONDS = 600
ACCESS_SECONDS = 3600
REFRESH_DAYS = 30


def digest(value: str) -> bytes:
    return hashlib.sha256(value.encode()).digest()


def envelope(purpose: bytes) -> Fernet:
    # Origin changes or session-secret rotation also invalidate outstanding links.
    settings = get_settings()
    context = (
        b"etchbi-mcp-v1:"
        + purpose
        + b":"
        + (settings.mcp_oauth_resource or "").encode()
    )
    key = hmac.digest(settings.etchbi_session_secret.encode(), context, "sha256")
    return Fernet(base64.urlsafe_b64encode(key))


@dataclass(frozen=True, repr=False)
class Tokens:
    access_token: str
    refresh_token: str
    token_type: str = "Bearer"
    expires_in: int = ACCESS_SECONDS


async def decide(
    session: AsyncSession,
    *,
    workspace: UUID,
    user: UUID,
    request_id: str,
    challenge: str,
    approved: bool,
    client: McpClient,
) -> str | None:
    """A decision, even a refusal, consumes this signed browser request."""
    if client not in get_settings().enabled_mcp_clients:
        raise ValueError("Web client is disabled")
    code = secrets.token_urlsafe(32) if approved else None
    await session.execute(
        text(
            "DELETE FROM mcp_consents WHERE created_at < now() - interval '15 minutes'"
        )
    )
    accepted = await session.scalar(
        text("""
        INSERT INTO mcp_consents
            (request_hash, workspace_id, user_id, resource, challenge, code_hash,
             oauth_client)
        SELECT :request, workspace_id, user_id, :resource, :challenge, :code, :client
        FROM workspace_members WHERE workspace_id = :workspace AND user_id = :user
        ON CONFLICT (request_hash) DO NOTHING RETURNING TRUE
    """),
        {
            "request": digest(request_id),
            "client": client,
            "workspace": workspace,
            "user": user,
            "resource": get_settings().mcp_oauth_resource,
            "challenge": challenge,
            "code": digest(code) if code else None,
        },
    )
    if not accepted:
        raise ValueError("Approval expired or already used")
    return code


async def _issue(
    session: AsyncSession, token_id: UUID, access_token: str, client: McpClient
) -> Tokens:
    refresh = envelope(b"refresh").encrypt(token_id.bytes).decode()
    seconds = await session.scalar(
        text("""
        UPDATE mcp_tokens SET digest=:access, refresh_hash=:refresh,
            oauth_resource=:resource, oauth_client=:client,
            expires_at=least(clock_timestamp() + make_interval(secs => :seconds),
                             created_at + make_interval(days => :days))
        WHERE id=:id AND access='read'
        RETURNING ceil(extract(epoch FROM expires_at - clock_timestamp()))::int
    """),
        {
            "id": token_id,
            "client": client,
            "refresh": digest(refresh),
            "access": digest(access_token),
            "resource": get_settings().mcp_oauth_resource,
            "days": REFRESH_DAYS,
            "seconds": ACCESS_SECONDS,
        },
    )
    if seconds is None:
        raise ValueError("Missing consent")
    return Tokens(access_token, refresh, expires_in=seconds)


async def exchange(
    session: AsyncSession, code: str, verifier: str, *, client: McpClient
) -> Tokens | None:
    if client not in get_settings().enabled_mcp_clients:
        return None
    challenge = base64.urlsafe_b64encode(digest(verifier)).rstrip(b"=").decode()
    owner = (
        await session.execute(
            text("""
        UPDATE mcp_consents SET code_hash=NULL
        WHERE code_hash=:code AND challenge=:challenge AND resource=:resource
          AND oauth_client=:client
          AND created_at > clock_timestamp() - interval '90 seconds'
        RETURNING workspace_id, user_id
    """),
            {
                "code": digest(code),
                "client": client,
                "challenge": challenge,
                "resource": get_settings().mcp_oauth_resource,
            },
        )
    ).one_or_none()
    if not owner:
        return None
    token_id, access = await create_token(session, owner.user_id, owner.workspace_id)
    return await _issue(session, token_id, access, client)


async def rotate(
    session: AsyncSession,
    refresh_token: str,
    *,
    client: McpClient,
    revoke: bool = False,
) -> Tokens | None:
    """A replay of a previously issued refresh token retires its whole grant.

    Only an authentic envelope identifies a grant. Callers commit even when
    the result is empty so replay detection cannot be rolled back.
    """
    if not revoke and client not in get_settings().enabled_mcp_clients:
        return None
    try:
        token_id = UUID(bytes=envelope(b"refresh").decrypt(refresh_token.encode()))
    except (InvalidToken, ValueError):
        return None
    row = (
        await session.execute(
            text("""
        SELECT refresh_hash,
               created_at + make_interval(days => :days) > clock_timestamp() AS active
        FROM mcp_tokens
        WHERE id=:id AND oauth_resource=:resource AND oauth_client=:client
        FOR UPDATE
    """),
            {
                "id": token_id,
                "client": client,
                "resource": get_settings().mcp_oauth_resource,
                "days": REFRESH_DAYS,
            },
        )
    ).one_or_none()
    if row is None:
        return None
    if (
        revoke
        or not row.active
        or not hmac.compare_digest(row.refresh_hash, digest(refresh_token))
    ):
        await session.execute(
            text("DELETE FROM mcp_tokens WHERE id=:id"), {"id": token_id}
        )
        return None
    return await _issue(session, token_id, secrets.token_urlsafe(32), client)


async def revoke(session: AsyncSession, token: str, *, client: McpClient) -> None:
    if len(token) == 43:
        await session.execute(
            text("""
            DELETE FROM mcp_tokens
            WHERE oauth_resource=:resource AND digest=:digest AND oauth_client=:client
        """),
            {
                "resource": get_settings().mcp_oauth_resource,
                "digest": digest(token),
                "client": client,
            },
        )
    else:
        await rotate(session, token, client=client, revoke=True)
