"""Only a signed-in member on the app origin can approve a read-only OAuth grant."""

import time
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.api.tests.test_mcp_access import identities as identities
from backend.api.tests.test_mcp_access import sign_in
from backend.api.tests.test_mcp_oauth_storage import CHALLENGE, ISSUER, VERIFIER
from backend.api.tests.test_mcp_transport import inline
from backend.mcp_server import oauth
from backend.shared.config import get_settings

ORIGIN = "https://workspace.example.test"
RESOURCE = ISSUER + "/mcp"
CONSENT = "/api/auth/assistant-consent"
AUTHORIZE = "/mcp/oauth/authorize"
TOKEN = "/mcp/oauth/token"
REQUEST = dict(
    client_id=oauth.CHATGPT.client_id,
    scope=oauth.SCOPE,
    redirect_uri=oauth.CHATGPT.callback,
    code_challenge_method="S256",
    code_challenge=CHALLENGE,
    state="opaque_99+/%==",
    resource=RESOURCE,
    response_type="code",
)
COMMON = dict(client_id=oauth.CHATGPT.client_id, resource=RESOURCE)
FORM = dict(
    **COMMON,
    grant_type="authorization_code",
    redirect_uri=oauth.CHATGPT.callback,
    code_verifier=VERIFIER,
)


@pytest.fixture
def browser(identities, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "etchbi_session_secret", str(uuid4()) * 2)
    monkeypatch.setattr(settings, "etchbi_mcp_oauth_origin", ISSUER)
    monkeypatch.setattr(settings, "etchbi_public_app_url", ORIGIN)
    monkeypatch.setattr(settings, "etchbi_mcp_oauth_clients", "chatgpt")
    monkeypatch.setattr(
        oauth, "_client_valid_until", {oauth.CHATGPT.name: time.monotonic() + 300}
    )
    with TestClient(create_app(), base_url=ORIGIN, follow_redirects=False) as client:
        yield client


def intent(browser, params=REQUEST):
    response = browser.get(AUTHORIZE, params=params)
    assert response.status_code == 303
    location = urlsplit(response.headers["location"])
    assert location.geturl().split("#")[0] == ORIGIN + "/connect/assistant"
    assert "state" not in location.fragment and not location.query
    assert response.headers["referrer-policy"] == "no-referrer"
    return location.fragment


def review(browser, identities):
    ws, user, *_ = identities
    sign_in(browser, user, ws)
    return dict(request=intent(browser), user_id=str(user), workspace_id=str(ws))


def decision(browser, body, origin=ORIGIN):
    return browser.post(CONSENT, json=body, headers={"Origin": origin})


def callback(response, client=oauth.CHATGPT):
    assert response.status_code == 200
    url = urlsplit(response.json()["redirect"])
    assert url.geturl().split("?")[0] == client.callback
    params = parse_qs(url.query)
    assert params["iss"] == [ISSUER] and params["state"] == [REQUEST["state"]]
    assert response.headers["cache-control"] == "no-store"
    return params


def test_endpoint_off_without_operator_configuration(monkeypatch):
    monkeypatch.setattr(get_settings(), "etchbi_mcp_oauth_origin", None)
    client = TestClient(create_app())
    assert client.get("/.well-known/oauth-authorization-server").status_code == 404
    assert client.get(AUTHORIZE, params=REQUEST).status_code == 404
    assert client.post("/mcp").headers["www-authenticate"] == "Bearer"


