"""Workspace-scoped capability resolver and FastAPI dependency decorator."""

from backend.permissions.conversation_access import (
    AuthorizedConversation,
    resolve_authorized_conversation,
)
from backend.permissions.dashboard_access import (
    filter_dashboard_view_access,
    resolve_dashboard_edit_access,
    resolve_dashboard_share_manage,
    resolve_dashboard_view_access,
)
from backend.permissions.dataset_access import (
    DatasetAccess,
    require_dataset_access,
    resolve_dataset_access,
)
from backend.permissions.decorators import require_capability
from backend.permissions.denial_telemetry import log_authorization_denied
from backend.permissions.resolver import (
    Capability,
    Role,
    has_capability,
    resolve,
    resolve_role,
)

__all__ = [
    "Capability",
    "DatasetAccess",
    "Role",
    "AuthorizedConversation",
    "has_capability",
    "filter_dashboard_view_access",
    "log_authorization_denied",
    "require_capability",
    "resolve_dashboard_edit_access",
    "resolve_dashboard_share_manage",
    "resolve_dashboard_view_access",
    "resolve_authorized_conversation",
    "require_dataset_access",
    "resolve",
    "resolve_role",
    "resolve_dataset_access",
]
