"""The single source of truth for "is this signed session still usable."

UX-016: the signed cookie carries a User id and a Workspace id, and until now
different layers trusted different subsets of that pair — the auth middleware
never touched the database at all (it is a "temporary shim," by its own
docstring), `GET /api/auth/session` checked only that the User row still
existed, and most mutation routes were incidentally protected because
`require_capability` denies a capability lookup with no matching
`workspace_members` row. A revoked member could still hit `/api/auth/session`,
`GET /me`, and any route that only asserts workspace-path/cookie agreement
and get back what looks like a live session.

`resolve_session_context` is the one place that answers the full question —
User exists, Workspace exists, an ACTIVE `workspace_members` row exists for
that pair, and (from that row) the actor's role and derived capabilities. It
is used by both `GET /api/auth/session` and the `require_active_session`
FastAPI dependency (`backend/api/middleware/auth.py`), so the two call sites
can never independently drift into disagreeing about what a valid session is.

No caching. Every call re-reads `workspace_members` fresh, so a revoke or
role change is effective on the very next request — there is no exposure
window to bound or document. If a future load-bearing reason to cache this
check ever appears, it must come with a capped TTL and an explicit
invalidation hook on revoke/role-change, per the UX-016 contract; until then,
correctness wins over the DB round-trip.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from datetime import datetime

import sqlalchemy as sa

from backend.models.schema import (
    users_table,
    workspace_members_table,
    workspaces_table,
)
from backend.permissions.resolver import Capability, Role, has_capability
from backend.shared.db import metadata_session
from backend.shared.errors import SessionInvalidCode, SessionInvalidError
from backend.storage import audit_log

__all__ = [
    "SessionContext",
    "resolve_session_context",
    "capability_strings",
    "capabilities_version",
]


@dataclass(frozen=True, slots=True)
class SessionContext:
    user_id: uuid.UUID
    user_email: str
    workspace_id: uuid.UUID
    workspace_name: str
    membership_since: datetime
    role: Role
    capabilities: frozenset[Capability]
    # Other Workspaces this User is still an active member of, distinct from
    # the signed Workspace. Populated on success too (not only on failure) so
    # a caller can offer a switcher pre-emptively; UX-016 only requires the
    # facts be available, the chooser UI itself is later UX-004 scope.
    other_memberships: tuple[dict[str, str], ...]


async def resolve_session_context(
    user_id: uuid.UUID,
    workspace_id: uuid.UUID,
    *,
    emit_audit_on_invalidation: bool = False,
) -> SessionContext:
    """Validate a (user_id, workspace_id) pair and resolve its full context.

    Raises `SessionInvalidError` with a machine-readable `code` — never human
    copy the client would have to parse — distinguishing:

    - ``session_invalid``: the User row itself no longer exists.
    - ``workspace_unavailable``: the Workspace row no longer exists.
    - ``membership_revoked``: both exist, but this User has no active
      `workspace_members` row for this Workspace (never was a member, or was
      removed by `DELETE /api/workspaces/{id}/members/{member_id}`).

    ``emit_audit_on_invalidation`` writes a `session.invalidated` audit-log
    entry, scoped to the signed Workspace, when the failure is
    ``membership_revoked`` (the only code where both a valid workspace_id and
    a valid actor user_id exist to attribute an entry to — `session_invalid`
    has no live User row and `workspace_unavailable` has no live Workspace
    row to satisfy the audit table's foreign keys). It is opt-in and used
    only by the `/api/auth/session` hydration call site: that call happens at
    a bounded cadence (app boot, tab refocus), so it is a meaningful signal.
    The `require_active_session` dependency runs on every protected request
    and does NOT pass it, so a client that keeps hammering a dead session
    does not flood the workspace audit log. The event never carries cookie
    values, tokens, or other session material — only the category
    (``membership_revoked``) and the identifiers already visible in the
    workspace's own audit log (actor id, target type/id).
    """
    async with metadata_session() as session:
        user_row = await session.execute(
            sa.select(users_table.c.email).where(users_table.c.id == user_id)
        )
        user = user_row.mappings().one_or_none()

        workspace_row = await session.execute(
            sa.select(workspaces_table.c.name).where(
                workspaces_table.c.id == workspace_id
            )
        )
        workspace = workspace_row.mappings().one_or_none()

        memberships: list[sa.engine.row.RowMapping] = []
        if user is not None:
            membership_rows = await session.execute(
                sa.select(
                    workspace_members_table.c.workspace_id,
                    workspace_members_table.c.role,
                    workspace_members_table.c.created_at,
                    workspaces_table.c.name.label("workspace_name"),
                )
                .select_from(
                    workspace_members_table.join(
                        workspaces_table,
                        workspaces_table.c.id
                        == workspace_members_table.c.workspace_id,
                    )
                )
                .where(workspace_members_table.c.user_id == user_id)
            )
            memberships = list(membership_rows.mappings().all())

    if user is None:
        raise SessionInvalidError(
            SessionInvalidCode.SESSION_INVALID,
            "Session user no longer exists.",
        )

    other_memberships = tuple(
        {
            "workspace_id": str(m["workspace_id"]),
            "workspace_name": m["workspace_name"],
            "role": m["role"],
        }
        for m in memberships
        if m["workspace_id"] != workspace_id
    )

    if workspace is None:
        raise SessionInvalidError(
            SessionInvalidCode.WORKSPACE_UNAVAILABLE,
            "Session workspace no longer exists.",
            other_workspaces=other_memberships,
        )

    active = next(
        (m for m in memberships if m["workspace_id"] == workspace_id),
        None,
    )
    if active is None:
        if emit_audit_on_invalidation:
            await audit_log.record(
                workspace_id,
                user_id,
                "session.invalidated",
                "session",
                str(user_id),
                {"reason": SessionInvalidCode.MEMBERSHIP_REVOKED.value},
            )
        raise SessionInvalidError(
            SessionInvalidCode.MEMBERSHIP_REVOKED,
            "Membership in this Workspace was revoked.",
            other_workspaces=other_memberships,
        )

    role = Role(active["role"])
    return SessionContext(
        user_id=user_id,
        user_email=user["email"],
        workspace_id=workspace_id,
        workspace_name=workspace["name"],
        membership_since=active["created_at"],
        role=role,
        # Driven by the live `Capability` enum + `has_capability` (which reads
        # `permissions/resolver.py`'s own `_MATRIX`) — never a second,
        # hand-maintained list. Adding a `Capability` member automatically
        # flows through here for every role; whether a given role actually
        # gets it is still decided solely by the matrix.
        capabilities=frozenset(
            capability for capability in Capability if has_capability(role, capability)
        ),
        other_memberships=other_memberships,
    )


def capability_strings(capabilities: frozenset[Capability]) -> tuple[str, ...]:
    """The wire representation of a capability set: sorted string values.

    Sorted so the JSON body and the version hash below never depend on
    `frozenset` iteration order, which Python does not guarantee stable
    across processes.
    """
    return tuple(sorted(capability.value for capability in capabilities))


def capabilities_version(role: Role, capabilities: frozenset[Capability]) -> str:
    """A marker the frontend can diff to detect "my capabilities changed."

    Deliberately not a timestamp: two identical requests each mint a
    different current time, so a timestamp would look "changed" even when
    nothing did — the opposite of what UX-006 needs (stable across identical
    requests). Deliberately not a `workspace_members` row version either:
    that table has no `updated_at` column (only `created_at`), and even if it
    did, a raw row version would still fail to distinguish two different
    roles that happen to carry the same effective capability set, or notice
    that the SAME role now carries different capabilities because the
    matrix changed under a deploy — both of which are exactly "my
    capabilities changed" from the frontend's point of view.

    So: a SHA-256 digest over the role value plus its sorted capability
    strings, truncated to 16 hex characters for a compact wire value. It is
    a pure function of (role, capabilities) — stable across repeated reads
    of the same pair, and changes whenever either the role or the resolved
    capability set changes, including a same-named role whose grants moved
    under a code deploy.
    """
    payload = f"{role.value}|{','.join(capability_strings(capabilities))}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
