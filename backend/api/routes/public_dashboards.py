"""The share-link surface: one opaque token, then a signed-in member.

A share link opens only for a signed-in member of the Workspace that owns the
report (ADR 0011, amended 2026-10-01). The opaque token still resolves the
Dashboard, saved view and revocation state server-side; it never authorizes an
anonymous or outside viewer. Every route here:

- takes ``share_token`` from the PATH (never a query param, never a
  Workspace/Dashboard id) and resolves it GLOBALLY via
  ``resolve_share_token_globally`` — the only lookup key is the token's
  hash, so no caller-supplied or ambient Workspace state ever participates
  in deciding which Workspace/Dashboard is served;
- requires a session (the auth middleware answers an anonymous request with
  401, so the visitor can sign in and come back) and then membership of the
  token's Workspace. A signed-in non-member gets the same non-enumerating 404 as
  an unknown or revoked token;
- is read-only by construction (only GET methods are declared);
- delegates the actual response-building to the same private helpers the
  legacy ``/api/workspaces/{workspace_id}/dashboards/...`` routes use
  (``backend.api.routes.dashboards``), so behavior (widget remapping, filter
  application, saved-view application) never drifts between the two
  representations.

``PUBLIC_DASHBOARDS_PATH_PREFIX`` (defined in the auth middleware and
imported back here, to avoid a circular import) is the prefix the share
response headers are applied to — see
``backend/api/middleware/auth.py::PrivateResponseHeadersMiddleware``.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request, status

from backend.api.middleware.auth import PUBLIC_DASHBOARDS_PATH_PREFIX
from backend.api.routes.dashboards import (
    FilterValuesResponse,
    HydratedDashboardResponse,
    _get_dashboard_filter_values_response,
    _get_dashboard_response,
    _get_tile_data_response,
    _NonEnumeratingShareDenial,
)
from backend.permissions.resolver import resolve_role
from backend.storage.dashboard_sharing import (
    PublicDashboardContext,
    resolve_share_token_globally,
)

router = APIRouter(prefix=PUBLIC_DASHBOARDS_PATH_PREFIX)


async def _resolve_or_deny(
    share_token: str, request: Request
) -> PublicDashboardContext:
    """Resolve ``share_token`` globally and require a member of its Workspace.

    Every downstream helper re-resolves (and re-validates) the token itself,
    so this is not a "trust boundary" shortcut — it hands the downstream
    helpers a concrete dashboard_id (there is no path-supplied one here) and
    refuses a caller who is not a member of the report's Workspace before any
    of them runs. An unknown, revoked or expired token and a non-member all
    get the one stable 404.
    """
    context = await resolve_share_token_globally(share_token)
    if context is None:
        raise _NonEnumeratingShareDenial()
    user_id = getattr(request.state, "user_id", None)
    if user_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing auth context",
        )
    if await resolve_role(context.workspace_id, user_id) is None:
        raise _NonEnumeratingShareDenial()
    return context


@router.get("/{share_token}", response_model=HydratedDashboardResponse)
async def get_public_dashboard_endpoint(
    share_token: str,
    request: Request,
) -> HydratedDashboardResponse:
    context = await _resolve_or_deny(share_token, request)
    return await _get_dashboard_response(
        context.workspace_id,
        context.dashboard_id,
        request,
        share_token=share_token,
    )


@router.get("/{share_token}/tiles/{tile_id}/data", response_model=dict[str, object])
async def get_public_tile_data_endpoint(
    share_token: str,
    tile_id: str,
    request: Request,
    filters: Annotated[list[str] | None, Query()] = None,
    date_range: str | None = None,
    date_preset: str | None = None,
    force_refresh: bool = False,
) -> dict[str, object]:
    context = await _resolve_or_deny(share_token, request)
    return await _get_tile_data_response(
        context.workspace_id,
        context.dashboard_id,
        tile_id,
        request,
        share_token=share_token,
        filters=filters,
        date_range=date_range,
        date_preset=date_preset,
        force_refresh=force_refresh,
    )


@router.get("/{share_token}/filter-values", response_model=FilterValuesResponse)
async def get_public_dashboard_filter_values_endpoint(
    share_token: str,
    request: Request,
    column: str,
    filters: Annotated[list[str] | None, Query()] = None,
) -> FilterValuesResponse:
    context = await _resolve_or_deny(share_token, request)
    return await _get_dashboard_filter_values_response(
        context.workspace_id,
        context.dashboard_id,
        request,
        column,
        share_token=share_token,
        filters=filters,
    )
