from backend.api.routes.admin import router as admin_router
from backend.api.routes.auth import router as auth_router
from backend.api.routes.chat import router as chat_router
from backend.api.routes.configurator import router as configurator_router
from backend.api.routes.connections import router as connections_router
from backend.api.routes.conversations import router as conversations_router
from backend.api.routes.dashboards import router as dashboards_router
from backend.api.routes.datasets import router as datasets_router
from backend.api.routes.feedback import router as feedback_router
from backend.api.routes.imports import router as imports_router
from backend.api.routes.kept_answers import router as kept_answers_router
from backend.api.routes.model_checks import router as model_checks_router
from backend.api.routes.model_provider import router as model_provider_router
from backend.api.routes.pins import router as pins_router
from backend.api.routes.public_dashboards import router as public_dashboards_router
from backend.api.routes.rollout_flags import router as rollout_flags_router
from backend.api.routes.setup import router as setup_router
from backend.api.routes.trace import router as trace_router
from backend.api.routes.workspace import router as workspace_router

__all__ = [
    "auth_router",
    "admin_router",
    "chat_router",
    "configurator_router",
    "connections_router",
    "conversations_router",
    "dashboards_router",
    "datasets_router",
    "feedback_router",
    "imports_router",
    "kept_answers_router",
    "model_checks_router",
    "model_provider_router",
    "pins_router",
    "public_dashboards_router",
    "rollout_flags_router",
    "setup_router",
    "trace_router",
    "workspace_router",
]