def test_public_discovery_is_stable_and_no_session_grants_mcp(browser, identities):
    ws, user, *_ = identities
    sign_in(browser, user, ws)
    assert (
        browser.get("/connect/assistant").headers["content-security-policy"]
        == "frame-ancestors 'none'"
    )
    headers = {"host": "wrong.example.test"}
    mcp = browser.post("/mcp", headers=headers)
    assert mcp.status_code == 401
    assert (
        ISSUER + "/.well-known/oauth-protected-resource/mcp"
        in mcp.headers["www-authenticate"]
    )
    resource = browser.get(
        "/.well-known/oauth-protected-resource/mcp", headers=headers
    ).json()
    assert resource["resource"] == RESOURCE and resource["authorization_servers"] == [
        ISSUER
    ]
    doc = browser.get("/.well-known/oauth-authorization-server", headers=headers).json()
    assert doc["issuer"] == ISSUER and doc["code_challenge_methods_supported"] == [
        "S256"
    ]
    assert doc["authorization_response_iss_parameter_supported"]
    assert doc["token_endpoint_auth_methods_supported"] == ["none"]
    assert "registration_endpoint" not in doc


def test_reject_wrong_identity_or_non_bound_request_without_redirect(browser):
    for bad in (
        dict(client_id="https://other.example.test"),
        dict(redirect_uri=oauth.CHATGPT.callback + "/extra"),
        dict(redirect_uri=oauth.CHATGPT.callback + "?extra"),
        dict(resource=ISSUER + "/other"),
        dict(response_type="token"),
        dict(scope="draft"),
        dict(state=""),
        dict(code_challenge_method="plain"),
        dict(code_challenge="abc"),
    ):
        response = browser.get(AUTHORIZE, params=REQUEST | bad)
        assert response.status_code == 400 and "location" not in response.headers
    assert browser.get(AUTHORIZE + "?state=x&state=y").status_code == 400


def test_cancel_session_and_intent_cannot_be_reused(browser, identities):
    ws, member, viewer, _ = identities
    body = review(browser, identities)
    browser.cookies.clear()
    assert decision(browser, body).status_code == 401
    sign_in(browser, viewer, ws)
    assert decision(browser, body).status_code == 403
    sign_in(browser, member, ws)
    assert decision(browser, body, "https://elsewhere.example.test").status_code == 403
    assert decision(browser, body | dict(request="a" * 90)).status_code == 400
    assert decision(browser, body | dict(workspace_id=str(uuid4()))).status_code == 403
    denied = callback(decision(browser, body | dict(decision=False)))
    assert denied["error"] == ["access_denied"] and "code" not in denied
    assert decision(browser, body | dict(decision=True)).status_code == 400
    assert browser.get("/api/auth/mcp-tokens").json() == []
    assert browser.get("/api/auth/mcp-connection").json() == {
        "oauth_endpoint": RESOURCE
    }


def test_approval_exchange_refresh_and_revocation(browser, identities):
    body = review(browser, identities)
    display = decision(browser, body).json()
    assert (
        display["resource"] == RESOURCE
        and display["days"] == 30
        and display["client"] == "ChatGPT"
    )
    assert browser.get("/api/auth/mcp-tokens").json() == []
    code = callback(decision(browser, body | dict(decision=True)))["code"][0]
    data = FORM | dict(code=code)
    for override in (
        dict(code_verifier="b" * 48),
        dict(resource=""),
        dict(redirect_uri=oauth.CHATGPT.callback + "/"),
        dict(client_id="unknown"),
        dict(scope="draft"),
    ):
        assert browser.post(TOKEN, data=data | override).status_code == 400
    assert browser.post(TOKEN, json=data).status_code == 400
    resp = browser.post(TOKEN, data=data)
    assert resp.status_code == 200 and resp.headers["cache-control"] == "no-store"
    pair = resp.json()
    assert pair["token_type"] == "Bearer" and pair["scope"] == "etchbi.read"
    assert 0 < pair["expires_in"] <= 3600
    assert browser.post(TOKEN, data=data).status_code == 400
    listed = browser.get("/api/auth/mcp-tokens").json()
    assert (
        len(listed) == 1
        and listed[0]["access"] == "read"
        and listed[0]["client"] == "ChatGPT"
    )
    browser.cookies.clear()

    def catalog(bearer):
        return browser.post(
            "/mcp",
            headers={
                "Authorization": "Bearer " + bearer,
                "Accept": "application/json, text/event-stream",
            },
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        )

    found = inline(browser, "server/discover", token=pair["access_token"])
    assert found.status_code == 200
    scoped = inline(browser, "tools/list", token=pair["access_token"]).json()["result"]
    assert len(scoped["tools"]) == 4
    assert scoped["cacheScope"] == "private" and scoped["ttlMs"] == 0
    assert len(catalog(pair["access_token"]).json()["result"]["tools"]) == 4
    assert catalog(pair["refresh_token"]).status_code == 401
    renewed = browser.post(
        TOKEN,
        data=COMMON
        | dict(grant_type="refresh_token", refresh_token=pair["refresh_token"]),
    ).json()
    assert catalog(pair["access_token"]).status_code == 401
    assert catalog(renewed["access_token"]).status_code == 200
    assert (
        browser.post(
            "/mcp/oauth/revoke", data=COMMON | dict(token=renewed["refresh_token"])
        ).status_code
        == 200
    )
    assert catalog(renewed["access_token"]).status_code == 401
    assert (
        inline(browser, "server/discover", token=renewed["access_token"]).status_code
        == 401
    )


