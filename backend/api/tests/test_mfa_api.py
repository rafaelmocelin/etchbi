"""Authenticator second factor, backup codes and signed-in security changes."""

from __future__ import annotations

import asyncio
import base64
import uuid
from collections.abc import Iterator
from datetime import datetime
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.api.app import create_app
from backend.api.tests.test_sign_in_throttle import (
    PASSWORD,
    _accept,
    _cleanup,
    _drop_invitation_workspace,
    _invitation_state,
    _invite,
    _seed,
    _throttle_row,
    run_db,
)
from backend.auth import totp
from backend.auth.session_cookie import SESSION_COOKIE_NAME, decode_session_cookie
from backend.models.schema import user_mfa_backup_codes_table, user_mfa_table
from backend.shared.config import get_settings
from backend.shared.db import get_engine, metadata_session
from backend.storage.mfa import backup_code_digest
from backend.storage.password_recovery import issue_reset_code
from backend.storage.sign_in_throttle import authenticator_key

NEW_PASSWORD = "a much longer passphrase"
REQUIRED = {"detail": "second_factor_required"}
WRONG_CODE = {"detail": "invalid_second_factor"}
INVALID = {"detail": "Invalid email or password"}


@pytest.fixture
def account(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    """A signed-out member with `PASSWORD`, as in the throttle tests."""
    monkeypatch.setenv("ETCHBI_SESSION_SECRET", "mfa-test-session-secret")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()
    workspace_id, user_id = uuid.uuid4(), uuid.uuid4()
    email = f"mfa-{user_id.hex[:12]}@example.com"
    run_db(_seed(workspace_id, user_id, email))
    try:
        yield {"workspace_id": workspace_id, "user_id": user_id, "email": email}
    finally:
        run_db(
            _sql(
                "DELETE FROM sign_in_throttles WHERE identity_key = :key",
                key=authenticator_key(user_id),
            )
        )
        run_db(_cleanup(workspace_id, user_id, email))
        get_settings.cache_clear()


def _failure_count(email: str) -> int:
    row = run_db(_throttle_row(email))
    assert row is not None
    failures = row["failed_at"]
    assert isinstance(failures, list)
    return len(failures)


def _seed_of(secret: str) -> bytes:
    return base64.b32decode(secret + "=" * (-len(secret) % 8))


async def _factor(user_id: uuid.UUID) -> dict[str, Any] | None:
    async with metadata_session() as session:
        row = await session.execute(
            sa.select(user_mfa_table).where(user_mfa_table.c.user_id == user_id)
        )
        found = row.mappings().one_or_none()
    return dict(found) if found is not None else None


async def _backup_digests(user_id: uuid.UUID) -> list[bytes]:
    async with metadata_session() as session:
        rows = await session.execute(
            sa.select(user_mfa_backup_codes_table.c.code_digest).where(
                user_mfa_backup_codes_table.c.user_id == user_id
            )
        )
    return list(rows.scalars())


async def _auth_version(user_id: uuid.UUID) -> int:
    async with metadata_session() as session:
        return (
            await session.execute(
                text("SELECT auth_version FROM users WHERE id = :id"), {"id": user_id}
            )
        ).scalar_one()


async def _sql(statement: str, **params: Any) -> None:
    async with metadata_session() as session:
        await session.execute(text(statement), params)
        await session.commit()


async def _database_now() -> datetime:
    async with metadata_session() as session:
        return (await session.execute(text("SELECT clock_timestamp()"))).scalar_one()


def _code(seed: bytes, user_id: uuid.UUID) -> str:
    """The current code, never one the server has already accepted.

    The server reads the database clock, so the test does too. If the current
    step was already used, move the recorded step back one, which stands in
    for waiting 30 seconds for the next code.
    """
    current = totp.time_step(run_db(_database_now()))
    factor = run_db(_factor(user_id))
    last = None if factor is None else factor["last_used_step"]
    if last is not None and last >= current:
        run_db(
            _sql(
                "UPDATE user_mfa SET last_used_step = :step WHERE user_id = :id",
                step=current - 1,
                id=user_id,
            )
        )
    return totp.code_at(seed, current)


def _login(client: TestClient, email: str, password: str, code: str | None = None):
    body: dict[str, Any] = {"email": email, "password": password}
    if code is not None:
        body["code"] = code
    return client.post("/api/auth/login", json=body)


def _cookie(client: TestClient):
    return decode_session_cookie(
        client.cookies[SESSION_COOKIE_NAME],
        secret=get_settings().etchbi_session_secret,
    )


def _enable(client: TestClient, account: dict[str, Any]) -> tuple[bytes, list[str]]:
    """Sign in, set up an authenticator, and sign in again with a code."""
    email, user_id = str(account["email"]), account["user_id"]
    assert _login(client, email, PASSWORD).status_code == 200
    enrolled = client.post("/api/auth/security/enroll", json={"password": PASSWORD})
    assert enrolled.status_code == 200, enrolled.text
    seed = _seed_of(enrolled.json()["secret"])
    confirmed = client.post(
        "/api/auth/security/confirm",
        json={"password": PASSWORD, "code": _code(seed, user_id)},
    )
    assert confirmed.status_code == 200, confirmed.text
    signed_in = _login(client, email, PASSWORD, _code(seed, user_id))
    assert signed_in.status_code == 200, signed_in.text
    return seed, confirmed.json()["backup_codes"]


def test_enrollment_proves_possession_and_stores_no_secret(account) -> None:
    email, user_id = str(account["email"]), account["user_id"]
    client = TestClient(create_app())
    assert _login(client, email, PASSWORD).status_code == 200
    status = client.get("/api/auth/security")
    assert status.json() == {"mfa_enabled": False, "backup_codes_remaining": 0}
    assert status.headers["cache-control"] == "no-store"

    refused = client.post("/api/auth/security/enroll", json={"password": "wrong"})
    assert refused.status_code == 403
    assert refused.json() == {"detail": "Incorrect password"}

    enrolled = client.post("/api/auth/security/enroll", json={"password": PASSWORD})
    assert enrolled.status_code == 200
    assert enrolled.headers["cache-control"] == "no-store"
    body = enrolled.json()
    assert set(body) == {"secret", "uri"}
    seed = _seed_of(body["secret"])
    assert body["uri"].startswith("otpauth://totp/EtchBI:")
    assert f"secret={body['secret']}" in body["uri"]
    stored = run_db(_factor(user_id))
    assert stored is not None and stored["enabled_at"] is None
    assert seed not in stored["seed_ciphertext"]
    # Pending setup changes nothing about sign-in.
    assert client.get("/api/auth/security").json()["mfa_enabled"] is False
    assert _login(client, email, PASSWORD).status_code == 200

    wrong = client.post(
        "/api/auth/security/confirm", json={"password": PASSWORD, "code": "000000"}
    )
    if wrong.status_code != 403:  # the one-in-a-million real code
        pytest.skip("000000 happened to be valid")
    assert wrong.json() == WRONG_CODE
    assert _failure_count(email) == 1

    version = run_db(_auth_version(user_id))
    confirmed = client.post(
        "/api/auth/security/confirm",
        json={"password": PASSWORD, "code": _code(seed, user_id)},
    )
    assert confirmed.status_code == 200
    assert confirmed.headers["cache-control"] == "no-store"
    codes = confirmed.json()["backup_codes"]
    assert len(codes) == 10 == len(set(codes))
    # The caller's own sign-in ends with every other one.
    assert 'etchbi_session=""' in confirmed.headers["set-cookie"]
    assert run_db(_auth_version(user_id)) == version + 1
    assert run_db(_throttle_row(email)) is None
    digests = run_db(_backup_digests(user_id))
    assert len(digests) == 10
    assert not any(code.encode() in digest for code in codes for digest in digests)


def test_password_sign_in_requires_a_fresh_code(account) -> None:
    email, user_id = str(account["email"]), account["user_id"]
    client = TestClient(create_app())
    seed, backup = _enable(client, account)
    fresh = TestClient(create_app())

    missing = _login(fresh, email, PASSWORD)
    assert (missing.status_code, missing.json()) == (401, REQUIRED)
    assert "set-cookie" not in missing.headers
    # A wrong password never reveals the second step.
    assert _login(fresh, email, "wrong", "123456").json() == INVALID

    code = _code(seed, user_id)
    accepted = _login(fresh, email, PASSWORD, code.replace("", " ").strip())
    assert accepted.status_code == 200
    assert _cookie(fresh).auth_version == run_db(_auth_version(user_id))
    replay = _login(TestClient(create_app()), email, PASSWORD, code)
    assert (replay.status_code, replay.json()) == (401, WRONG_CODE)
    assert "set-cookie" not in replay.headers

    backup_login = _login(TestClient(create_app()), email, PASSWORD, backup[0].upper())
    assert backup_login.status_code == 200
    reused = _login(TestClient(create_app()), email, PASSWORD, backup[0])
    assert (reused.status_code, reused.json()) == (401, WRONG_CODE)
    status = fresh.get("/api/auth/security").json()
    assert status == {"mfa_enabled": True, "backup_codes_remaining": 9}


def test_omitted_codes_keep_failures_and_wrong_codes_spend_the_budget(
    account,
) -> None:
    email, user_id = str(account["email"]), account["user_id"]
    seed, _ = _enable(TestClient(create_app()), account)
    client = TestClient(create_app())
    for _ in range(3):
        assert _login(client, email, "wrong").status_code == 401
    assert _login(client, email, PASSWORD).json() == REQUIRED
    assert _failure_count(email) == 3
    assert _login(client, email, PASSWORD, "000000").status_code == 401
    assert _login(client, email, PASSWORD, "zzzz-zzzz-zzzz-zzzz").json() == WRONG_CODE
    assert _failure_count(email) == 5
    refused = _login(client, email, PASSWORD, _code(seed, user_id))
    assert refused.status_code == 429
    assert "set-cookie" not in refused.headers


def test_existing_account_invitation_needs_the_code_and_shares_replay(
    account,
) -> None:
    email, user_id = str(account["email"]), account["user_id"]
    seed, _ = _enable(TestClient(create_app()), account)
    token = run_db(_invite(email))
    client = TestClient(create_app())
    try:
        missing = _accept(client, token, PASSWORD)
        assert (missing.status_code, missing.json()) == (401, REQUIRED)
        assert "set-cookie" not in missing.headers
        assert run_db(_invitation_state(token)) == (None, 0)

        code = _code(seed, user_id)
        accepted = client.post(
            "/api/auth/invitations/accept",
            json={
                "token": token,
                "existing_account": True,
                "password": PASSWORD,
                "code": code,
            },
        )
        assert accepted.status_code == 200, accepted.text
        assert run_db(_invitation_state(token))[1] == 1
        assert _cookie(client).auth_version == run_db(_auth_version(user_id))
        # The same code cannot be replayed on the other password path.
        replay = _login(TestClient(create_app()), email, PASSWORD, code)
        assert replay.json() == WRONG_CODE
    finally:
        run_db(_drop_invitation_workspace(token))


def test_cookie_carries_the_version_from_the_password_check(account) -> None:
    email, user_id = str(account["email"]), account["user_id"]
    run_db(_sql("UPDATE users SET auth_version = 7 WHERE id = :id", id=user_id))
    client = TestClient(create_app())
    assert _login(client, email, PASSWORD).status_code == 200
    first = _cookie(client)
    assert first.auth_version == 7

    token = run_db(_invite(email))
    try:
        accepted = client.post(
            "/api/auth/invitations/accept-authenticated", json={"token": token}
        )
        assert accepted.status_code == 200, accepted.text
        moved = _cookie(client)
        # A workspace change keeps the sign-in it came from.
        assert moved.workspace_id != first.workspace_id
        assert (moved.session_id, moved.auth_version) == (first.session_id, 7)
        switched = client.post(
            "/api/auth/switch-workspace",
            json={"workspace_id": str(account["workspace_id"])},
        )
        assert switched.status_code == 200
        assert _cookie(client).auth_version == 7
    finally:
        run_db(_drop_invitation_workspace(token))


def test_password_change_needs_the_code_and_ends_sign_ins(account) -> None:
    email, user_id = str(account["email"]), account["user_id"]
    client = TestClient(create_app())
    seed, backup = _enable(client, account)

    short = client.post(
        "/api/auth/security/password",
        json={"password": PASSWORD, "new_password": "short-secret"[:5]},
    )
    assert short.status_code == 422
    assert "short" not in short.text and PASSWORD not in short.text

    body = {"password": PASSWORD, "new_password": NEW_PASSWORD}
    missing = client.post("/api/auth/security/password", json=body)
    assert (missing.status_code, missing.json()) == (403, REQUIRED)
    wrong = client.post(
        "/api/auth/security/password", json={**body, "password": "wrong"}
    )
    assert (wrong.status_code, wrong.json()) == (403, {"detail": "Incorrect password"})

    version = run_db(_auth_version(user_id))
    changed = client.post(
        "/api/auth/security/password", json={**body, "code": backup[1]}
    )
    assert changed.status_code == 204
    assert 'etchbi_session=""' in changed.headers["set-cookie"]
    assert run_db(_auth_version(user_id)) == version + 1

    assert _login(TestClient(create_app()), email, PASSWORD).json() == INVALID
    signed_in = _login(
        TestClient(create_app()), email, NEW_PASSWORD, _code(seed, user_id)
    )
    assert signed_in.status_code == 200


def test_a_session_from_before_a_change_cannot_make_another(account) -> None:
    email, user_id = str(account["email"]), account["user_id"]
    first, second = TestClient(create_app()), TestClient(create_app())
    for client in (first, second):
        assert _login(client, email, PASSWORD).status_code == 200
    body = {"password": PASSWORD, "new_password": NEW_PASSWORD}
    assert first.post("/api/auth/security/password", json=body).status_code == 204
    stale = second.post(
        "/api/auth/security/password",
        json={"password": NEW_PASSWORD, "new_password": "yet another passphrase"},
    )
    assert stale.status_code == 401
    assert stale.json()["code"] == "session_invalid"
    assert run_db(_auth_version(user_id)) == 1


def test_disable_takes_a_code_and_turns_the_step_off(account) -> None:
    email, user_id = str(account["email"]), account["user_id"]
    client = TestClient(create_app())
    _, backup = _enable(client, account)

    blank = client.post(
        "/api/auth/security/disable", json={"password": PASSWORD, "code": ""}
    )
    assert (blank.status_code, blank.json()) == (403, REQUIRED)
    wrong = client.post(
        "/api/auth/security/disable", json={"password": PASSWORD, "code": "000000"}
    )
    assert wrong.status_code == 403
    assert (
        client.post(
            "/api/auth/security/enroll", json={"password": PASSWORD}
        ).status_code
        == 409
    )

    disabled = client.post(
        "/api/auth/security/disable", json={"password": PASSWORD, "code": backup[2]}
    )
    assert disabled.status_code == 204
    assert run_db(_factor(user_id)) is None
    assert run_db(_backup_digests(user_id)) == []
    again = TestClient(create_app())
    assert _login(again, email, PASSWORD).status_code == 200
    assert (
        again.post(
            "/api/auth/security/disable", json={"password": PASSWORD, "code": "000000"}
        ).status_code
        == 409
    )


def test_expired_setup_must_start_again(account) -> None:
    email, user_id = str(account["email"]), account["user_id"]
    client = TestClient(create_app())
    assert _login(client, email, PASSWORD).status_code == 200
    seed = _seed_of(
        client.post("/api/auth/security/enroll", json={"password": PASSWORD}).json()[
            "secret"
        ]
    )
    run_db(
        _sql(
            "UPDATE user_mfa SET pending_expires_at = now() - interval '1 second'"
            " WHERE user_id = :id",
            id=user_id,
        )
    )
    expired = client.post(
        "/api/auth/security/confirm",
        json={"password": PASSWORD, "code": _code(seed, user_id)},
    )
    assert expired.status_code == 409
    assert run_db(_factor(user_id))["enabled_at"] is None  # type: ignore[index]


def test_security_routes_need_a_signed_in_browser(account) -> None:
    client = TestClient(create_app())
    assert client.get("/api/auth/security").status_code == 401
    response = client.post("/api/auth/security/enroll", json={"password": PASSWORD})
    assert response.status_code == 401


def test_validation_errors_do_not_echo_codes_or_passwords(account) -> None:
    client = TestClient(create_app())
    long_code = "9" * 65
    response = client.post(
        "/api/auth/login",
        json={"email": account["email"], "password": PASSWORD, "code": long_code},
    )
    assert response.status_code == 422
    assert long_code not in response.text and PASSWORD not in response.text
    assert _login(client, str(account["email"]), PASSWORD).status_code == 200
    response = client.post("/api/auth/security/confirm", json={"password": PASSWORD})
    assert response.status_code == 422
    assert PASSWORD not in response.text


async def _parallel(
    requests: list[tuple[str, dict[str, Any]]], cookies: dict[str, str] | None = None
) -> list[tuple[int, Any]]:
    get_engine.cache_clear()
    app = create_app()
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test",
                cookies=cookies,
            ) as client,
        ):

            async def send(path: str, body: dict[str, Any]) -> tuple[int, Any]:
                response = await client.post(path, json=body)
                return response.status_code, response.json()

            return await asyncio.gather(*(send(p, b) for p, b in requests))
    finally:
        await get_engine().dispose()
        get_engine.cache_clear()


