from __future__ import annotations

import functools
import hashlib
import secrets
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa
from sqlalchemy.engine.row import RowMapping
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.schema import (
    audit_log_entries_table,
    invitations_table,
    users_table,
    workspace_members_table,
    workspaces_table,
)
from backend.shared.db import metadata_session
from backend.shared.errors import (
    DuplicatePendingInvitation,
    InvalidCredentials,
    InvalidInvitationToken,
    InvitationAlreadyAccepted,
    InvitationAlreadyMember,
    InvitationEmailAlreadyRegistered,
    InvitationEmailMismatch,
    InvitationExpired,
    InvitationRevoked,
)
from backend.storage.mfa import require_second_factor
from backend.storage.sign_in_throttle import begin_password_check

# The single resolver shape every acceptance path plugs into
# `_accept_invitation_atomic` with. It runs INSIDE the locked transaction
# (see that function), receives the already-validated (not accepted/
# revoked/expired, or explicitly re-checked for idempotent replay) invitation
# row, and returns the target User id — creating a User row itself for the
# new-account path, verifying a password for the existing-account path, or
# just checking an email match for the authenticated path. Raising here
# (InvitationEmailAlreadyRegistered / InvalidCredentials /
# InvitationEmailMismatch) aborts the whole transaction, so no partial state
# is ever committed.
ResolveUser = Callable[[AsyncSession, RowMapping], Awaitable[uuid.UUID]]


@dataclass(frozen=True, slots=True)
class InvitationDraft:
    email: str
    role: str
    expires_in_days: int
    invited_by: uuid.UUID


@dataclass(frozen=True, slots=True)
class CreatedInvitation:
    id: uuid.UUID
    workspace_id: uuid.UUID
    email: str
    role: str
    invite_token: str
    created_at: datetime
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class PendingInvitation:
    id: uuid.UUID
    workspace_id: uuid.UUID
    email: str
    role: str
    created_at: datetime
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class RevokedInvitation:
    id: uuid.UUID
    workspace_id: uuid.UUID
    email: str
    role: str
    revoked_at: datetime


@dataclass(frozen=True, slots=True)
class AcceptedInvitation:
    invitation_id: uuid.UUID
    workspace_id: uuid.UUID
    user_id: uuid.UUID
    email: str
    # True when the resolved User already held this Workspace membership
    # BEFORE this call (created through some other path, or — for the
    # authenticated idempotent-replay case — created by this User's own
    # earlier, already-committed acceptance of this exact invitation).
    already_member: bool = False
    # The User's credential version, read in the acceptance transaction.
    # Issue the session cookie with it.
    auth_version: int = 0


@dataclass(frozen=True, slots=True)
class InvitationLookup:
    id: uuid.UUID
    workspace_id: uuid.UUID
    workspace_name: str
    email: str
    role: str
    expires_at: datetime


async def create(
    workspace_id: uuid.UUID,
    draft: InvitationDraft,
) -> CreatedInvitation:
    invite_token = secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    email = _normalize_email(draft.email)
    expires_at = now + timedelta(days=draft.expires_in_days)

    async with metadata_session() as session:
        try:
            await session.execute(
                sa.update(invitations_table)
                .where(
                    invitations_table.c.workspace_id == workspace_id,
                    sa.func.lower(invitations_table.c.email) == email,
                    invitations_table.c.accepted_at.is_(None),
                    invitations_table.c.revoked_at.is_(None),
                    invitations_table.c.expires_at < now,
                )
                .values(revoked_at=now)
            )
            result = await session.execute(
                sa.insert(invitations_table)
                .values(
                    workspace_id=workspace_id,
                    email=email,
                    role=draft.role,
                    token_hash=_hash_token(invite_token),
                    invited_by=draft.invited_by,
                    expires_at=expires_at,
                )
                .returning(
                    invitations_table.c.id,
                    invitations_table.c.workspace_id,
                    invitations_table.c.email,
                    invitations_table.c.role,
                    invitations_table.c.created_at,
                    invitations_table.c.expires_at,
                )
            )
            await session.commit()
        except IntegrityError as exc:
            await session.rollback()
            if "uq_invitations_workspace_email_pending" in str(exc):
                raise DuplicatePendingInvitation(
                    "A pending invitation already exists for that email."
                ) from exc
            raise

    row = result.mappings().one()
    return CreatedInvitation(
        id=row["id"],
        workspace_id=row["workspace_id"],
        email=row["email"],
        role=row["role"],
        invite_token=invite_token,
        created_at=row["created_at"],
        expires_at=row["expires_at"],
    )


