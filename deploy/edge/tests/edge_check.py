"""Behaviour checks for the EtchBI TLS edge, run by run.sh.

Standard library only. Every request goes to loopback ports or to the
temporary Compose network that run.sh created; every value is synthetic.

  edge_check.py suite      run all phases from the host
  edge_check.py client     send credential attempts from inside the network
"""

from __future__ import annotations

import http.client
import json
import os
import socket
import ssl
import subprocess
import sys
import time
import warnings
from collections.abc import Callable

SECRET_PASSWORD = "edge-test-password-7f3c"
SECRET_EMAIL_DOMAIN = "edge-test.invalid"
SECRET_QUERY = "edge-test-query-91ab"
SECRET_BEARER = "edge-test-bearer-c0de"
SPOOFED_ADDRESS = "203.0.113.77"

# Credential routes under test, each a raw path as a client could send it.
CREDENTIAL_PATHS = [
    "/api/auth/login",
    "/api/auth/login/",
    "/API/Auth/Login",
    "/api/auth/%6cogin",
    "/api/auth/login?next=%2F",
    "/api/auth/invitations/accept",
    "/api/auth/invitations/accept/",
    "/api/auth/reset-password",
    "/api/auth/reset-password/",
    "/api/auth/security/enroll",
    "/api/auth/security/confirm",
    "/api/auth/security/disable",
    "/api/auth/security/password",
    "/api/auth/security/password/",
    "/api/setup",
    "/api/setup/",
    "/api/auth/a-route-added-later",
]
# Raw paths nginx and the API could read differently. Refused outright.
AMBIGUOUS_PATHS = [
    "//api/auth/login",
    "/api//auth/login",
    "/api/auth/./login",
    "/api/auth/logout/../login",
    "/api/auth/logout/%2e%2e/login",
    "/api/auth%2flogin",
    "/api/auth/login;x=1",
    "/api/auth/login%00",
    "/api/auth/login%5c",
]
# State-changing routes that must stay open while credentials are limited.
UNRELATED = [
    ("GET", "/health"),
    ("GET", "/api/datasets"),
    ("GET", "/api/auth/session"),
    ("GET", "/api/setup"),
    ("POST", "/api/chat/turns"),
    ("POST", "/api/auth/logout"),
    ("POST", "/api/auth/switch-workspace"),
    ("POST", "/api/auth/invitations/accept-authenticated"),
    ("POST", "/api/auth/assistant-consent"),
    ("POST", "/api/auth/mcp-tokens"),
    ("POST", "/mcp/oauth/token"),
]

failures: list[str] = []


def check(condition: bool, message: str) -> None:
    print(("  ok   " if condition else "  FAIL ") + message)
    if not condition:
        failures.append(message)


