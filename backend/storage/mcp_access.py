"""Personal MCP identity and live Dataset authorization on the caller's session."""

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.permissions.dataset_access import DatasetAccess, evaluate_dataset_access
from backend.permissions.resolver import Capability, Role, has_capability
from backend.shared.config import McpClient, get_settings

TokenAccess = Literal["read", "analyze", "draft"]


def _effective_access(role: Role, requested: TokenAccess) -> TokenAccess:
    if requested == "read" or not has_capability(role, Capability.CHAT_DATASET):
        return "read"
    if requested == "draft" and has_capability(role, Capability.DASHBOARD_EDIT):
        return "draft"
    return "analyze"


@dataclass(frozen=True, slots=True)
class McpPrincipal:
    user_id: UUID
    workspace_id: UUID
    token_id: UUID
    access: TokenAccess = "read"


class McpAccessDenied(PermissionError):
    """Map to the same resource-not-found response as an unknown object."""

    def __init__(self) -> None:
        super().__init__("Resource not found")


@dataclass(frozen=True, slots=True)
class TokenInfo:
    id: UUID
    created_at: datetime
    access: TokenAccess = "read"
    client: McpClient | None = None


def _digest(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


async def create_token(
    session: AsyncSession,
    user_id: UUID,
    workspace_id: UUID,
    *,
    access: TokenAccess = "read",
) -> tuple[UUID, str]:
    owner = {"ws": workspace_id, "user": user_id}
    role = await session.scalar(
        text("""
            SELECT role FROM workspace_members
            WHERE workspace_id = :ws AND user_id = :user FOR SHARE
        """),
        owner,
    )
    if role is None or _effective_access(Role(role), access) != access:
        raise McpAccessDenied()
    token = secrets.token_urlsafe(32)
    token_id = uuid4()
    await session.execute(
        text("""
        INSERT INTO mcp_tokens (id, workspace_id, user_id, digest, access)
        VALUES (:id, :ws, :user, :digest, :access)
    """),
        {**owner, "id": token_id, "digest": _digest(token), "access": access},
    )
    return token_id, token


async def list_tokens(
    session: AsyncSession, user_id: UUID, workspace_id: UUID
) -> list[TokenInfo]:
    rows = await session.execute(
        text("""
        SELECT id, created_at, access, oauth_client FROM mcp_tokens
        WHERE workspace_id = :ws AND user_id = :user
        ORDER BY created_at DESC, id
    """),
        {"ws": workspace_id, "user": user_id},
    )
    return [
        TokenInfo(
            row.id,
            row.created_at,
            row.access,
            McpClient(row.oauth_client) if row.oauth_client else None,
        )
        for row in rows
    ]


async def revoke_token(
    session: AsyncSession, user_id: UUID, workspace_id: UUID, token_id: UUID
) -> bool:
    deleted = await session.scalar(
        text("""
        DELETE FROM mcp_tokens WHERE workspace_id = :ws AND user_id = :user AND id = :id
        RETURNING id
    """),
        {"ws": workspace_id, "user": user_id, "id": token_id},
    )
    return deleted is not None


_LIVE_MEMBER = """
    FROM mcp_tokens t JOIN workspace_members m USING (workspace_id, user_id)
"""
_ACTIVE = """(t.oauth_resource IS NULL OR
    (t.oauth_resource = :resource AND t.expires_at > clock_timestamp()
     AND t.oauth_client = ANY(CAST(:clients AS text[]))))"""
_PRINCIPAL_MATCH = (
    "t.id = :id AND t.workspace_id = :ws AND t.user_id = :user AND " + _ACTIVE
)


def _authorization() -> dict[str, object]:
    settings = get_settings()
    return {
        "resource": settings.mcp_oauth_resource,
        "clients": list(settings.enabled_mcp_clients),
    }


def _identity(principal: McpPrincipal) -> dict[str, object]:
    return {
        "id": principal.token_id,
        "ws": principal.workspace_id,
        "user": principal.user_id,
        **_authorization(),
    }


async def authenticate_token(session: AsyncSession, token: str) -> McpPrincipal | None:
    row = (
        await session.execute(
            # Constant SQL fragments; every value is a bound parameter.
            # nosemgrep
            text(
                "SELECT t.user_id, t.workspace_id, t.id, t.access, m.role "
                + _LIVE_MEMBER
                + " WHERE t.digest = :digest AND "
                + _ACTIVE
            ),
            {"digest": _digest(token), **_authorization()},
        )
    ).one_or_none()
    if row is None:
        return None
    return McpPrincipal(
        row.user_id,
        row.workspace_id,
        row.id,
        _effective_access(Role(row.role), row.access),
    )


async def require_current_principal(
    session: AsyncSession, principal: McpPrincipal
) -> None:
    if not await session.scalar(
        # Constant SQL fragments; every value is a bound parameter.
        # nosemgrep
        text("SELECT 1 " + _LIVE_MEMBER + " WHERE " + _PRINCIPAL_MATCH),
        _identity(principal),
    ):
        raise McpAccessDenied()


async def require_dataset_access(
    session: AsyncSession, principal: McpPrincipal, dataset_id: UUID
) -> None:
    await _require_access(session, principal, dataset_id, "read")


async def require_analysis_access(
    session: AsyncSession,
    principal: McpPrincipal,
    dataset_id: UUID,
    *,
    draft: bool = False,
) -> None:
    """Check the live token and grant, including in the draft's transaction."""
    await _require_access(
        session, principal, dataset_id, "draft" if draft else "analyze"
    )


async def _require_access(
    session: AsyncSession,
    principal: McpPrincipal,
    dataset_id: UUID,
    required: TokenAccess,
) -> None:
    allowed = {
        "read": ("read", "analyze", "draft"),
        "analyze": ("analyze", "draft"),
        "draft": ("draft",),
    }[required]
    if principal.access not in allowed:
        raise McpAccessDenied()
    params = {**_identity(principal), "dataset": dataset_id}
    # Hold the grant through a write. PostgreSQL cannot lock the nullable
    # side of a LEFT JOIN, so lock that membership separately for drafts.
    if required == "draft":
        await session.execute(
            text("""
            SELECT 1 FROM dataset_members
            WHERE workspace_id=:ws AND user_id=:user AND dataset_id=:dataset
            FOR SHARE
            """),
            params,
        )
    row = (
        await session.execute(
            # Constant SQL fragments; every value is a bound parameter.
            # nosemgrep
            text(
                "SELECT m.role, t.access, d.admin_only, g.can_view, g.can_chat "
                + _LIVE_MEMBER
                + """
        JOIN datasets d ON d.workspace_id = t.workspace_id AND d.id = :dataset
        LEFT JOIN dataset_members g ON g.dataset_id = d.id AND g.user_id = t.user_id
            AND g.workspace_id = t.workspace_id
        WHERE """
                + _PRINCIPAL_MATCH
                + (" FOR SHARE OF t, m, d" if required == "draft" else "")
            ),
            params,
        )
    ).one_or_none()
    if row is None or _effective_access(Role(row.role), row.access) not in allowed:
        raise McpAccessDenied()
    if not evaluate_dataset_access(
        row.role,
        admin_only=row.admin_only,
        can_view=row.can_view,
        can_chat=row.can_chat,
        access=DatasetAccess.VIEW if required == "read" else DatasetAccess.CHAT,
    ):
        raise McpAccessDenied()