async def list_pending_for_workspace(
    workspace_id: uuid.UUID,
) -> list[PendingInvitation]:
    now = datetime.now(UTC)
    async with metadata_session() as session:
        rows = await session.execute(
            sa.select(
                invitations_table.c.id,
                invitations_table.c.workspace_id,
                invitations_table.c.email,
                invitations_table.c.role,
                invitations_table.c.created_at,
                invitations_table.c.expires_at,
            )
            .where(
                invitations_table.c.workspace_id == workspace_id,
                invitations_table.c.accepted_at.is_(None),
                invitations_table.c.revoked_at.is_(None),
                invitations_table.c.expires_at > now,
            )
            .order_by(
                invitations_table.c.created_at.desc(),
                invitations_table.c.id.desc(),
            )
        )

    return [
        PendingInvitation(
            id=row["id"],
            workspace_id=row["workspace_id"],
            email=row["email"],
            role=row["role"],
            created_at=row["created_at"],
            expires_at=row["expires_at"],
        )
        for row in rows.mappings().all()
    ]


async def revoke_pending(
    workspace_id: uuid.UUID,
    invitation_id: uuid.UUID,
) -> RevokedInvitation | None:
    now = datetime.now(UTC)
    async with metadata_session() as session:
        result = await session.execute(
            sa.update(invitations_table)
            .where(
                invitations_table.c.workspace_id == workspace_id,
                invitations_table.c.id == invitation_id,
                invitations_table.c.accepted_at.is_(None),
                invitations_table.c.revoked_at.is_(None),
                invitations_table.c.expires_at > now,
            )
            .values(revoked_at=now)
            .returning(
                invitations_table.c.id,
                invitations_table.c.workspace_id,
                invitations_table.c.email,
                invitations_table.c.role,
                invitations_table.c.revoked_at,
            )
        )
        await session.commit()

    row = result.mappings().one_or_none()
    if row is None:
        return None

    return RevokedInvitation(
        id=row["id"],
        workspace_id=row["workspace_id"],
        email=row["email"],
        role=row["role"],
        revoked_at=row["revoked_at"],
    )


async def _resolve_new_account_user(
    session: AsyncSession,
    invitation: RowMapping,
    *,
    display_name: str,
    hashed_password: str,
) -> uuid.UUID:
    existing_user_row = await session.execute(
        sa.select(users_table.c.id).where(
            sa.func.lower(users_table.c.email) == invitation["email"]
        )
    )
    existing_user = existing_user_row.scalar_one_or_none()
    if existing_user is not None:
        raise InvitationEmailAlreadyRegistered(
            "An account already exists for this invited email."
        )

    created_user_id = uuid.uuid4()
    await session.execute(
        sa.insert(users_table).values(
            id=created_user_id,
            email=invitation["email"],
            display_name=display_name.strip(),
            hashed_password=hashed_password,
        )
    )
    return created_user_id


async def _resolve_existing_account_user(
    session: AsyncSession,
    invitation: RowMapping,
    *,
    password: str,
    code: str | None,
) -> uuid.UUID:
    # Shares the login budget for this email. Nothing has been written in this
    # transaction yet. A failed password or code commits only the failure count.
    check = await begin_password_check(session, invitation["email"])
    existing_user_row = await session.execute(
        sa.select(
            users_table.c.id,
            users_table.c.hashed_password,
        )
        .where(sa.func.lower(users_table.c.email) == invitation["email"])
        # Same lock order as login: throttle row, then the User.
        .with_for_update(read=True)
    )
    existing_user = existing_user_row.mappings().one_or_none()
    stored_hash = None if existing_user is None else existing_user["hashed_password"]
    if (
        not await check.password_matches(password, stored_hash)
        or existing_user is None
    ):
        raise InvalidCredentials("Invalid email or password")
    user_id = uuid.UUID(str(existing_user["id"]))
    # Raises SecondFactorRequired or InvalidSecondFactor before any write.
    await require_second_factor(check, user_id, code)
    await check.succeed()
    return user_id