def test_one_code_signs_in_once_across_routes_and_parallel_requests(
    account,
) -> None:
    email, user_id = str(account["email"]), account["user_id"]
    seed, _ = _enable(TestClient(create_app()), account)
    token = run_db(_invite(email))
    code = _code(seed, user_id)
    login = ("/api/auth/login", {"email": email, "password": PASSWORD, "code": code})
    accept = (
        "/api/auth/invitations/accept",
        {"token": token, "existing_account": True, "password": PASSWORD, "code": code},
    )
    try:
        results = asyncio.run(_parallel([login, accept, login, accept]))
    finally:
        run_db(_drop_invitation_workspace(token))
    assert sorted(status for status, _ in results) == [200, 401, 401, 401]
    assert [body for status, body in results if status == 401] == [WRONG_CODE] * 3


def test_parallel_confirmations_enable_once(account) -> None:
    email, user_id = str(account["email"]), account["user_id"]
    client = TestClient(create_app())
    assert _login(client, email, PASSWORD).status_code == 200
    seed = _seed_of(
        client.post("/api/auth/security/enroll", json={"password": PASSWORD}).json()[
            "secret"
        ]
    )
    body = {"password": PASSWORD, "code": _code(seed, user_id)}
    confirm = ("/api/auth/security/confirm", body)
    results = asyncio.run(
        _parallel(
            [confirm] * 3,
            cookies={SESSION_COOKIE_NAME: client.cookies[SESSION_COOKIE_NAME]},
        )
    )
    statuses = sorted(status for status, _ in results)
    assert statuses == [200, 401, 401]
    assert run_db(_auth_version(user_id)) == 1
    assert len(run_db(_backup_digests(user_id))) == 10


