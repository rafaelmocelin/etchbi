from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path, PurePosixPath

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import Response
from starlette.routing import Route
from starlette.types import Scope
from structlog.contextvars import bind_contextvars, clear_contextvars

from backend.api.health import router as health_router
from backend.api.middleware.auth import (
    AuthContextMiddleware,
    PrivateResponseHeadersMiddleware,
    check_browser_membership,
)
from backend.api.routes import (
    admin_router,
    auth_router,
    chat_router,
    configurator_router,
    connections_router,
    conversations_router,
    dashboards_router,
    datasets_router,
    feedback_router,
    imports_router,
    kept_answers_router,
    model_checks_router,
    model_provider_router,
    pins_router,
    public_dashboards_router,
    rollout_flags_router,
    setup_router,
    trace_router,
    workspace_router,
)
from backend.api.routes.password_recovery import router as password_recovery_router
from backend.auth.session_cookie import clear_session_cookie
from backend.mcp_server.oauth import router as mcp_oauth_router
from backend.mcp_server.transport import BearerEndpoint, create_manager
from backend.query.adapters.registry import check_installation
from backend.shared.config import get_settings
from backend.shared.errors import (
    ConnectionChanged,
    ConnectionRefused,
    ConnectionValidationFailed,
    CustomerConnectionError,
    CustomerDBQueryError,
    DuplicatePendingInvitation,
    EtchBIError,
    InstallAlreadySetUp,
    InvalidInvitationToken,
    InvitationAlreadyAccepted,
    InvitationAlreadyMember,
    InvitationEmailAlreadyRegistered,
    InvitationEmailMismatch,
    InvitationExpired,
    InvitationRevoked,
    ModelRateLimitError,
    ModelRequestRejected,
    ModelTransientError,
    PermissionDenied,
    ReadingUpdateFailed,
    ReadOnlyRoleRequired,
    SessionInvalidCode,
    SessionInvalidError,
    SetupEmailAlreadyRegistered,
    WorkspaceSwitchDenied,
)
from backend.shared.logging import configure_logging
from backend.shared.runtime_preflight import runtime_identity
from backend.storage.operations_dataset import provision_operations_dataset

_access_log = logging.getLogger("etchbi.access")
_HTTP_METHODS = frozenset({"HEAD", "GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"})

DEV_FRONTEND_ORIGIN = "http://localhost:5173"