async def _resolve_authenticated_user(
    session: AsyncSession,
    invitation: RowMapping,
    *,
    user_id: uuid.UUID,
    user_email: str,
) -> uuid.UUID:
    del session  # No DB lookup needed: the session already carries identity.
    if _normalize_email(user_email) != invitation["email"]:
        raise InvitationEmailMismatch(
            "Signed-in account email does not match this invitation."
        )
    return user_id


async def _auth_version(session: AsyncSession, user_id: uuid.UUID) -> int:
    version = await session.execute(
        sa.select(users_table.c.auth_version).where(users_table.c.id == user_id)
    )
    return version.scalar_one()


async def _has_membership(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
) -> bool:
    result = await session.execute(
        sa.select(workspace_members_table.c.user_id).where(
            workspace_members_table.c.workspace_id == workspace_id,
            workspace_members_table.c.user_id == user_id,
        )
    )
    return result.scalar_one_or_none() is not None


async def _accept_invitation_atomic(
    token: str,
    *,
    resolve_user: ResolveUser,
    idempotent_on_already_accepted: bool,
    reject_existing_membership: bool,
) -> AcceptedInvitation:
    """The ONE atomic storage command every acceptance path converges on.

    UX-004: the signed-out new-account, signed-out existing-account, and
    signed-in authenticated paths differ only in HOW the target User id is
    resolved (`resolve_user`) and in two policy switches — everything else
    (locking the invitation row, validating its state, creating the
    membership idempotently, marking it accepted, writing exactly one audit
    row) is this single function, so the three near-identical copies this
    program keeps finding cannot recur here.

    Locking: `SELECT ... FOR UPDATE` on the invitation row serializes
    concurrent acceptance attempts for the SAME token — a second request
    blocks until the first commits, then re-reads the now-`accepted_at`-set
    row. Combined with `idempotent_on_already_accepted`, two concurrent
    authenticated accepts from the same User produce exactly one
    `workspace_members` row and one audit entry: the first to acquire the
    lock does the writes; the second sees `accepted_at` already set, finds
    its own membership already present, and returns success without
    writing anything.

    ``idempotent_on_already_accepted``: when True (authenticated path only),
    an already-accepted invitation is not an error IF the resolved User
    already holds the resulting membership — a retried/double-submitted
    request, not a stale link. The signed-out paths keep their original,
    unconditional behavior (already accepted is always `InvitationAlready
    Accepted`, regardless of who is asking) so their existing tests and
    contract are untouched.

    ``reject_existing_membership``: when True (authenticated path only), a
    User who already held this Workspace's membership BEFORE this call
    raises `InvitationAlreadyMember` — the UX-004 spec calls this out as its
    own actionable frontend state. The signed-out existing-account path
    keeps its original permissive behavior (silently no-ops, matching
    `test_existing_user_already_in_workspace_accepts_invitation_cleanly`).
    """
    now = datetime.now(UTC)
    token_hash = _hash_token(token)

    async with metadata_session() as session:
        invitation_row = await session.execute(
            sa.select(
                invitations_table.c.id,
                invitations_table.c.workspace_id,
                invitations_table.c.email,
                invitations_table.c.role,
                invitations_table.c.accepted_at,
                invitations_table.c.revoked_at,
                invitations_table.c.expires_at,
            )
            .where(invitations_table.c.token_hash == token_hash)
            .with_for_update()
        )
        invitation = invitation_row.mappings().one_or_none()

        if invitation is None:
            raise InvalidInvitationToken("Invitation token is invalid.")

        if invitation["accepted_at"] is not None:
            if idempotent_on_already_accepted:
                user_id = await resolve_user(session, invitation)
                if await _has_membership(
                    session, invitation["workspace_id"], user_id
                ):
                    return AcceptedInvitation(
                        invitation_id=invitation["id"],
                        workspace_id=invitation["workspace_id"],
                        user_id=user_id,
                        email=invitation["email"],
                        already_member=True,
                        auth_version=await _auth_version(session, user_id),
                    )
            raise InvitationAlreadyAccepted("Invitation has already been accepted.")
        if invitation["revoked_at"] is not None:
            raise InvitationRevoked("Invitation has been revoked.")
        if invitation["expires_at"] <= now:
            raise InvitationExpired("Invitation has expired.")

        user_id = await resolve_user(session, invitation)
        auth_version = await _auth_version(session, user_id)

        has_membership = await _has_membership(
            session, invitation["workspace_id"], user_id
        )
        if has_membership and reject_existing_membership:
            raise InvitationAlreadyMember(
                "This account already belongs to this Workspace."
            )
        if not has_membership:
            try:
                await session.execute(
                    sa.insert(workspace_members_table).values(
                        workspace_id=invitation["workspace_id"],
                        user_id=user_id,
                        role=invitation["role"],
                    )
                )
            except IntegrityError:
                # Already serialized by FOR UPDATE on the invitation row;
                # handled defensively only.
                pass

        await session.execute(
            sa.update(invitations_table)
            .where(invitations_table.c.id == invitation["id"])
            .values(accepted_at=now)
        )
        await session.execute(
            sa.insert(audit_log_entries_table).values(
                workspace_id=invitation["workspace_id"],
                actor_user_id=user_id,
                event_type="workspace.invitation_accepted",
                target_type="invitation",
                target_id=str(invitation["id"]),
                payload={
                    "email": invitation["email"],
                    "role": invitation["role"],
                    "accepted_at": now.isoformat(),
                },
            )
        )
        await session.commit()

    return AcceptedInvitation(
        invitation_id=invitation["id"],
        workspace_id=invitation["workspace_id"],
        user_id=user_id,
        email=invitation["email"],
        already_member=has_membership,
        auth_version=auth_version,
    )


