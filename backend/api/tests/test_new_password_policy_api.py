"""New passwords need 12 Unicode code points, and 422s never echo credentials.

The first Admin (setup) and an invited new account share one rule. An existing account
accepting an invitation keeps its current nonempty password.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.api.app import create_app
from backend.api.routes.setup import SetupRequest
from backend.api.tests.test_workspace_invitations_api import (
    _auth_headers,
    _cleanup_workspace,
    _count_users_by_email,
    _fetch_invitation,
    _fetch_user_by_email,
    _seed_workspace_member,
    run_db,
)
from backend.auth.passwords import (
    NEW_PASSWORD_MIN_CODE_POINTS,
    check_new_password,
    hash_password,
    verify_password,
)
from backend.shared.config import get_settings
from backend.shared.db import metadata_session

SECRET_TOKEN = uuid.uuid4().hex
SECRET_PASSWORD = uuid.uuid4().hex
# 11 code points but 22 UTF-8 bytes: the rule counts code points, not bytes.
ELEVEN_CODE_POINTS = "é" * 11
# Exactly 12 code points, with the spaces kept as typed.
TWELVE_WITH_SPACES = " 🔐pass wörd "


@pytest.fixture(autouse=True)
def _signed_out_dev(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("ETCHBI_ENVIRONMENT", "dev")
    monkeypatch.setenv("ETCHBI_SESSION_SECRET", "test-session-secret")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_rule_counts_unicode_code_points_and_keeps_the_value_exactly() -> None:
    assert len(TWELVE_WITH_SPACES) == NEW_PASSWORD_MIN_CODE_POINTS == 12
    assert check_new_password(TWELVE_WITH_SPACES) == TWELVE_WITH_SPACES
    assert check_new_password("🔐" * 12) == "🔐" * 12
    for short in (ELEVEN_CODE_POINTS, " " * 11, "", "a" * 11):
        with pytest.raises(ValueError, match="at least 12 characters"):
            check_new_password(short)


def test_setup_uses_the_same_rule_and_does_not_trim_the_password() -> None:
    base = {
        "workspace_name": "Acme",
        "display_name": "Owner",
        "email": "owner@example.com",
    }
    assert SetupRequest(**base, password=TWELVE_WITH_SPACES).password == (
        TWELVE_WITH_SPACES
    )
    with pytest.raises(ValueError, match="at least 12 characters"):
        SetupRequest(**base, password=ELEVEN_CODE_POINTS)


def _assert_private(response: Any, *secrets: str) -> None:
    assert response.status_code == 422
    for secret in secrets:
        assert secret not in response.text
    for error in response.json()["detail"]:
        assert set(error) <= {"type", "loc", "msg"}


@pytest.mark.parametrize(
    "body",
    [
        {"password": SECRET_PASSWORD},
        {"email": "member@example.test", "password": [SECRET_PASSWORD]},
    ],
)
def test_login_validation_never_echoes_password(body: dict[str, Any]) -> None:
    response = TestClient(create_app()).post("/api/auth/login", json=body)
    _assert_private(response, SECRET_PASSWORD)


@pytest.mark.parametrize(
    "body",
    [
        # Too short for a new account.
        {"token": SECRET_TOKEN, "display_name": "New", "password": "short-pw-1"},
        # Missing field: the default error would echo the whole body.
        {"display_name": "New", "password": SECRET_PASSWORD},
        {"token": SECRET_TOKEN, "password": SECRET_PASSWORD},
        # Wrong types.
        {"token": SECRET_TOKEN, "display_name": "New", "password": 12345678901234},
        {"token": [SECRET_TOKEN], "display_name": "New", "password": SECRET_PASSWORD},
        {
            "token": SECRET_TOKEN,
            "existing_account": SECRET_PASSWORD,
            "password": SECRET_PASSWORD,
        },
    ],
)
def test_invitation_validation_errors_never_echo_credentials(
    body: dict[str, Any],
) -> None:
    with patch("backend.api.routes.auth.hash_password") as hashed:
        response = TestClient(create_app()).post(
            "/api/auth/invitations/accept", json=body
        )
    _assert_private(response, SECRET_TOKEN, SECRET_PASSWORD, "short-pw-1")
    assert "12345678901234" not in response.text
    hashed.assert_not_called()


def test_short_invitation_password_reports_a_sanitized_location_and_message() -> None:
    response = TestClient(create_app()).post(
        "/api/auth/invitations/accept",
        json={"token": SECRET_TOKEN, "display_name": "New", "password": "short-pw-1"},
    )
    _assert_private(response, SECRET_TOKEN, "short-pw-1")
    assert response.json()["detail"] == [
        {
            "type": "value_error",
            "loc": ["body", "password"],
            "msg": "Value error, Password must be at least 12 characters.",
        }
    ]


def test_malformed_invitation_json_is_private() -> None:
    raw = '{"token": "' + SECRET_TOKEN + '", "password": "' + SECRET_PASSWORD + '"'
    response = TestClient(create_app()).post(
        "/api/auth/invitations/accept",
        content=raw,
        headers={"content-type": "application/json"},
    )
    _assert_private(response, SECRET_TOKEN, SECRET_PASSWORD)


@pytest.mark.parametrize(
    "overrides",
    [
        {"password": "short-pw-1"},
        {"password": 12345678901234},
        {"email": "not-an-email"},
        {"workspace_name": None},
    ],
)
def test_setup_validation_errors_never_echo_the_password(
    overrides: dict[str, Any],
) -> None:
    body: dict[str, Any] = {
        "workspace_name": "Acme",
        "display_name": "Owner",
        "email": "owner@example.com",
        "password": SECRET_PASSWORD,
    }
    body.update(overrides)
    response = TestClient(create_app()).post("/api/setup", json=body)
    _assert_private(response, SECRET_PASSWORD, "short-pw-1", "12345678901234")


def _invite(client: TestClient, admin: uuid.UUID, workspace: uuid.UUID, email: str):
    created = client.post(
        f"/api/workspaces/{workspace}/invitations",
        headers=_auth_headers(admin, workspace),
        json={"email": email, "role": "member", "expires_in_days": 7},
    )
    assert created.status_code == 201
    return parse_qs(urlparse(created.json()["invite_url"]).query)["token"][0]


def test_short_new_account_password_leaves_the_invitation_usable() -> None:
    workspace_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    email = f"invitee-{uuid.uuid4().hex[:8]}@example.com"
    run_db(_seed_workspace_member(workspace_id, admin_id, role="admin"))
    created_user_id: uuid.UUID | None = None
    try:
        client = TestClient(create_app())
        token = _invite(client, admin_id, workspace_id, email)

        with patch("backend.api.routes.auth.hash_password") as hashed:
            refused = client.post(
                "/api/auth/invitations/accept",
                json={
                    "token": token,
                    "display_name": "Invited User",
                    "password": ELEVEN_CODE_POINTS,
                },
            )
        _assert_private(refused, token, ELEVEN_CODE_POINTS)
        hashed.assert_not_called()
        assert "etchbi_session=" not in refused.headers.get("set-cookie", "")
        assert run_db(_count_users_by_email(email)) == 0
        invitation = run_db(_fetch_invitation(workspace_id))
        assert invitation is not None
        assert invitation["accepted_at"] is None

        accepted = client.post(
            "/api/auth/invitations/accept",
            json={
                "token": token,
                "display_name": "Invited User",
                "password": TWELVE_WITH_SPACES,
            },
        )
        assert accepted.status_code == 200, accepted.text
        user = run_db(_fetch_user_by_email(email))
        assert user is not None
        created_user_id = uuid.UUID(str(user["id"]))
        stored = str(user["hashed_password"])
        assert verify_password(TWELVE_WITH_SPACES, stored)
        assert not verify_password(TWELVE_WITH_SPACES.strip(), stored)
    finally:
        users = (admin_id,) if created_user_id is None else (admin_id, created_user_id)
        run_db(_cleanup_workspace(workspace_id, *users))


def test_existing_account_with_a_legacy_short_password_can_still_accept() -> None:
    workspace_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    existing_id = uuid.uuid4()
    email = f"legacy-{uuid.uuid4().hex[:8]}@example.com"
    legacy_password = "short"
    run_db(_seed_workspace_member(workspace_id, admin_id, role="admin"))

    async def seed_existing() -> None:
        async with metadata_session() as session:
            await session.execute(
                text(
                    "INSERT INTO users (id, email, display_name, hashed_password)"
                    " VALUES (:id, :email, 'Legacy User', :hashed)"
                ),
                {
                    "id": existing_id,
                    "email": email,
                    "hashed": hash_password(legacy_password),
                },
            )
            await session.commit()

    run_db(seed_existing())
    try:
        client = TestClient(create_app())
        token = _invite(client, admin_id, workspace_id, email)
        accepted = client.post(
            "/api/auth/invitations/accept",
            json={
                "token": token,
                "existing_account": True,
                "password": legacy_password,
            },
        )
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["user_id"] == str(existing_id)
    finally:
        run_db(_cleanup_workspace(workspace_id, admin_id, existing_id))