class Edge:
    def __init__(self, host: str, port: int, ca: str) -> None:
        self.host = host
        self.port = port
        self.context = ssl.create_default_context(cafile=ca)

    def request(
        self,
        method: str,
        path: str,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        conn = http.client.HTTPSConnection(
            self.host, self.port, context=self.context, timeout=30
        )
        try:
            conn.request(method, path, body=body, headers=headers or {})
            response = conn.getresponse()
            return response.status, {k.lower(): v for k, v in response.getheaders()}, response.read()
        finally:
            conn.close()

    def login(self, path: str = "/api/auth/login", n: int = 0, method: str = "POST") -> tuple[int, dict[str, str], bytes]:
        body = json.dumps(
            {"email": f"user{n}@{SECRET_EMAIL_DOMAIN}", "password": SECRET_PASSWORD}
        ).encode()
        return self.request(
            method,
            path,
            body,
            {
                "Content-Type": "application/json",
                # A client choosing its own address must not escape its budget.
                "X-Forwarded-For": f"198.51.100.{n % 250 + 1}",
                "X-Real-IP": f"198.51.100.{n % 250 + 1}",
                "Forwarded": f"for=198.51.100.{n % 250 + 1}",
            },
        )


def stub(api_port: int, path: str) -> object:
    conn = http.client.HTTPConnection("127.0.0.1", api_port, timeout=10)
    try:
        conn.request("GET", path)
        return json.loads(conn.getresponse().read())
    finally:
        conn.close()


def stub_requests(api_port: int) -> list[dict[str, object]]:
    result = stub(api_port, "/__stub/requests")
    assert isinstance(result, list)
    return result


def docker(*args: str, capture: bool = False) -> str:
    compose = os.environ["EDGE_TEST_COMPOSE"].split("\x1f")
    out = subprocess.run(
        [*compose, *args], check=True, text=True, capture_output=True
    )
    return out.stdout if capture else ""


def restart_edge(edge: Edge, api_port: int) -> None:
    """A fresh edge process, so each phase starts with empty limit zones."""
    docker("restart", "edge")
    deadline = time.time() + 30
    while time.time() < deadline:
        try:
            if edge.request("GET", "/health")[0] == 200:
                break
        except OSError:
            pass
        time.sleep(0.3)
    else:
        raise SystemExit("edge did not come back after restart")
    stub(api_port, "/__stub/reset")


def credential_count(api_port: int) -> int:
    return sum(
        1
        for r in stub_requests(api_port)
        if str(r["method"]) != "GET"
        and str(r["path"]).lower().split("?")[0].rstrip("/").startswith(("/api/auth/", "/api/setup"))
    )


# ---------------------------------------------------------------- phases


def phase_tls_and_headers(edge: Edge, env: dict[str, str]) -> None:
    print("tls, redirect and forwarding headers")
    api_port = int(env["ETCHBI_PORT"])
    status, headers, _ = edge.request("GET", "/health")
    check(status == 200, "GET /health through TLS with the generated CA returns 200")
    check(
        headers.get("strict-transport-security", "").startswith("max-age="),
        "responses carry Strict-Transport-Security",
    )

    plain = http.client.HTTPConnection("127.0.0.1", int(env["ETCHBI_EDGE_HTTP_PORT"]), timeout=10)
    plain.request("POST", f"/api/auth/login?t={SECRET_QUERY}", body=b"{}")
    redirect = plain.getresponse()
    redirect.read()
    plain.close()
    check(redirect.status == 308, "plain HTTP answers 308")
    check(
        redirect.getheader("Location", "").startswith(env["ETCHBI_EDGE_PUBLIC_ORIGIN"] + "/"),
        "plain HTTP redirects to the public HTTPS origin",
    )
    check(credential_count(api_port) == 0, "plain HTTP never reaches the API")

    insecure = ssl.create_default_context()
    try:
        conn = http.client.HTTPSConnection("127.0.0.1", edge.port, context=insecure, timeout=10)
        conn.request("GET", "/health")
        conn.getresponse()
        check(False, "a client without the CA is refused")
    except ssl.SSLError:
        check(True, "a client without the CA is refused")

    try:
        old = ssl.create_default_context(cafile=env["EDGE_TEST_CA"])
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            old.minimum_version = ssl.TLSVersion.TLSv1
            old.maximum_version = ssl.TLSVersion.TLSv1_1
        conn = http.client.HTTPSConnection("localhost", edge.port, context=old, timeout=10)
        conn.request("GET", "/health")
        conn.getresponse()
        check(False, "TLS 1.1 is refused")
    except (ssl.SSLError, OSError, ValueError):
        check(True, "TLS 1.1 is refused")

    stub(api_port, "/__stub/reset")
    edge.request(
        "GET",
        "/api/datasets",
        headers={
            "X-Forwarded-For": SPOOFED_ADDRESS,
            "X-Real-IP": SPOOFED_ADDRESS,
            "X-Forwarded-Proto": "http",
            "X-Forwarded-Host": "spoofed.invalid",
            "X-Forwarded-Port": "1",
            "Forwarded": f"for={SPOOFED_ADDRESS};proto=http",
        },
    )
    seen = stub_requests(api_port)[-1]["headers"]
    assert isinstance(seen, dict)
    check(
        SPOOFED_ADDRESS not in json.dumps(seen),
        "a client-supplied forwarding address never reaches the API",
    )
    check(
        seen.get("x-forwarded-for") == seen.get("x-real-ip") and bool(seen.get("x-forwarded-for")),
        "X-Forwarded-For is replaced by the edge's peer address",
    )
    check(seen.get("x-forwarded-proto") == "https", "X-Forwarded-Proto is https")
    check(
        "forwarded" not in seen and "x-forwarded-port" not in seen,
        "Forwarded and X-Forwarded-Port are dropped",
    )
    check(seen.get("x-forwarded-host") == "localhost", "X-Forwarded-Host is the requested host")

    status, headers, _ = edge.request(
        "POST", "/api/auth/login", b"{}", {"X-Stub-Status": "429"}
    )
    check(
        status == 429 and headers.get("retry-after") == "42",
        "an API 429 passes through with its own Retry-After",
    )


def phase_client_limit(edge: Edge, env: dict[str, str]) -> None:
    print("per-client limit across email addresses")
    api_port = int(env["ETCHBI_PORT"])
    restart_edge(edge, api_port)
    burst = int(env["ETCHBI_EDGE_CLIENT_BURST"])
    retry_after = env["ETCHBI_EDGE_RETRY_AFTER"]

    statuses = [edge.login(n=n)[0] for n in range(burst + 6)]
    allowed = statuses.count(401)
    check(
        allowed == burst + 1 and statuses.count(429) == 5,
        f"{burst + 1} attempts with different emails and spoofed addresses pass, the rest get 429 ({statuses})",
    )
    check(credential_count(api_port) == burst + 1, "rejected attempts never reach the API")

    status, headers, body = edge.login(n=999)
    check(status == 429, "the limited client is still refused")
    check(headers.get("retry-after") == retry_after, f"Retry-After is the integer {retry_after}")
    check(headers.get("cache-control") == "no-store", "the 429 is not cacheable")
    check(
        json.loads(body) == {"detail": "Too many sign-in attempts. Try again later."},
        "the 429 body is the generic sign-in message",
    )
    check("set-cookie" not in headers, "the 429 sets no cookie")

    before = credential_count(api_port)
    for n, path in enumerate(CREDENTIAL_PATHS):
        status, headers, _ = edge.login(path=path, n=n)
        check(status == 429 and headers.get("retry-after") == retry_after, f"POST {path} is limited")
    for method in ("PUT", "PATCH", "DELETE"):
        status, _, _ = edge.login(method=method)
        check(status == 429, f"{method} /api/auth/login is limited")
    check(credential_count(api_port) == before, "no limited variant reaches the API")

    for path in AMBIGUOUS_PATHS:
        status, _, _ = edge.login(path=path)
        check(status == 400, f"ambiguous raw path {path} is refused with 400")

    stub(api_port, "/__stub/reset")
    for method, path in UNRELATED:
        status, _, _ = edge.request(method, path, b"{}" if method == "POST" else None)
        check(status in (200, 401) and status != 429, f"{method} {path} is unaffected while limited")
    check(
        len(stub_requests(api_port)) == len(UNRELATED),
        "every unrelated request reached the API",
    )
    big = os.urandom(512 * 1024)
    status, _, _ = edge.request("POST", "/api/imports", big, {"Content-Type": "application/octet-stream"})
    check(status == 200, "an upload is unaffected while limited")

    time.sleep(int(retry_after) + 0.5)
    status, _, _ = edge.login(n=1000)
    check(status == 401, f"after Retry-After ({retry_after}s) the client is allowed again")


def phase_total_limit(edge: Edge, env: dict[str, str]) -> None:
    print("aggregate limit across clients")
    api_port = int(env["ETCHBI_PORT"])
    restart_edge(edge, api_port)
    clients = 4
    per_client = int(env["ETCHBI_EDGE_CLIENT_BURST"]) + 1
    total_burst = int(env["ETCHBI_EDGE_TOTAL_BURST"])

    # Concurrent containers, so each holds its own address on the network
    # (Docker reuses a removed container's address). All start sending at
    # the same moment.
    network = env["EDGE_TEST_NETWORK"]
    start_at = time.time() + 8
    processes = [
        subprocess.Popen(
            [
                env["EDGE_TEST_DOCKER"], "run", "--rm", "--network", network,
                "--label", f"etchbi-edge-test={env['EDGE_TEST_PROJECT']}",
                "-v", f"{env['EDGE_TEST_DIR']}:/t:ro",
                "-v", f"{env['EDGE_TEST_CA']}:/ca.pem:ro",
                env["ETCHBI_EDGE_TEST_PYTHON_IMAGE"],
                "python", "-I", "/t/edge_check.py", "client",
                str(per_client), str(index * 100), str(start_at),
            ],
            text=True, stdout=subprocess.PIPE,
        )
        for index in range(clients)
    ]
    results: list[dict[str, object]] = []
    for process in processes:
        out, _ = process.communicate(timeout=60)
        if process.returncode != 0:
            raise SystemExit("an aggregate test client failed")
        results.append(json.loads(out))

    addresses = {r["address"] for r in results}
    statuses = [s for r in results for s in r["statuses"]]  # type: ignore[union-attr]
    check(len(addresses) == clients, f"{clients} clients came from {clients} different addresses")
    check(
        all(len(r["statuses"]) <= per_client for r in results),  # type: ignore[arg-type]
        f"no client exceeded its own budget of {per_client}",
    )
    passed = statuses.count(401)
    check(
        total_burst + 1 <= passed <= total_burst + 2 and statuses.count(429) == len(statuses) - passed,
        f"only about {total_burst + 1} of {len(statuses)} attempts pass in total ({statuses})",
    )
    check(credential_count(api_port) == passed, "aggregate rejections never reach the API")

    status, _, _ = edge.login(n=5000)
    check(status == 429, "a client that has sent nothing is refused while the total is spent")
    status, _, _ = edge.request("GET", "/api/datasets")
    check(status == 200, "unrelated requests continue while the total is spent")

    rate = env["ETCHBI_EDGE_TOTAL_RATE"]
    per_minute = int(rate.removesuffix("r/m"))
    time.sleep(60 / per_minute + 0.5)
    status, _, _ = edge.login(n=5001)
    check(status == 401, "after one refill interval a credential attempt is allowed again")


def phase_streams_and_uploads(edge: Edge, env: dict[str, str]) -> None:
    print("server-sent events, MCP and uploads")
    api_port = int(env["ETCHBI_PORT"])
    restart_edge(edge, api_port)

    for method, path, headers in (
        ("GET", "/api/conversations/c/stream", {"Accept": "text/event-stream"}),
        (
            "POST",
            "/mcp",
            {
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
                "Authorization": f"Bearer {SECRET_BEARER}",
                "Mcp-Session-Id": "edge-test-session",
            },
        ),
        (
            "GET",
            "/mcp",
            {
                "Accept": "text/event-stream",
                "Authorization": f"Bearer {SECRET_BEARER}",
                "Mcp-Session-Id": "edge-test-session",
            },
        ),
    ):
        conn = http.client.HTTPSConnection("localhost", edge.port, context=edge.context, timeout=30)
        start = time.monotonic()
        conn.request(method, path, body=b'{"jsonrpc":"2.0","id":1,"method":"ping"}' if method == "POST" else None, headers=headers)
        response = conn.getresponse()
        first_at = None
        buffer = b""
        while True:
            chunk = response.read1(65536)
            if not chunk:
                break
            buffer += chunk
            if first_at is None and b"event: first" in buffer:
                first_at = time.monotonic() - start
        total = time.monotonic() - start
        conn.close()
        check(
            response.status == 200 and first_at is not None and first_at < 1.0 and total >= 1.5
            and b"event: second" in buffer,
            f"{method} {path} streams events as they are sent (first after {first_at and round(first_at, 2)}s, total {round(total, 2)}s)",
        )

    mcp = [r for r in stub_requests(api_port) if r["path"] == "/mcp"]
    check(
        len(mcp) == 2
        and all(
            r["headers"].get("authorization") == f"Bearer {SECRET_BEARER}"  # type: ignore[union-attr]
            and r["headers"].get("mcp-session-id") == "edge-test-session"  # type: ignore[union-attr]
            for r in mcp
        ),
        "MCP receives its Authorization and Mcp-Session-Id headers",
    )

    boundary = "edgetestboundary"
    payload = os.urandom(10 * 1024 * 1024)
    body = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"synthetic.csv\"\r\n"
        "Content-Type: text/csv\r\n\r\n"
    ).encode() + payload + f"\r\n--{boundary}--\r\n".encode()
    status, _, response = edge.request(
        "POST", "/api/imports", body, {"Content-Type": f"multipart/form-data; boundary={boundary}"}
    )
    check(
        status == 200 and json.loads(response)["body_bytes"] == len(body),
        "a 10 MiB multipart upload arrives whole",
    )
    status, _, _ = edge.request("POST", "/api/imports", os.urandom(13 * 1024 * 1024))
    check(status == 413, "a 13 MiB body is refused at the edge with 413")