async def accept_for_new_user(
    token: str,
    *,
    display_name: str,
    hashed_password: str,
) -> AcceptedInvitation:
    return await _accept_invitation_atomic(
        token,
        resolve_user=functools.partial(
            _resolve_new_account_user,
            display_name=display_name,
            hashed_password=hashed_password,
        ),
        idempotent_on_already_accepted=False,
        reject_existing_membership=False,
    )


async def accept_for_existing_user(
    token: str,
    *,
    password: str,
    code: str | None = None,
) -> AcceptedInvitation:
    return await _accept_invitation_atomic(
        token,
        resolve_user=functools.partial(
            _resolve_existing_account_user,
            password=password,
            code=code,
        ),
        idempotent_on_already_accepted=False,
        reject_existing_membership=False,
    )


async def accept_for_authenticated_user(
    token: str,
    *,
    user_id: uuid.UUID,
    user_email: str,
) -> AcceptedInvitation:
    """UX-004: the signed-in acceptance path.

    Identity comes from the caller's already-resolved session
    (`user_id`/`user_email`) — never from the request payload — so a
    forged or stale body cannot claim a different account. See
    `_accept_invitation_atomic`'s docstring for the idempotent-replay and
    already-member policy this path opts into.
    """
    return await _accept_invitation_atomic(
        token,
        resolve_user=functools.partial(
            _resolve_authenticated_user,
            user_id=user_id,
            user_email=user_email,
        ),
        idempotent_on_already_accepted=True,
        reject_existing_membership=True,
    )


async def lookup_by_token(token: str) -> InvitationLookup:
    now = datetime.now(UTC)
    token_hash = _hash_token(token)

    async with metadata_session() as session:
        invitation_row = await session.execute(
            sa.select(
                invitations_table.c.id,
                invitations_table.c.workspace_id,
                workspaces_table.c.name.label("workspace_name"),
                invitations_table.c.email,
                invitations_table.c.role,
                invitations_table.c.expires_at,
                invitations_table.c.accepted_at,
                invitations_table.c.revoked_at,
            )
            .select_from(
                invitations_table.join(
                    workspaces_table,
                    workspaces_table.c.id == invitations_table.c.workspace_id,
                )
            )
            .where(invitations_table.c.token_hash == token_hash)
        )
        invitation = invitation_row.mappings().one_or_none()

    if invitation is None:
        raise InvalidInvitationToken("Invitation token is invalid.")
    if invitation["accepted_at"] is not None:
        raise InvitationAlreadyAccepted("Invitation has already been accepted.")
    if invitation["revoked_at"] is not None:
        raise InvitationRevoked("Invitation has been revoked.")
    if invitation["expires_at"] <= now:
        raise InvitationExpired("Invitation has expired.")

    return InvitationLookup(
        id=invitation["id"],
        workspace_id=invitation["workspace_id"],
        workspace_name=invitation["workspace_name"],
        email=invitation["email"],
        role=invitation["role"],
        expires_at=invitation["expires_at"],
    )


def _normalize_email(email: str) -> str:
    return email.strip().lower()


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
