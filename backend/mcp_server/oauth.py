"""Optional Read sign-in for registered clients with fixed callbacks."""

from __future__ import annotations

import json
import re
import secrets
import time
from dataclasses import asdict, dataclass
from urllib.parse import parse_qsl, urlencode, urlsplit

import httpx
from cryptography.fernet import InvalidToken
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field

from backend.auth.session_context import resolve_session_context
from backend.auth.session_cookie import (
    SESSION_COOKIE_NAME,
    InvalidSessionCookie,
    decode_session_cookie,
)
from backend.shared.config import McpClient, get_settings
from backend.shared.db import metadata_session
from backend.storage import mcp_oauth as grants
from backend.storage.account_security import lock_current_credentials


@dataclass(frozen=True)
class Registration:
    name: McpClient
    client_id: str
    callback: str


CHATGPT = Registration(
    McpClient.CHATGPT,
    "https://chatgpt.com/oauth/client.json",
    "https://chatgpt.com/connector_platform_oauth_redirect",
)
CLAUDE = Registration(
    McpClient.CLAUDE,
    "https://claude.ai/oauth/mcp-oauth-client-metadata",
    "https://claude.ai/api/mcp/auth_callback",
)
_CLIENTS = {client.client_id: client for client in (CHATGPT, CLAUDE)}
SCOPE = "etchbi.read"
HEADERS = {
    "Cache-Control": "no-store",
    "Pragma": "no-cache",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
}
router = APIRouter(include_in_schema=False)


def _issuer() -> str:
    issuer = get_settings().etchbi_mcp_oauth_origin
    if not issuer:
        raise HTTPException(404, "Assistant sign-in is not configured.")
    return issuer


def challenge() -> str:
    origin = get_settings().etchbi_mcp_oauth_origin
    if not origin:
        return "Bearer"
    metadata = origin + "/.well-known/oauth-protected-resource/mcp"
    return f'Bearer resource_metadata="{metadata}", scope="{SCOPE}"'


def _error(code: str) -> JSONResponse:
    return JSONResponse({"error": code}, 400, headers=HEADERS)


@router.get("/.well-known/oauth-protected-resource")
@router.get("/.well-known/oauth-protected-resource/mcp")
async def resource_metadata() -> dict:
    base = _issuer()
    return {
        "resource": base + "/mcp",
        "resource_name": "EtchBI",
        "authorization_servers": [base],
        "bearer_methods_supported": ["header"],
        "scopes_supported": [SCOPE],
    }


@router.get("/.well-known/oauth-authorization-server")
async def authorization_metadata() -> dict:
    base = _issuer()
    return {
        "issuer": base,
        "authorization_endpoint": base + "/mcp/oauth/authorize",
        "token_endpoint": base + "/mcp/oauth/token",
        "revocation_endpoint": base + "/mcp/oauth/revoke",
        "client_id_metadata_document_supported": True,
        "authorization_response_iss_parameter_supported": True,
        "token_endpoint_auth_methods_supported": ["none"],
        "revocation_endpoint_auth_methods_supported": ["none"],
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "scopes_supported": [SCOPE],
    }


# The network target is a constant. Never fetch a URL supplied by a caller.
_client_valid_until: dict[McpClient, float] = {}


async def _registered_client(client: Registration) -> bool:
    if time.monotonic() < _client_valid_until.get(client.name, 0):
        return True
    try:
        async with httpx.AsyncClient(
            follow_redirects=False, timeout=5, trust_env=False
        ) as http:
            response = await http.get(client.client_id)
            response.raise_for_status()
        doc = response.json()
        if (
            isinstance(doc, dict)
            and doc.get("client_id") == client.client_id
            and isinstance(doc.get("redirect_uris"), list)
            and client.callback in doc["redirect_uris"]
            and (
                doc.get("token_endpoint_auth_method") == "none"
                or (
                    isinstance(doc.get("token_endpoint_auth_methods_supported"), list)
                    and "none" in doc["token_endpoint_auth_methods_supported"]
                )
            )
        ):
            _client_valid_until[client.name] = time.monotonic() + 300
            return True
    except (httpx.HTTPError, ValueError):
        pass
    return False


@router.get("/mcp/oauth/authorize")
async def authorize(request: Request) -> Response:
    issuer = _issuer()
    q = request.query_params
    state = q.get("state", "")
    verifier_hash = q.get("code_challenge", "")
    client = _CLIENTS.get(q.get("client_id", ""))
    if (
        len(q.multi_items()) != len(q)
        or client is None
        or client.name not in get_settings().enabled_mcp_clients
        or q.get("redirect_uri") != client.callback
        or q.get("resource") != issuer + "/mcp"
        or q.get("response_type") != "code"
        or q.get("code_challenge_method") != "S256"
        or not re.fullmatch(r"[A-Za-z0-9_-]{43}", verifier_hash)
        or not re.fullmatch(r"[!-~]{1,2048}", state)
    ):
        return _error("invalid_request")
    if q.get("scope", SCOPE) != SCOPE:
        return _error("invalid_scope")
    if not await _registered_client(client):
        return _error("unauthorized_client")
    # The fragment survives sign-in without being sent in HTTP logs or referrers.
    intent = grants.envelope(b"consent").encrypt(
        json.dumps(
            [state, verifier_hash, secrets.token_urlsafe(32), client.client_id]
        ).encode()
    )
    app = get_settings().etchbi_public_app_url
    return RedirectResponse(
        f"{app}/connect/assistant#{intent.decode()}", 303, headers=HEADERS
    )


