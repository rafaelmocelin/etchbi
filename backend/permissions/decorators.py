from __future__ import annotations

import uuid
from typing import cast

from fastapi import Depends, Request
from fastapi.params import Depends as DependsParam

from backend.permissions.denial_telemetry import log_authorization_denied
from backend.permissions.resolver import Capability, has_capability
from backend.permissions.resolver import resolve as resolve
from backend.permissions.resolver import resolve_role as resolve_role
from backend.shared.errors import (
    PermissionDenied,
    SessionInvalidCode,
    SessionInvalidError,
)

__all__ = ["require_capability"]


def require_capability(capability: Capability) -> DependsParam:
    """FastAPI dependency that guards a route by workspace capability.

    Use in route ``dependencies=[...]`` lists::

        @router.get(
            "/datasets/{dataset_id}",
            dependencies=[require_capability(Capability.VIEW_DATASET)],
        )

    Expects ``request.state.user_id`` (set by upstream auth middleware)
    and ``workspace_id`` as a UUID path parameter.

    UX-016: two genuinely different denials used to collapse into the same
    plain 403. This dependency now tells them apart:

    - No active ``workspace_members`` row at all for (workspace_id, user_id)
      means the session itself is dead — the user was removed from this
      Workspace, or never belonged to it — so this raises
      `SessionInvalidError(MEMBERSHIP_REVOKED)`, mapped by the app's shared
      handler to a typed 401 with a cleared cookie. That is the signal the
      frontend needs to run session recovery instead of rendering a
      page-local error.
    - An ACTIVE member whose role simply lacks this capability is an
      ordinary, legitimate denial and still raises `PermissionDenied` (403)
      exactly as before.

    Both branches happen as a FastAPI dependency, before the route handler
    (and therefore before ``resolve_authorized_conversation``) ever runs, and
    both still emit the same privacy-safe ``conversation_authorization_denied``
    event — tagged ``route_category="route"`` — so neither denial is a silent
    failure invisible to denial telemetry.
    """

    async def dependency(
        workspace_id: uuid.UUID,
        request: Request,
    ) -> None:
        if not hasattr(request.state, "user_id"):
            raise PermissionDenied("Unauthenticated request")

        user_id: uuid.UUID = request.state.user_id
        role = await resolve_role(workspace_id, user_id)

        if role is None:
            log_authorization_denied(
                action=f"require_capability:{capability.value}",
                required_workspace_capability=capability,
                route_category="route",
            )
            raise SessionInvalidError(
                SessionInvalidCode.MEMBERSHIP_REVOKED,
                "Membership in this Workspace was revoked.",
            )

        if not has_capability(role, capability):
            log_authorization_denied(
                action=f"require_capability:{capability.value}",
                required_workspace_capability=capability,
                route_category="route",
            )
            raise PermissionDenied(f"Missing capability: {capability}")

    # UX-006 Slice D — the capability is otherwise only visible inside this
    # closure. Publishing it on the dependency callable lets the route
    # inventory (backend/api/tests/test_route_capability_contract.py) read what
    # every endpoint actually requires straight off the live app, rather than a
    # hand-kept second list. Runtime behaviour is unaffected.
    dependency.required_capability = capability  # type: ignore[attr-defined]

    return cast(DependsParam, Depends(dependency))
