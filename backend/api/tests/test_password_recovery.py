"""Operator-verified, account-wide password replacement."""

import asyncio
import hashlib
import secrets
from collections.abc import Iterator
from uuid import UUID, uuid4

import pytest
from click.testing import CliRunner
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.api.app import create_app
from backend.api.tests.test_auth_api import _cleanup_member, _seed_member, run_db
from backend.auth.bootstrap import BOOTSTRAP_PASSWORD_HASH
from backend.auth.passwords import verify_password
from backend.cli import cli
from backend.shared.config import get_settings
from backend.shared.db import metadata_session
from backend.storage import password_recovery as recovery

RESET = "/api/auth/reset-password"
LOGIN = "/api/auth/login"


@pytest.fixture
def member(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, str]]:
    monkeypatch.setenv("ETCHBI_SESSION_SECRET", secrets.token_hex(32))
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()
    ws, user = uuid4(), uuid4()
    auth = {
        "email": f"reset-{user.hex}@example.test",
        "password": secrets.token_hex(16),
    }
    run_db(_seed_member(workspace_id=ws, user_id=user, **auth))
    try:
        yield auth
    finally:
        run_db(_cleanup_member(ws, user))
        get_settings.cache_clear()


def issue(email: str) -> str:
    code = run_db(recovery.issue_reset_code(email))
    assert code and len(code) >= 32
    return code


def test_reset_expires_is_scoped_and_superseded(member: dict[str, str]) -> None:
    email = member["email"]
    code = issue(email)
    latest = issue(" " + email.upper() + " ")
    payload = {
        "email": email,
        "reset_code": latest,
        "new_password": secrets.token_hex(20),
    }
    client = TestClient(create_app())
    denied = {"detail": "This reset code is invalid or expired."}
    for override in ({"reset_code": code}, {"email": "other@example.test"}):
        result = client.post(RESET, json=payload | override)
        assert result.status_code == 401 and result.json() == denied
        assert "set-cookie" not in result.headers

    async def expire() -> None:
        async with metadata_session() as session, session.begin():
            row = (
                await session.execute(
                    text("""
                UPDATE password_resets SET expires_at=now()
                WHERE user_id=(SELECT id FROM users WHERE email=:email)
                RETURNING digest
            """),
                    {"email": email},
                )
            ).one()
            assert row.digest == hashlib.sha256(latest.encode()).digest()

    run_db(expire())
    assert client.post(RESET, json=payload).json() == denied
    assert client.post(LOGIN, json=member).status_code == 200


def test_reset_rejects_short_password_preserves_exact_input_and_ends_access(
    member: dict[str, str],
) -> None:
    client = TestClient(create_app())
    assert client.post(LOGIN, json=member).status_code == 200
    assert client.post("/api/auth/mcp-tokens").status_code == 201
    email = member["email"]
    code = issue(email)
    assert client.get("/api/auth/session").status_code == 200
    new = " " + "🌿" * 10 + " "
    payload = {"email": email, "reset_code": code, "new_password": new}
    anon = TestClient(create_app())
    for wrong in (payload | {"new_password": new[1:]}, {"reset_code": code}):
        error = anon.post(RESET, json=wrong)
        assert error.status_code == 422
        assert code not in error.text and new[1:] not in error.text
        assert "input" not in error.text
    success = anon.post(RESET, json=payload)
    assert success.status_code == 204
    assert success.headers["cache-control"] == "no-store"
    assert "set-cookie" not in success.headers
    assert anon.get("/api/auth/session").status_code == 401
    assert client.get("/api/auth/session").status_code == 401
    assert anon.post(RESET, json=payload).status_code == 401
    assert anon.post(LOGIN, json=member).status_code == 401
    assert anon.post(LOGIN, json=member | {"password": new.strip()}).status_code == 401
    assert anon.post(LOGIN, json=member | {"password": new}).status_code == 200
    assert anon.get("/api/auth/session").status_code == 200
    assert anon.get("/api/auth/mcp-tokens").json() == []


def test_only_one_redemption_commits(member: dict[str, str]) -> None:
    email = member["email"]
    code = issue(email)
    passwords = [secrets.token_hex(18) for _ in range(6)]

    async def race() -> None:
        results = await asyncio.gather(
            *(recovery.reset_password(email, code, password) for password in passwords)
        )
        assert results.count(True) == 1
        async with metadata_session() as session:
            row = (
                await session.execute(
                    text(
                        "SELECT auth_version, hashed_password FROM users "
                        "WHERE email=:email"
                    ),
                    {"email": email},
                )
            ).one()
            assert row.auth_version == 1
            assert verify_password(passwords[results.index(True)], row.hashed_password)

    run_db(race())


def test_rollback_keeps_code_and_credential(
    member: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def interrupted(*args: object) -> None:
        raise RuntimeError("synthetic interruption")

    email = member["email"]
    code = issue(email)
    with monkeypatch.context() as m:
        m.setattr(recovery, "invalidate_access", interrupted)
        with pytest.raises(RuntimeError, match="synthetic interruption"):
            run_db(recovery.reset_password(email, code, secrets.token_hex(16)))
    assert TestClient(create_app()).post(LOGIN, json=member).status_code == 200
    assert run_db(recovery.reset_password(email, code, secrets.token_hex(16)))


def test_refuse_ambiguous_or_unclaimed_identity(member: dict[str, str]) -> None:
    email = member["email"]
    assert run_db(recovery.issue_reset_code("nobody@example.test")) is None
    with pytest.MonkeyPatch.context() as mock:

        async def lookup() -> UUID:
            async with metadata_session() as session:
                user_id = await session.scalar(
                    text("SELECT id FROM users WHERE email=:email"), {"email": email}
                )
                assert isinstance(user_id, UUID)
                return user_id

        mock.setattr(recovery, "MODEL_CHECK_USER_ID", run_db(lookup()))
        assert run_db(recovery.issue_reset_code(email)) is None

    async def seed(user: UUID) -> None:
        async with metadata_session() as session, session.begin():
            await session.execute(
                text("""
                INSERT INTO users (id,email,display_name,hashed_password)
                VALUES (:id,:email,'Other',:hash)
            """),
                {"id": user, "email": email.upper(), "hash": BOOTSTRAP_PASSWORD_HASH},
            )

    async def replace(user: UUID) -> None:
        async with metadata_session() as session, session.begin():
            await session.execute(text("DELETE FROM users WHERE id=:id"), {"id": user})
            await session.execute(
                text("UPDATE users SET hashed_password=:hash WHERE email=:email"),
                {"hash": BOOTSTRAP_PASSWORD_HASH, "email": email},
            )

    duplicate = uuid4()
    run_db(seed(duplicate))
    try:
        assert run_db(recovery.issue_reset_code(email)) is None
    finally:
        run_db(replace(duplicate))
    assert run_db(recovery.issue_reset_code(email)) is None


def test_cli_will_not_send_a_reset_code_to_logs(member: dict[str, str]) -> None:
    result = CliRunner().invoke(
        cli, ["issue-password-reset"], input=member["email"] + "\ny\n"
    )
    assert result.exit_code == 1
    assert "private terminal" in result.output
    assert member["email"] not in result.output