@pytest.mark.parametrize("use_reset", [True, False])
def test_replacing_password_cancels_unconfirmed_setup(account, use_reset) -> None:
    client = TestClient(create_app())
    email, user = account["email"], account["user_id"]
    assert _login(client, email, PASSWORD).status_code == 200
    setup = client.post("/api/auth/security/enroll", json={"password": PASSWORD})
    assert setup.status_code == 200
    seed = _seed_of(setup.json()["secret"])
    if use_reset:
        _reset(email)
    else:
        assert (
            client.post(
                "/api/auth/security/password",
                json={"password": PASSWORD, "new_password": NEW_PASSWORD},
            ).status_code
            == 204
        )
    assert _login(client, email, NEW_PASSWORD).status_code == 200
    assert (
        client.post(
            "/api/auth/security/confirm",
            json={"password": NEW_PASSWORD, "code": _code(seed, user)},
        ).status_code
        == 409
    )
    assert run_db(_factor(user)) is None


def _reset(email: str) -> None:
    token = run_db(issue_reset_code(email))
    assert token is not None
    client = TestClient(create_app())
    response = client.post(
        "/api/auth/reset-password",
        json={"email": email, "reset_code": token, "new_password": NEW_PASSWORD},
    )
    assert response.status_code == 204
    assert "set-cookie" not in response.headers