def registration(client):
    return dict(client_id=client.client_id, redirect_uri=client.callback)


def enable_both(monkeypatch):
    monkeypatch.setattr(get_settings(), "etchbi_mcp_oauth_clients", "chatgpt,claude")
    monkeypatch.setitem(
        oauth._client_valid_until, oauth.CLAUDE.name, time.monotonic() + 300
    )


def test_only_admin_configured_registrations_and_callbacks(
    browser, identities, monkeypatch
):
    claude = REQUEST | registration(oauth.CLAUDE)
    assert browser.get(AUTHORIZE, params=claude).status_code == 400
    enable_both(monkeypatch)
    for bad in [
        REQUEST | dict(redirect_uri=oauth.CLAUDE.callback),
        claude | dict(redirect_uri=oauth.CHATGPT.callback),
        claude | dict(redirect_uri=oauth.CLAUDE.callback + "/"),
        claude | dict(redirect_uri=oauth.CLAUDE.callback + "?next=other"),
        claude | dict(client_id=oauth.CLAUDE.client_id + "/confidential_client"),
        claude | dict(resource=ISSUER + "/other"),
        claude | dict(scope="etchbi.read etchbi.draft"),
    ]:
        response = browser.get(AUTHORIZE, params=bad)
        assert response.status_code == 400 and "location" not in response.headers
    ws, member, *_ = identities
    sign_in(browser, member, ws)
    info = "/api/auth/mcp-connection"
    assert browser.get(info).json() == {
        "oauth_endpoint": RESOURCE,
        "claude_oauth_endpoint": RESOURCE,
    }
    body = dict(
        request=intent(browser, claude), user_id=str(member), workspace_id=str(ws)
    )
    details = decision(browser, body).json()
    assert details["client"] == "Claude" and details["resource"] == RESOURCE
    assert callback(decision(browser, body | dict(decision=False)), oauth.CLAUDE)[
        "error"
    ] == ["access_denied"]
    assert decision(browser, body | dict(decision=True)).status_code == 400
    signed = review(browser, identities)
    monkeypatch.setattr(get_settings(), "etchbi_mcp_oauth_clients", "claude")
    assert browser.get(info).json() == {
        "oauth_endpoint": None,
        "claude_oauth_endpoint": RESOURCE,
    }
    assert browser.get(AUTHORIZE, params=REQUEST).status_code == 400
    assert decision(browser, signed | dict(decision=True)).status_code == 400
    assert browser.get("/api/auth/mcp-tokens").json() == []