class Consent(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    request: str = Field(max_length=5200, min_length=80)
    user_id: str
    workspace_id: str
    decision: bool | None = None


@router.post("/api/auth/assistant-consent")
async def consent(request: Request, body: Consent) -> Response:
    issuer = _issuer()
    settings = get_settings()
    origin = urlsplit(settings.etchbi_public_app_url)
    if (
        request.headers.get("origin") != f"{origin.scheme}://{origin.netloc}"
        or request.headers.get("sec-fetch-site", "same-origin") != "same-origin"
        or request.headers.get("content-type", "").partition(";")[0]
        != "application/json"
    ):
        return JSONResponse({"error": "invalid_origin"}, 403, headers=HEADERS)
    # Never accept a dev header or bootstrap identity in lieu of explicit sign-in.
    try:
        session_id = decode_session_cookie(
            request.cookies.get(SESSION_COOKIE_NAME, ""),
            secret=settings.etchbi_session_secret,
        )
    except InvalidSessionCookie:
        return JSONResponse({"error": "sign_in_required"}, 401, headers=HEADERS)
    if (
        str(session_id.workspace_id) != body.workspace_id
        or str(session_id.user_id) != body.user_id
        or request.state.user_id != session_id.user_id
        or request.state.workspace_id != session_id.workspace_id
    ):
        return JSONResponse({"error": "session_changed"}, 403, headers=HEADERS)
    context = await resolve_session_context(session_id.user_id, session_id.workspace_id)
    try:
        payload = json.loads(
            grants.envelope(b"consent").decrypt(
                body.request.encode(), ttl=grants.APPROVAL_SECONDS
            )
        )
        if len(payload) == 3:  # A signed request from the ChatGPT-only release.
            payload.append(CHATGPT.client_id)
        state, verifier_hash, request_id, client_id = payload
        client = _CLIENTS.get(client_id)
        if client is None or client.name not in settings.enabled_mcp_clients:
            return _error("unauthorized_client")
        if body.decision is None:
            return JSONResponse(
                {
                    "client": client.name,
                    "workspace": context.workspace_name,
                    "email": context.user_email,
                    "resource": issuer + "/mcp",
                    "days": grants.REFRESH_DAYS,
                },
                headers=HEADERS,
            )
        async with metadata_session() as session, session.begin():
            await lock_current_credentials(session, context.user_id, session_id)
            code = await grants.decide(
                session,
                workspace=context.workspace_id,
                user=context.user_id,
                request_id=request_id,
                challenge=verifier_hash,
                approved=body.decision,
                client=client.name,
            )
    except (ValueError, InvalidToken):
        return _error("invalid_request")
    params = {"state": state, "iss": issuer}
    if code:
        params["code"] = code
    else:
        params["error"] = "access_denied"
    return JSONResponse(
        {"redirect": client.callback + "?" + urlencode(params)}, headers=HEADERS
    )


async def _form(request: Request) -> dict[str, str]:
    if (
        "authorization" in request.headers
        or request.query_params
        or request.headers.get("content-type", "").partition(";")[0]
        != "application/x-www-form-urlencoded"
    ):
        return {}
    raw = bytearray()
    async for piece in request.stream():
        if len(raw) + len(piece) > 16384:
            return {}
        raw.extend(piece)
    try:
        items = parse_qsl(
            raw.decode(),
            keep_blank_values=True,
            strict_parsing=True,
            max_num_fields=15,
            errors="strict",
        )
    except ValueError:
        return {}
    fields = dict(items)
    if len(items) != len(fields) or "client_secret" in fields:
        return {}
    return fields


@router.post("/mcp/oauth/token")
async def token(request: Request) -> Response:
    resource = _issuer() + "/mcp"
    fields = await _form(request)
    client = _CLIENTS.get(fields.get("client_id", ""))
    if client is None or client.name not in get_settings().enabled_mcp_clients:
        return _error("invalid_client")
    if fields.get("resource") != resource:
        return _error("invalid_target")
    if fields.get("scope", SCOPE) != SCOPE:
        return _error("invalid_scope")
    async with metadata_session() as session, session.begin():
        if fields.get("grant_type") == "authorization_code":
            verifier = fields.get("code_verifier", "")
            if fields.get("redirect_uri") != client.callback or not re.fullmatch(
                r"[A-Za-z0-9._~-]{43,128}", verifier
            ):
                return _error("invalid_grant")
            pair = await grants.exchange(
                session, fields.get("code", ""), verifier, client=client.name
            )
        elif fields.get("grant_type") == "refresh_token":
            pair = await grants.rotate(
                session, fields.get("refresh_token", ""), client=client.name
            )
        else:
            return _error("unsupported_grant_type")
    if pair is None:
        return _error("invalid_grant")
    return JSONResponse({**asdict(pair), "scope": SCOPE}, headers=HEADERS)


@router.post("/mcp/oauth/revoke")
async def revoke(request: Request) -> Response:
    _issuer()
    fields = await _form(request)
    client = _CLIENTS.get(fields.get("client_id", ""))
    if not fields.get("token") or client is None:
        return _error("invalid_request")
    async with metadata_session() as session, session.begin():
        await grants.revoke(session, fields["token"], client=client.name)
    return Response(status_code=200, headers=HEADERS)