def test_reset_preserves_active_factor_and_spent_backup_codes(account) -> None:
    client = TestClient(create_app())
    _, codes = _enable(client, account)
    email = account["email"]
    assert _login(client, email, PASSWORD, codes[0]).status_code == 200
    _reset(email)
    assert client.get("/api/auth/session").status_code == 401
    assert _login(client, email, NEW_PASSWORD).json() == REQUIRED
    assert _login(client, email, NEW_PASSWORD, codes[0]).json() == WRONG_CODE
    assert _login(client, email, NEW_PASSWORD, codes[1]).status_code == 200
    assert client.get("/api/auth/security").json()["backup_codes_remaining"] == 8


def test_daily_code_limit_follows_user_without_blocking_backup_codes(account) -> None:
    email, user_id = account["email"], account["user_id"]
    current = TestClient(create_app())
    seed, backup = _enable(current, account)
    guest = TestClient(create_app())
    # The used step is always invalid, even at a time boundary.
    step = run_db(_factor(user_id))
    assert step
    spent = totp.code_at(seed, step["last_used_step"])
    for i in range(12):
        assert _login(guest, email, PASSWORD, spent).json() == WRONG_CODE
        if i % 4 == 3:
            # A legitimate login resets the short budget only.
            assert _login(guest, email, PASSWORD, backup[i // 4]).status_code == 200
    code = _code(seed, user_id)
    assert _login(guest, email, PASSWORD).json() == REQUIRED
    token = run_db(_invite(email))
    try:
        for refused in (
            _login(guest, email, PASSWORD, code),
            current.post(
                "/api/auth/security/disable",
                json={"password": PASSWORD, "code": code},
            ),
            guest.post(
                "/api/auth/invitations/accept",
                json={
                    "token": token,
                    "existing_account": True,
                    "password": PASSWORD,
                    "code": code,
                },
            ),
        ):
            assert refused.status_code == 429
            assert 86000 < int(refused.headers["retry-after"]) <= 86400
            assert refused.headers["X-EtchBI-Limit"] == "authenticator"
            assert "set-cookie" not in refused.headers
        assert run_db(_invitation_state(token)) == (None, 0)
        assert _login(guest, email, PASSWORD, backup[3]).status_code == 200
        assert _login(guest, email, PASSWORD, code).status_code == 429
        run_db(
            _sql(
                "UPDATE sign_in_throttles SET failed_at = ARRAY(SELECT"
                " f - interval '25 hours' FROM unnest(failed_at) f)"
                " WHERE identity_key = :key",
                key=authenticator_key(user_id),
            )
        )
        assert _login(guest, email, PASSWORD, _code(seed, user_id)).status_code == 200
    finally:
        run_db(_drop_invitation_workspace(token))


def test_final_backup_renews_without_a_factor_bypass(account) -> None:
    current = TestClient(create_app())
    _, backup = _enable(current, account)
    email, user_id = account["email"], account["user_id"]
    guest = TestClient(create_app())
    last = backup[-1]
    # Retain only the last unused code to simulate prior single uses.
    run_db(
        _sql(
            "UPDATE user_mfa_backup_codes SET used_at=now()"
            " WHERE user_id=:id AND code_digest <> :digest",
            id=user_id,
            digest=backup_code_digest(user_id, last),
        )
    )
    payload = {"email": email, "password": PASSWORD, "code": last}
    uri = "/api/auth/security/replace-backup-codes"
    assert guest.post(uri, json={**payload, "password": "wrong"}).status_code == 401
    assert guest.post(uri, json={**payload, "code": backup[0]}).status_code == 401
    token = run_db(_invite(email))
    try:
        for result in (
            _login(guest, email, PASSWORD, last),
            guest.post(
                "/api/auth/invitations/accept",
                json={**payload, "token": token, "existing_account": True},
            ),
            current.post(
                "/api/auth/security/password",
                json={**payload, "new_password": NEW_PASSWORD},
            ),
        ):
            assert result.status_code in (401, 403)
            assert result.json()["detail"] == "last_backup_code"
        assert run_db(_invitation_state(token)) == (None, 0)
        assert current.get("/api/auth/security").json()["backup_codes_remaining"] == 1
    finally:
        run_db(_drop_invitation_workspace(token))
    result = guest.post(uri, json=payload)
    assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
    codes = result.json()["backup_codes"]
    assert len(set(codes)) == 10 and set(codes).isdisjoint(backup)
    assert guest.get("/api/auth/session").status_code == 401
    assert current.get("/api/auth/session").status_code == 401
    assert guest.post(uri, json=payload).status_code == 401
    assert _login(guest, email, PASSWORD).json() == REQUIRED
    assert _login(guest, email, PASSWORD, codes[0]).status_code == 200
    assert guest.get("/api/auth/security").json()["backup_codes_remaining"] == 9


def test_replacement_needs_a_real_backup_and_an_enabled_factor(account) -> None:
    guest = TestClient(create_app())
    payload = {"email": account["email"], "password": PASSWORD, "code": "backup"}
    uri = "/api/auth/security/replace-backup-codes"
    assert guest.post(uri, json=payload).status_code == 401
    seed, backup = _enable(guest, account)
    payload["code"] = _code(seed, account["user_id"])
    assert guest.post(uri, json=payload).status_code == 401
    payload["code"] = backup[0]
    assert guest.post(uri, json=payload).status_code == 200
    assert _login(guest, account["email"], PASSWORD, backup[1]).json() == WRONG_CODE
