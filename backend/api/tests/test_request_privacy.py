"""The normal server records route templates without storing secrets from URLs."""

from __future__ import annotations

import logging
from pathlib import Path
from unittest.mock import patch

import pytest
from click.testing import CliRunner
from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.api.tests.test_frontend_mount import write_frontend_dist
from backend.cli import cli
from backend.shared.config import get_settings


def test_serve_cli_disables_the_servers_raw_url_logger(monkeypatch) -> None:
    monkeypatch.setenv("ETCHBI_RUNTIME_API_PORT", "8000")
    with patch("backend.cli.uvicorn.run") as run:
        result = CliRunner().invoke(cli, ["api", "--reload"])
    assert result.exit_code == 0
    assert run.call_args.kwargs.get("access_log") is False


@pytest.fixture
def client(tmp_path: Path, monkeypatch) -> TestClient:
    dist = tmp_path / "dist"
    write_frontend_dist(dist)
    monkeypatch.setattr(get_settings(), "frontend_dist_dir", str(dist))
    app = create_app()

    @app.get("/api-test/{value}")
    async def route(value: str) -> str:
        return "ok"

    # The capture route must come before the mounted UI.
    app.router.routes.insert(0, app.router.routes.pop())
    return TestClient(app)


@pytest.mark.parametrize(
    "path",
    [
        "/accept-invite?token=private-invitation",
        "/api/auth/invitations/accept?token=private-invitation",
        "/datasets/test/reports/test?share_token=private-share",
        "/datasets/test/dashboards/test?share_token=private-share",
        "/api/public/dashboards/private-share",
        "/connect/assistant?state=private-state",
        "/mcp/oauth/authorize?state=private-state",
    ],
)
def test_sensitive_navigation_is_private_even_on_denial(client, path: str) -> None:
    response = client.get(path, follow_redirects=False)
    assert response.headers.get("cache-control") == "no-store"
    assert response.headers.get("referrer-policy") == "no-referrer"
    assert response.headers.get("x-robots-tag") == "noindex, nofollow"


def test_access_log_only_uses_the_template_and_request_outcome(client, caplog) -> None:
    with caplog.at_level(logging.INFO, logger="etchbi.access"):
        assert (
            client.get(
                "/api-test/private-share?filters=private-filter",
                headers={
                    "x-correlation-id": "private-id",
                    "Referer": "https://example.invalid/private-referrer",
                },
            ).status_code
            == 200
        )
        client.get("/accept-invite?token=private-invitation")
        client.get("/api/public/dashboards/private-share")
        client.get("/api/private-unmatched")
        client.get("/assets/private-missing.js")
    events = [r.getMessage() for r in caplog.records if r.name == "etchbi.access"]
    assert len(events) == 5
    assert (
        "GET" in events[0] and "/api-test/{value}" in events[0] and "200" in events[0]
    )
    assert all("private-" not in event for event in events)