def phase_loopback_only(env: dict[str, str]) -> None:
    print("the API stays on loopback")
    ports = json.loads(docker("ps", "--format", "json", "api", capture=True).splitlines()[0])
    publishers = ports.get("Publishers") or []
    hosts = {p.get("URL") for p in publishers if p.get("PublishedPort")}
    check(hosts == {"127.0.0.1"}, f"the API port is published on 127.0.0.1 only ({hosts})")

    lan = env.get("EDGE_TEST_LAN_ADDRESS", "")
    if lan:
        try:
            socket.create_connection((lan, int(env["ETCHBI_PORT"])), timeout=3).close()
            check(False, f"the API port is unreachable on the external address {lan}")
        except OSError:
            check(True, f"the API port is unreachable on the external address {lan}")
    else:
        print("  skip no external interface address found")


def phase_logs(env: dict[str, str]) -> None:
    print("logs")
    logs = docker("logs", "--no-color", "--no-log-prefix", "edge", capture=True)
    for index, secret in enumerate((
        SECRET_PASSWORD, SECRET_EMAIL_DOMAIN, SECRET_QUERY, SECRET_BEARER,
        SPOOFED_ADDRESS, "198.51.100.", "/api/auth", "/api/setup", "edge-test-session",
    ), 1):
        check(secret not in logs, f"private marker {index} absent from logs")
    lines = [json.loads(entry) for entry in logs.splitlines() if entry.startswith("{")]
    check(
        any(entry["route"] == "credential" and entry["limit"] == "REJECTED" for entry in lines),
        "edge logs record rejected credential traffic by route class",
    )
    check(
        all(set(entry) == {"time", "method", "route", "status", "bytes", "duration", "limit"} for entry in lines),
        f"every access log line has only the fixed fields ({len(lines)} lines)",
    )