@pytest.mark.parametrize(
    "client, other", [(oauth.CLAUDE, oauth.CHATGPT), (oauth.CHATGPT, oauth.CLAUDE)]
)
def test_code_rotation_and_revoke_belong_to_the_same_client(
    browser, identities, client, other, monkeypatch
):
    enable_both(monkeypatch)
    ws, _, viewer, _ = identities
    sign_in(browser, viewer, ws)
    body = dict(
        request=intent(browser, REQUEST | registration(client)),
        user_id=str(viewer),
        workspace_id=str(ws),
        decision=True,
    )
    code = callback(decision(browser, body), client)["code"][0]
    data = FORM | registration(client) | dict(code=code)
    assert browser.post(TOKEN, data=data | registration(other)).status_code == 400
    assert (
        browser.post(TOKEN, data=data | dict(redirect_uri=other.callback)).status_code
        == 400
    )
    tokens = browser.post(TOKEN, data=data).json()
    assert browser.post(TOKEN, data=data).status_code == 400
    assert tokens["scope"] == "etchbi.read"
    access = tokens["access_token"]
    refresh = tokens["refresh_token"]
    wrong = dict(client_id=other.client_id, resource=RESOURCE)
    renew = dict(grant_type="refresh_token", refresh_token=refresh, resource=RESOURCE)
    assert browser.post(TOKEN, data=renew | wrong).status_code == 400
    for secret in (access, refresh):
        assert (
            browser.post(
                "/mcp/oauth/revoke", data=wrong | dict(token=secret)
            ).status_code
            == 200
        )
    assert inline(browser, "server/discover", token=access).status_code == 200
    (grant,) = browser.get("/api/auth/mcp-tokens").json()
    assert grant["client"] == client.name and grant["access"] == "read"
    monkeypatch.setattr(
        get_settings(), "etchbi_mcp_oauth_clients", other.name.value.lower()
    )
    assert inline(browser, "tools/list", token=access).status_code == 401
    assert (
        browser.post(TOKEN, data=renew | dict(client_id=client.client_id)).status_code
        == 400
    )
    assert browser.get("/api/auth/mcp-tokens").json() == [grant]
    enable_both(monkeypatch)
    rotated = browser.post(TOKEN, data=renew | dict(client_id=client.client_id)).json()
    assert inline(browser, "tools/list", token=access).status_code == 401
    current = rotated["access_token"]
    assert inline(browser, "tools/list", token=current).status_code == 200
    assert (
        browser.post(
            "/mcp/oauth/revoke", data=dict(client_id=client.client_id, token=current)
        ).status_code
        == 200
    )
    assert inline(browser, "tools/list", token=current).status_code == 401
    assert browser.get("/api/auth/mcp-tokens").json() == []


def test_client_metadata_is_checked_and_cached_independently(browser, monkeypatch):
    import httpx

    monkeypatch.setattr(get_settings(), "etchbi_mcp_oauth_clients", "chatgpt,claude")
    params = REQUEST | registration(oauth.CLAUDE)
    requested = []
    doc = {
        "client_id": oauth.CLAUDE.client_id,
        "redirect_uris": [oauth.CLAUDE.callback],
        "token_endpoint_auth_method": "none",
    }

    async def metadata(self, url):
        assert not self.follow_redirects and not self.trust_env
        requested.append(url)
        return httpx.Response(200, json=doc, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.AsyncClient, "get", metadata)
    assert (
        browser.get(
            AUTHORIZE, params=params | {"client_id": "https://unknown.example.test/"}
        ).status_code
        == 400
    )
    assert not requested
    for key, bad in [
        ("client_id", oauth.CHATGPT.client_id),
        ("redirect_uris", [oauth.CHATGPT.callback]),
        ("token_endpoint_auth_method", "private_key_jwt"),
    ]:
        old = doc[key]
        doc[key] = bad
        assert browser.get(AUTHORIZE, params=params).status_code == 400
        doc[key] = old
    assert intent(browser, params)
    assert intent(browser, params)
    assert requested == [oauth.CLAUDE.client_id] * 4
    assert intent(browser)
    assert len(requested) == 4