def create_app() -> FastAPI:
    check_installation()
    settings = get_settings()
    configure_logging(settings.log_level)
    frontend_dist_dir = Path(settings.frontend_dist_dir)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        with runtime_identity("api", settings):
            if settings.etchbi_provision_ops:
                await provision_operations_dataset()
            application.state.mcp_manager = create_manager()
            async with application.state.mcp_manager.run():
                yield

    app = FastAPI(lifespan=lifespan, dependencies=[Depends(check_browser_membership)])
    # Bound password hashing and its database connections together. Keep the
    # semaphore on this application so separate event loops never share it.
    app.state.password_slots = asyncio.Semaphore(8)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[DEV_FRONTEND_ORIGIN],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(AuthContextMiddleware)
    # Added last, so it wraps outermost and also covers the non-enumerating
    # 404 that short-circuits before any public route handler runs.
    app.add_middleware(PrivateResponseHeadersMiddleware)
    app.router.routes.append(
        Route("/mcp", BearerEndpoint(), methods=["POST", "GET", "DELETE"])
    )
    app.include_router(health_router)
    app.include_router(auth_router)
    app.include_router(password_recovery_router)
    app.include_router(mcp_oauth_router)
    app.include_router(admin_router)
    app.include_router(connections_router)
    app.include_router(datasets_router)
    app.include_router(imports_router)
    app.include_router(configurator_router)
    app.include_router(chat_router)
    app.include_router(conversations_router)
    app.include_router(trace_router)
    app.include_router(feedback_router)
    app.include_router(kept_answers_router)
    app.include_router(pins_router)
    app.include_router(rollout_flags_router)
    app.include_router(dashboards_router)
    app.include_router(public_dashboards_router)
    app.include_router(workspace_router)
    app.include_router(model_provider_router)
    app.include_router(model_checks_router)
    app.include_router(setup_router)

    @app.exception_handler(PermissionDenied)
    async def permission_denied_handler(
        request: Request, exc: PermissionDenied
    ) -> JSONResponse:
        del request
        return JSONResponse(
            status_code=403,
            content={"code": exc.__class__.__name__, "detail": str(exc)},
        )

    @app.exception_handler(ConnectionChanged)
    @app.exception_handler(ConnectionValidationFailed)
    async def connection_validation_handler(
        request: Request,
        exc: ConnectionValidationFailed | ConnectionChanged,
    ) -> JSONResponse:
        del request
        return JSONResponse(
            status_code=409 if isinstance(exc, ConnectionChanged) else 400,
            content={"code": exc.__class__.__name__, "detail": str(exc)},
        )

    @app.exception_handler(ReadOnlyRoleRequired)
    async def read_only_role_required_handler(
        request: Request,
        exc: ReadOnlyRoleRequired,
    ) -> JSONResponse:
        del request
        return JSONResponse(
            status_code=400,
            content={"code": exc.__class__.__name__, "detail": str(exc)},
        )

    @app.exception_handler(SessionInvalidError)
    async def session_invalid_handler(
        request: Request,
        exc: SessionInvalidError,
    ) -> JSONResponse:
        # UX-016: 401, not 403 and not this codebase's resource
        # non-enumerating 404 — see `SessionInvalidError`'s docstring for why
        # a session failure is a different kind of denial. Terminal
        # invalidation clears the cookie here, in the one place both
        # `GET /api/auth/session` and `require_active_session` funnel
        # through, so a revoked session cannot be replayed by keeping the
        # stale cookie around.
        del request
        response = JSONResponse(
            status_code=401,
            content={
                "code": exc.code.value,
                "detail": str(exc),
                "other_workspaces": list(exc.other_workspaces),
            },
        )
        clear_session_cookie(response, settings=get_settings())
        return response

    @app.exception_handler(WorkspaceSwitchDenied)
    async def workspace_switch_denied_handler(
        request: Request,
        exc: WorkspaceSwitchDenied,
    ) -> JSONResponse:
        # UX-004: deliberately the ONE place this type is turned into a
        # response, and deliberately does NOT call clear_session_cookie —
        # see the class docstring. The caller's existing session in its
        # current Workspace must survive a rejected switch attempt
        # untouched.
        del request
        return JSONResponse(
            status_code=_workspace_switch_denied_status_code(exc.code),
            content={"code": exc.code.value, "detail": str(exc)},
        )

    @app.exception_handler(EtchBIError)
    async def etchbi_error_handler(request: Request, exc: EtchBIError) -> JSONResponse:
        del request
        return JSONResponse(
            status_code=_etchbi_error_status_code(exc),
            content={"code": exc.__class__.__name__, "detail": str(exc)},
        )

    if frontend_dist_dir.is_dir():
        app.mount(
            "/", _SinglePageApp(directory=frontend_dist_dir, html=True), name="ui"
        )

    @app.middleware("http")
    async def correlation_id_middleware(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        correlation_id = request.headers.get("x-correlation-id", str(uuid.uuid4()))
        clear_contextvars()
        bind_contextvars(correlation_id=correlation_id)
        request.state.correlation_id = correlation_id

        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
        finally:
            clear_contextvars()
            # The URL can contain a share credential even without a query.
            # A denial before routing has no template. Never fall back to the path.
            route = request.scope.get("route")
            template = route.path if isinstance(route, Route) else "<unrouted>"
            method = request.method if request.method in _HTTP_METHODS else "OTHER"
            _access_log.info("HTTP %s %s %d", method, template, status)

        response.headers["x-correlation-id"] = correlation_id
        return response

    return app


def _etchbi_error_status_code(exc: EtchBIError) -> int:
    if isinstance(exc, ModelRateLimitError):
        return 429
    if isinstance(
        exc,
        (
            ModelTransientError,
            ConnectionRefused,
            CustomerConnectionError,
            CustomerDBQueryError,
        ),
    ):
        return 503
    if isinstance(exc, (ReadingUpdateFailed, ModelRequestRejected)):
        return 502
    if isinstance(
        exc,
        (
            DuplicatePendingInvitation,
            InstallAlreadySetUp,
            SetupEmailAlreadyRegistered,
        ),
    ):
        return 409
    if isinstance(exc, InvalidInvitationToken):
        return 404
    if isinstance(exc, InvitationExpired):
        return 410
    if isinstance(
        exc,
        (
            InvitationRevoked,
            InvitationAlreadyAccepted,
            InvitationEmailAlreadyRegistered,
            InvitationAlreadyMember,
        ),
    ):
        return 409
    # UX-004: the signed-in account is simply not the invitation's intended
    # recipient — an authorization-style denial on this one action, not a
    # missing/expired/conflicting-state fact about the invitation itself.
    if isinstance(exc, InvitationEmailMismatch):
        return 403
    return 400


class _SinglePageApp(StaticFiles):
    """The built UI, with index.html for client-side routes.

    A reload or a shared link such as /datasets/<id>/reports reaches the server, which
    has no file at that path. Paths that look like files, and anything under /api, keep
    their 404 so a missing asset or an unknown API route is not answered with HTML.
    """

    async def get_response(self, path: str, scope: Scope) -> Response:
        try:
            response = await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            name = PurePosixPath(path).name
            if exc.status_code != 404 or path.split("/", 1)[0] == "api" or "." in name:
                raise
            response = await super().get_response("index.html", scope)

        # Entry pages and downloads keep their URLs across upgrades. Let the
        # browser reuse an unchanged file, but check its ETag before serving
        # an old index whose hashed bundles may no longer exist.
        if not path.startswith("assets/"):
            response.headers["Cache-Control"] = "no-cache"
        return response


def _workspace_switch_denied_status_code(code: SessionInvalidCode) -> int:
    if code is SessionInvalidCode.WORKSPACE_UNAVAILABLE:
        return 404
    # MEMBERSHIP_REVOKED covers both "never was a member" and "was removed"
    # for the switch TARGET — same collapse `resolve_session_context`
    # already makes for the current Workspace, reused here rather than
    # inventing a second vocabulary. 403: an active caller lacking
    # authorization for a specific resource, not a dead session (401).
    return 403