def suite() -> int:
    env = dict(os.environ)
    edge = Edge("localhost", int(env["ETCHBI_EDGE_HTTPS_PORT"]), env["EDGE_TEST_CA"])
    phases: list[Callable[[], None]] = [
        lambda: phase_loopback_only(env),
        lambda: phase_tls_and_headers(edge, env),
        lambda: phase_client_limit(edge, env),
        lambda: phase_total_limit(edge, env),
        lambda: phase_streams_and_uploads(edge, env),
        lambda: phase_logs(env),
    ]
    for phase in phases:
        phase()
    print(f"\n{len(failures)} failure(s)")
    for failure in failures:
        print(f"  - {failure}")
    return 1 if failures else 0


def client(attempts: int, offset: int, start_at: float) -> int:
    """Runs in a container on the Compose network, with its own address."""
    edge = Edge("edge", 443, "/ca.pem")
    time.sleep(max(0.0, start_at - time.time()))
    statuses = [edge.login(n=offset + n)[0] for n in range(attempts)]
    address = socket.gethostbyname(socket.gethostname())
    print(json.dumps({"address": address, "statuses": statuses}))
    return 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["client"]:
        sys.exit(client(int(sys.argv[2]), int(sys.argv[3]), float(sys.argv[4])))
    sys.exit(suite())
