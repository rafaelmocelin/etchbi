"""Synthetic stand-in for the EtchBI API, used only by the edge tests.

It records what reached it and answers with fixed fixtures. It has no
accounts, data or credentials, and it logs nothing.
"""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_RECORDED_HEADERS = (
    "host",
    "x-forwarded-for",
    "x-real-ip",
    "x-forwarded-proto",
    "x-forwarded-host",
    "x-forwarded-port",
    "forwarded",
    "authorization",
    "mcp-session-id",
    "content-type",
)

_lock = threading.Lock()
_requests: list[dict[str, object]] = []


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return

    def _json(self, status: int, payload: object, headers: dict[str, str] | None = None) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def _stream(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(b"event: first\ndata: 1\n\n")
        self.wfile.flush()
        time.sleep(1.5)
        self.wfile.write(b"event: second\ndata: 2\n\n")
        self.wfile.flush()
        self.close_connection = True

    def _handle(self) -> None:
        path = self.path
        if path == "/__stub/requests":
            with _lock:
                self._json(200, list(_requests))
            return
        if path == "/__stub/reset":
            with _lock:
                _requests.clear()
            self._json(200, {"ok": True})
            return

        length = int(self.headers.get("Content-Length") or 0)
        received = 0
        while received < length:
            chunk = self.rfile.read(min(65536, length - received))
            if not chunk:
                break
            received += len(chunk)

        record = {
            "method": self.command,
            "path": path,
            "body_bytes": received,
            "headers": {
                name: self.headers.get(name)
                for name in _RECORDED_HEADERS
                if self.headers.get(name) is not None
            },
        }
        with _lock:
            _requests.append(record)

        if self.headers.get("X-Stub-Status") == "429":
            self._json(429, {"detail": "upstream"}, {"Retry-After": "42"})
        elif "text/event-stream" in (self.headers.get("Accept") or ""):
            self._stream()
        elif path.lower().startswith(("/api/auth/", "/api/setup")) and self.command == "POST":
            self._json(401, {"detail": "Invalid email or password"})
        else:
            self._json(200, record)

    do_GET = _handle
    do_POST = _handle
    do_PUT = _handle
    do_PATCH = _handle
    do_DELETE = _handle
    do_HEAD = _handle
    do_OPTIONS = _handle


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
