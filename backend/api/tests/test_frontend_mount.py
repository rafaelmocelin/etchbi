from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.shared.config import get_settings


def write_frontend_dist(dist_dir: Path) -> None:
    assets_dir = dist_dir / "assets"
    assets_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text(
        "<!doctype html><html><body><div id='root'>EtchBI UI</div></body></html>"
    )
    (assets_dir / "app.js").write_text("console.log('ready')")


def test_app_serves_built_frontend_without_breaking_health(
    tmp_path: Path,
    monkeypatch,
) -> None:
    dist_dir = tmp_path / "frontend-dist"
    write_frontend_dist(dist_dir)
    monkeypatch.setenv("FRONTEND_DIST_DIR", str(dist_dir))
    get_settings.cache_clear()

    try:
        client = TestClient(create_app())

        html_response = client.get("/")
        asset_response = client.get("/assets/app.js")
        health_response = client.get("/health")

        assert html_response.status_code == 200
        assert "EtchBI UI" in html_response.text
        assert asset_response.status_code == 200
        assert asset_response.text == "console.log('ready')"
        assert health_response.status_code == 200
        assert health_response.json() == {"status": "ok"}
    finally:
        get_settings.cache_clear()


def test_client_routes_get_the_app_but_missing_files_and_api_paths_do_not(
    tmp_path: Path,
    monkeypatch,
) -> None:
    dist_dir = tmp_path / "frontend-dist"
    write_frontend_dist(dist_dir)
    monkeypatch.setenv("FRONTEND_DIST_DIR", str(dist_dir))
    get_settings.cache_clear()

    try:
        client = TestClient(create_app())

        for path in ("/setup", "/datasets", "/datasets/abc/conversations"):
            response = client.get(path)
            assert response.status_code == 200, path
            assert "EtchBI UI" in response.text

        assert client.get("/assets/missing.js").status_code == 404
        api_response = client.get("/api/not-a-route")
        assert api_response.status_code in {401, 404}
        assert "EtchBI UI" not in api_response.text
    finally:
        get_settings.cache_clear()


def test_revalidate_unversioned_pages_and_downloads_after_an_upgrade(
    tmp_path: Path,
    monkeypatch,
) -> None:
    dist = tmp_path / "frontend-dist"
    write_frontend_dist(dist)
    (dist / "etchbi-report.html").write_text("Offline viewer")
    (dist / "etchbi-offline.zip").write_bytes(b"Offline kit")
    monkeypatch.setenv("FRONTEND_DIST_DIR", str(dist))
    get_settings.cache_clear()
    try:
        client = TestClient(create_app())
        for path in (
            "/",
            "/index.html",
            "/datasets/new",
            "/etchbi-report.html",
            "/etchbi-offline.zip",
        ):
            page = client.get(path)
            assert page.headers.get("cache-control") == "no-cache", path
            unchanged = client.get(
                path, headers={"if-none-match": page.headers["etag"]}
            )
            assert unchanged.status_code == 304, path
            assert unchanged.headers["cache-control"] == "no-cache", path

        route = "/datasets/abc/reports"
        previous = client.get(route)
        (dist / "index.html").write_text("<html>Replacement bundle</html>")
        upgraded = client.get(
            route, headers={"if-none-match": previous.headers["etag"]}
        )
        assert upgraded.status_code == 200
        assert "Replacement bundle" in upgraded.text
        assert client.get("/assets/app.js").headers.get("cache-control") != "no-cache"
    finally:
        get_settings.cache_clear()


def test_stale_cookie_cannot_block_setup_or_authorize_business_data(
    tmp_path: Path,
    monkeypatch,
) -> None:
    dist = tmp_path / "frontend-dist"
    write_frontend_dist(dist)
    (dist / "etchbi-report.html").write_text("Offline viewer")
    (dist / "etchbi-offline.zip").write_bytes(b"Offline kit")
    monkeypatch.setenv("FRONTEND_DIST_DIR", str(dist))
    monkeypatch.setenv("ETCHBI_ENVIRONMENT", "production")
    monkeypatch.setenv("ETCHBI_SESSION_SECRET", "test-install-session-secret-only")
    monkeypatch.setenv("KMS_MASTER_KEY", "f" * 64)
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()
    try:
        client = TestClient(create_app())
        headers = {"cookie": "etchbi_session=from-another-install"}
        for path, content in [
            ("/", "EtchBI UI"),
            ("/setup", "EtchBI UI"),
            ("/assets/app.js", "console.log"),
            ("/etchbi-report.html", "Offline viewer"),
            ("/etchbi-offline.zip", "Offline kit"),
        ]:
            response = client.get(path, headers=headers)
            assert response.status_code == 200, path
            assert content in response.text
        for path in (
            "/api/auth/session",
            "/api/workspaces",
            "/api/public/dashboards/token",
        ):
            response = client.get(path, headers=headers)
            assert response.status_code == 401, path
            assert response.json()["code"] == "session_invalid"
            assert "max-age=0" in response.headers["set-cookie"].lower()
    finally:
        get_settings.cache_clear()
