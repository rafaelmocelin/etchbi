"""Exercise the mounted /mcp endpoint with substitutes for the M2-1 and M2-2 modules."""

import sys
from collections.abc import Iterator
from dataclasses import dataclass
from types import ModuleType
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.mcp_server import transport, widget_spike

ACCEPT = {"Accept": "application/json, text/event-stream"}
NAME = "fetch_kept_answer"
URI = "ui://etchbi/single-number.html"
INIT = {
    "protocolVersion": "2025-11-25",
    "capabilities": {},
    "clientInfo": {"name": "probe", "version": "1"},
}


class McpAccessDenied(PermissionError):
    pass


@dataclass(frozen=True)
class Principal:
    user_id: str
    token_id: str


class Fakes:
    """Stand-ins for backend.storage.mcp_access and backend.mcp_server.tools."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.tokens = {
            "member-a": Principal("alice", "t1"),
            "member-b": Principal("bob", "t2"),
        }
        self.seen: list[str] = []

        async def authenticate_token(session, token):
            self.seen.append(token)
            return self.tokens.get(token)

        access = ModuleType("backend.storage.mcp_access")
        vars(access).update(
            McpAccessDenied=McpAccessDenied, authenticate_token=authenticate_token
        )
        tools = ModuleType("backend.mcp_server.tools")
        self.dispatch = AsyncMock(
            side_effect=lambda principal, name, arguments: {
                "user": principal.user_id,
                "visuals": [],
            }
        )
        vars(tools).update(
            catalog=lambda principal: [
                {"name": NAME, "inputSchema": {"type": "object"}}
            ],
            InvalidToolArguments=ValueError,
            dispatch=self.dispatch,
        )
        monkeypatch.setitem(sys.modules, "backend.storage.mcp_access", access)
        monkeypatch.setitem(sys.modules, "backend.mcp_server.tools", tools)

        class Session:
            async def __aenter__(self):
                return object()

            async def __aexit__(self, *exc):
                return False

        monkeypatch.setattr(transport, "metadata_session", lambda: Session())
        monkeypatch.delenv("ETCHBI_MCP_SAMPLE_WIDGET", raising=False)


@pytest.fixture
def fakes(monkeypatch) -> Fakes:
    return Fakes(monkeypatch)


@pytest.fixture
def client(fakes) -> Iterator[TestClient]:
    with TestClient(create_app()) as test_client:
        yield test_client


def rpc(client, method, params=None, token="member-a", **kwargs):
    headers = {**ACCEPT, **kwargs.pop("headers", {})}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    return client.post(
        "/mcp",
        headers=headers,
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
        **kwargs,
    )


def call(client, name=NAME, token="member-a"):
    return rpc(client, "tools/call", {"name": name, "arguments": {}}, token)


MODERN = "2026-07-28"


def inline_args(method, params=None):
    args = dict(params or {})
    args["_meta"] = {
        "io.modelcontextprotocol/protocolVersion": MODERN,
        "io.modelcontextprotocol/clientCapabilities": {},
        "io.modelcontextprotocol/clientInfo": INIT["clientInfo"],
    }
    routing = {"Mcp-Protocol-Version": MODERN, "Mcp-Method": method}
    if method in {"tools/call", "resources/read"}:
        routing["Mcp-Name"] = args["name" if method == "tools/call" else "uri"]
    return args, routing


def inline(client, method, params=None, token="member-a", **headers):
    args, routing = inline_args(method, params)
    return rpc(client, method, args, token, headers=routing | headers)


def test_direct_discovery_and_inline_requests_keep_request_identity(client, fakes):
    found = inline(client, "server/discover")
    assert found.status_code == 200, found.text
    result = found.json()["result"]
    assert MODERN in result["supportedVersions"]
    assert "tools" in result["capabilities"]
    assert "resources" not in result["capabilities"]
    assert "EtchBI" in result["instructions"]
    assert "mcp-session-id" not in found.headers
    assert [
        t["name"] for t in inline(client, "tools/list").json()["result"]["tools"]
    ] == [NAME]
    for token, user in [("member-b", "bob"), ("member-a", "alice")]:
        reply = inline(client, "tools/call", {"name": NAME}, token)
        assert reply.json()["result"]["structuredContent"]["user"] == user
    del fakes.tokens["member-a"]
    for method in ["server/discover", "tools/list", "tools/call"]:
        args = {"name": NAME} if method == "tools/call" else {}
        for denied in [None, "member-a"]:
            assert inline(client, method, args, denied).status_code == 401
        assert (
            inline(
                client, method, args, "member-b", Origin="https://example.test"
            ).status_code
            == 403
        )
    assert fakes.dispatch.await_count == 2


def test_modern_routing_mismatch_stops_before_dispatch(client, fakes):
    for headers in [{"Mcp-Method": "tools/list"}, {"Mcp-Name": "another_tool"}]:
        response = inline(client, "tools/call", {"name": NAME}, **headers)
        assert response.status_code == 400
    fakes.dispatch.assert_not_awaited()


def test_initialize_list_and_call(client, fakes):
    init = rpc(client, "initialize", INIT).json()["result"]
    assert init["serverInfo"]["name"] == "EtchBI"
    assert "resources" not in init["capabilities"]
    tools = rpc(client, "tools/list").json()["result"]["tools"]
    assert [t["name"] for t in tools] == [NAME]
    assert "_meta" not in tools[0]
    result = call(client).json()["result"]
    assert result["structuredContent"] == {"user": "alice", "visuals": []}
    assert not result.get("isError")


def test_two_tokens_reach_dispatch_as_distinct_principals(client, fakes):
    call(client, token="member-a")
    call(client, token="member-b")
    principals = [c.args[0] for c in fakes.dispatch.await_args_list]
    assert principals == [fakes.tokens["member-a"], fakes.tokens["member-b"]]
    assert principals[0] != principals[1]
    # Interleaving never reuses an earlier identity.
    call(client, token="member-a")
    assert fakes.dispatch.await_args.args[0].user_id == "alice"


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Basic abc"},
        {"Authorization": "Bearer"},
        {"Authorization": "Bearer "},
        {"Authorization": "Bearer two words"},
        {"Authorization": b"Bearer bad\xe9"},
        {"Authorization": "Token member-a"},
        {"Authorization": "Bearer unknown"},
        {"x-user-id": "00000000-0000-0000-0000-000000000001"},
        {"x-user-id": "not-a-uuid"},
    ],
)
def test_bad_credentials_get_bare_401(client, fakes, headers):
    response = client.post(
        "/mcp", headers={**ACCEPT, **headers}, json={"jsonrpc": "2.0", "id": 1}
    )
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert response.content == b""
    fakes.dispatch.assert_not_awaited()


def test_duplicated_authorization_header_is_rejected(client, fakes):
    response = client.post(
        "/mcp",
        headers=[
            (b"accept", b"application/json, text/event-stream"),
            (b"authorization", b"Bearer member-a"),
            (b"authorization", b"Bearer member-b"),
        ],
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    )
    assert response.status_code == 401
    assert fakes.seen == []


def test_cookie_and_bootstrap_identity_do_not_authenticate(client, fakes):
    client.cookies.set("etchbi_session", "anything")
    assert rpc(client, "tools/list", token=None).status_code == 401


def test_token_revoked_between_requests_is_rejected_next(client, fakes):
    assert rpc(client, "tools/list").status_code == 200
    del fakes.tokens["member-a"]
    assert rpc(client, "tools/list").status_code == 401
    assert call(client).status_code == 401
    fakes.dispatch.assert_not_awaited()
    assert rpc(client, "tools/list", token="member-b").status_code == 200


def test_access_denied_matches_not_found(client, fakes):
    fakes.dispatch.side_effect = McpAccessDenied("secret detail: object 42 exists")
    result = call(client).json()["result"]
    assert result["isError"] is True
    assert result["content"][0]["text"] == "Not found"
    assert "secret" not in str(result)


def test_unexpected_exception_does_not_leak(client, fakes):
    fakes.dispatch.side_effect = RuntimeError("password=hunter2 at /srv/x.py")
    result = call(client).json()["result"]
    assert result["isError"] is True
    assert "hunter2" not in str(result) and "/srv" not in str(result)


def test_unknown_tool_is_a_tool_error(client, fakes):
    result = call(client, name="drop_everything").json()["result"]
    assert result["isError"] is True
    fakes.dispatch.assert_not_awaited()


def test_auth_backend_failure_is_503_not_401(client, fakes, monkeypatch):
    monkeypatch.setattr(
        transport, "_principal", AsyncMock(side_effect=ConnectionError("db down"))
    )
    response = rpc(client, "tools/list")
    assert response.status_code == 503
    assert response.content == b""


def test_browser_origin_is_refused(client, fakes):
    response = rpc(client, "tools/list", headers={"Origin": "https://evil.example"})
    assert response.status_code == 403
    assert fakes.seen == []


def test_widget_spike_is_opt_in(monkeypatch, fakes, tmp_path):
    (tmp_path / "widget.html").write_text("<html></html>", encoding="utf-8")
    monkeypatch.setattr(widget_spike, "__file__", str(tmp_path / "__init__.py"))
    visual = {
        "status": "current",
        "widget_spec": {"widget": "single_number", "value": "17"},
        "link": "https://etchbi.example/answers/1",
    }
    fakes.dispatch.side_effect = lambda principal, name, arguments: {
        "visuals": [visual]
    }
    monkeypatch.setenv("ETCHBI_MCP_SAMPLE_WIDGET", "1")
    with TestClient(create_app()) as client:
        init = rpc(client, "initialize", INIT).json()["result"]
        assert "resources" in init["capabilities"]
        tools = rpc(client, "tools/list").json()["result"]["tools"]
        assert tools[0]["_meta"] == {"ui": {"resourceUri": URI}}
        read = rpc(client, "resources/read", {"uri": URI}).json()["result"]
        assert read["contents"] == [
            {
                "uri": URI,
                "mimeType": "text/html;profile=mcp-app",
                "text": "<html></html>",
            }
        ]
        assert (
            rpc(client, "resources/read", {"uri": URI}, token=None).status_code == 401
        )
        assert call(client).json()["result"]["_meta"] == {
            "etchbi/visual": {"spec": visual["widget_spec"], "link": visual["link"]}
        }
        visual["status"] = "stale"
        assert "_meta" not in call(client).json()["result"]


@pytest.mark.parametrize("send", [rpc, inline])
def test_published_report_resource_is_authenticated_data_free_and_versioned(
    fakes, tmp_path, monkeypatch, send
):
    from backend.shared.config import get_settings

    bundle = tmp_path / "etchbi-mcp.html"
    html = "<html><body>Waiting for the Report</body></html>"
    bundle.write_text(html)
    monkeypatch.setattr(get_settings(), "frontend_dist_dir", str(tmp_path))
    monkeypatch.setattr(
        sys.modules["backend.mcp_server.tools"],
        "catalog",
        lambda _: [
            {"name": name, "inputSchema": {"type": "object"}}
            for name in ("search_library", "fetch_report", "analyze_dataset")
        ],
    )
    with TestClient(create_app()) as client:
        items = send(client, "tools/list").json()["result"]["tools"]
        assert [item["name"] for item in items if "_meta" in item] == ["fetch_report"]
        uri = items[1]["_meta"]["ui"]["resourceUri"]
        assert uri.startswith("ui://etchbi/report-")
        assert (
            send(client, "resources/list").json()["result"]["resources"][0]["uri"]
            == uri
        )
        assert (
            send(client, "resources/read", {"uri": uri}, token=None).status_code == 401
        )
        assert (
            "error"
            in send(client, "resources/read", {"uri": "ui://etchbi/missing.html"}).json()
        )
        resource = send(client, "resources/read", {"uri": uri}).json()["result"][
            "contents"
        ][0]
        assert resource["mimeType"] == "text/html;profile=mcp-app"
        assert resource["text"] == html
        assert resource["_meta"]["ui"]["csp"] == {
            "connectDomains": [],
            "resourceDomains": [],
        }
        fakes.dispatch.assert_not_awaited()
        for credential, user in [("member-a", "alice"), ("member-b", "bob")]:
            result = send(
                client, "tools/call", {"name": "fetch_report"}, credential
            ).json()["result"]
            assert result["structuredContent"]["user"] == user
            assert user in result["content"][0]["text"]
    bundle.write_text("<html>Rebuilt</html>")
    assert transport._report_app()[0] != uri
