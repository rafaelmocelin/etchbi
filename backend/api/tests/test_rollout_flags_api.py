from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.shared.config import get_settings

_AUTH_HEADERS = {
    "x-user-id": "00000000-0000-0000-0000-000000000002",
    "x-workspace-id": "00000000-0000-0000-0000-000000000001",
}


def test_rollout_flags_require_auth_and_are_disabled_by_default(monkeypatch) -> None:
    monkeypatch.delenv("ETCHBI_ROLLOUT_DESTRUCTIVE_LIFECYCLE", raising=False)
    monkeypatch.delenv("ETCHBI_ROLLOUT_PUBLIC_SHARE_RESOLUTION", raising=False)
    monkeypatch.delenv("ETCHBI_ROLLOUT_ACTIVE_WORKSPACE_SWITCHING", raising=False)
    monkeypatch.delenv("ETCHBI_ROLLOUT_NEW_SHELL", raising=False)
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()

    try:
        client = TestClient(create_app())
        assert client.get("/api/rollout-flags").status_code == 401
        response = client.get("/api/rollout-flags", headers=_AUTH_HEADERS)

        assert response.status_code == 200
        assert response.json() == {
            "destructive_lifecycle": False,
            "public_share_resolution": False,
            "active_workspace_switching": False,
            "new_shell": False,
        }
    finally:
        get_settings.cache_clear()


def test_rollout_flags_only_reflect_server_environment(monkeypatch) -> None:
    monkeypatch.setenv("ETCHBI_ROLLOUT_DESTRUCTIVE_LIFECYCLE", "true")
    monkeypatch.setenv("ETCHBI_ROLLOUT_PUBLIC_SHARE_RESOLUTION", "true")
    monkeypatch.setenv("ETCHBI_ROLLOUT_ACTIVE_WORKSPACE_SWITCHING", "false")
    monkeypatch.setenv("ETCHBI_ROLLOUT_NEW_SHELL", "false")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()

    try:
        response = TestClient(create_app()).get(
            "/api/rollout-flags",
            headers=_AUTH_HEADERS,
        )

        assert response.status_code == 200
        assert response.json() == {
            "destructive_lifecycle": True,
            "public_share_resolution": True,
            "active_workspace_switching": False,
            "new_shell": False,
        }
    finally:
        get_settings.cache_clear()
