"""Shared privacy-safe authorization-denial telemetry.

The `conversation_authorization_denied` event carries ONLY denial
*categories* — `authorization_action`, `required_dataset_access`,
`required_workspace_capability`, `route_category` — and deliberately NO
entity identifiers (no user id, conversation id, turn id, dataset id, or
workspace id). That non-disclosure property is a requirement, not an
accident: it is what makes this event safe to log, alert on, and dashboard
without a privacy/data-handling review.

Two call sites emit it:

* `conversation_access.resolve_authorized_conversation` — a Conversation/Turn
  lookup denies access after the route handler has already started running
  (``route_category="conversation"`` or ``"turn"``).
* `decorators.require_capability` (and, in principle, any other
  dependency-level guard) — a FastAPI ``dependencies=[...]`` check denies
  *before* the route handler ever runs (``route_category="route"``).

Both funnel through this one function so the emitted event stays
byte-for-byte consistent regardless of which layer caught the denial.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Literal

from backend.permissions.resolver import Capability

if TYPE_CHECKING:
    # Import-time only: `dataset_access` imports this module too (to emit
    # telemetry from `require_dataset_access`'s own denial branch), so a
    # top-level runtime import here would be circular. `from __future__
    # import annotations` (above) already defers every annotation in this
    # file to a string, so the real class is never needed at runtime.
    from backend.permissions.dataset_access import DatasetAccess

__all__ = ["RouteCategory", "log_authorization_denied"]

logger = logging.getLogger(__name__)

RouteCategory = Literal["conversation", "turn", "route"]


def log_authorization_denied(
    *,
    action: str,
    required_dataset_access: DatasetAccess | None = None,
    required_workspace_capability: Capability | None = None,
    route_category: RouteCategory,
    target_logger: logging.Logger | None = None,
) -> None:
    """Emit the `conversation_authorization_denied` structured log event.

    Only denial categories are logged — never an entity identifier.

    ``target_logger`` lets a caller route the event through its own module
    logger instead of this module's. `conversation_access` does this so its
    existing telemetry assertions keep patching a single, stable target.
    """
    (target_logger if target_logger is not None else logger).info(
        "conversation_authorization_denied",
        extra={
            "authorization_action": action,
            "required_dataset_access": (
                required_dataset_access.value
                if required_dataset_access is not None
                else None
            ),
            "required_workspace_capability": (
                required_workspace_capability.value
                if required_workspace_capability is not None
                else None
            ),
            "route_category": route_category,
        },
    )
