"""End one browser session, including copies and pre-upgrade cookies."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import text

from backend.api.app import create_app
from backend.api.tests.test_auth_api import _cleanup_member, _seed_member, run_db
from backend.auth.session_cookie import (
    SESSION_COOKIE_NAME,
    SessionData,
    decode_session_cookie,
    encode_session_cookie,
)
from backend.shared.config import Settings, get_settings
from backend.shared.db import metadata_session
from backend.shared.errors import SessionInvalidError
from backend.storage.account_security import invalidate_access, lock_current_credentials
from backend.storage.mcp_access import create_token

IDENTITY = {"email": "office@example.test", "password": "synthetic-only"}
SECRET = "test-only-browser-session-lifetime-secret"


@pytest.fixture()
def member(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[UUID, UUID]]:
    monkeypatch.setenv("ETCHBI_SESSION_SECRET", SECRET)
    monkeypatch.setenv("ETCHBI_SESSION_HOURS", "8")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()
    workspace_id, user_id = uuid4(), uuid4()
    run_db(_seed_member(workspace_id=workspace_id, user_id=user_id, **IDENTITY))
    try:
        yield workspace_id, user_id
    finally:
        run_db(_cleanup_member(workspace_id, user_id))
        get_settings.cache_clear()


def _browser(value: str) -> TestClient:
    client = TestClient(create_app())
    client.cookies.set(SESSION_COOKIE_NAME, value)
    return client


def _legacy(value: SessionData) -> str:
    # Exact v1 envelope used before the sign-in ID and upper bound.
    def encoded(data: bytes) -> str:
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")

    payload = encoded(
        json.dumps(
            {
                "v": 1,
                "user_id": str(value.user_id),
                "workspace_id": str(value.workspace_id),
                "issued_at": value.issued_at.isoformat(),
            }
        ).encode()
    )
    signature = hmac.new(SECRET.encode(), payload.encode(), hashlib.sha256).digest()
    return f"{payload}.{encoded(signature)}"


@pytest.mark.parametrize("hours", [0, -1, 721])
def test_settings_reject_unbounded_or_invalid_hours(hours: int) -> None:
    with pytest.raises(ValidationError):
        Settings(etchbi_session_hours=hours)


def test_absolute_boundaries_use_the_earlier_deadline() -> None:
    start = datetime.now(UTC)
    expiry = start + timedelta(hours=8)
    session = SessionData(uuid4(), uuid4(), issued_at=start, expires_at=expiry)
    assert session.is_current(expiry - timedelta(microseconds=1), 8)
    assert not session.is_current(expiry, 8)
    assert not session.is_current(expiry, 24)
    assert not session.is_current(start + timedelta(hours=4), 4)
    assert not session.is_current(start - timedelta(minutes=2), 8)


def test_end_one_login_and_leave_independent_login_and_grant_usable(
    member: tuple[UUID, UUID],
) -> None:
    workspace_id, _ = member
    first, other = TestClient(create_app()), TestClient(create_app())
    for client in (first, other):
        assert client.post("/api/auth/login", json=IDENTITY).status_code == 200
    value = first.cookies[SESSION_COOKIE_NAME]
    signed = decode_session_cookie(value, secret=SECRET)
    assert signed.expires_at == signed.issued_at + timedelta(hours=8)
    assert (
        signed.session_id
        != decode_session_cookie(
            other.cookies[SESSION_COOKIE_NAME], secret=SECRET
        ).session_id
    )
    grant = first.post("/api/auth/mcp-tokens")
    assert grant.status_code == 201
    grant_id = grant.json()["id"]
    assert first.post("/api/auth/logout").status_code == 204
    assert _browser(value).post("/api/auth/logout").status_code == 204
    for path in (
        "/api/auth/session",
        "/api/auth/mcp-tokens",
        f"/api/workspaces/{workspace_id}/me",
    ):
        denial = _browser(value).get(path)
        assert denial.status_code == 401
        assert denial.json()["code"] == "session_invalid"
        assert "Max-Age=0" in denial.headers["set-cookie"]
    consent = _browser(value).post("/api/auth/assistant-consent", json={})
    assert consent.status_code == 401
    assert other.get("/api/auth/session").status_code == 200
    active = other.get("/api/auth/mcp-tokens")
    assert [entry["id"] for entry in active.json()] == [grant_id]
    assert other.delete(f"/api/auth/mcp-tokens/{grant_id}").status_code == 204
    assert other.get("/api/auth/mcp-tokens").json() == []


def test_legacy_cookie_can_be_revoked_and_does_not_block_a_new_login(
    member: tuple[UUID, UUID],
) -> None:
    workspace, user = member
    value = _legacy(SessionData(user, workspace))
    assert _browser(value).get("/api/auth/session").status_code == 200
    assert _browser(value).post("/api/auth/logout").status_code == 204
    assert _browser(value).get("/api/auth/session").status_code == 401
    fresh = _browser(value).post("/api/auth/login", json=IDENTITY)
    assert fresh.status_code == 200
    assert (
        _browser(fresh.cookies[SESSION_COOKIE_NAME])
        .get("/api/auth/session")
        .status_code
        == 200
    )


@pytest.mark.parametrize("legacy", [True, False])
def test_timed_out_session_cannot_switch_or_sign_in_silently(
    member: tuple[UUID, UUID],
    legacy: bool,
) -> None:
    workspace, user = member
    signed = SessionData(
        user, workspace, issued_at=datetime.now(UTC) - timedelta(hours=9)
    )
    value = _legacy(signed) if legacy else encode_session_cookie(signed, secret=SECRET)
    seen = _browser(value).get("/api/auth/session")
    assert seen.status_code == 401 and "Max-Age=0" in seen.headers["set-cookie"]
    assert (
        _browser(value)
        .post("/api/auth/switch-workspace", json={"workspace_id": str(workspace)})
        .status_code
        == 401
    )
    assert _browser(value).post("/api/auth/login", json=IDENTITY).status_code == 200


def test_logout_cleans_old_markers_and_keeps_live_ones(
    member: tuple[UUID, UUID],
) -> None:
    workspace, user = member
    previous = uuid4()
    current = SessionData(user, workspace)

    async def old() -> None:
        async with metadata_session() as db, db.begin():
            await db.execute(
                text("""
                INSERT INTO ended_browser_sessions (user_id, session_id, discard_at)
                VALUES (:user, :previous, now() - interval '1 hour')
            """),
                {"user": user, "previous": previous},
            )

    async def stored() -> list[UUID]:
        async with metadata_session() as db:
            return list(
                await db.scalars(
                    text(
                        "SELECT session_id FROM ended_browser_sessions "
                        "WHERE user_id=:user"
                    ),
                    {"user": user},
                )
            )

    run_db(old())
    response = _browser(encode_session_cookie(current, secret=SECRET)).post(
        "/api/auth/logout"
    )
    assert response.status_code == 204
    assert run_db(stored()) == [current.session_id]


def test_security_change_ends_all_copies_and_personal_grants(
    member: tuple[UUID, UUID],
) -> None:
    workspace, user = member
    cookie = SessionData(user, workspace)
    copies = [
        _legacy(cookie),
        *(
            encode_session_cookie(SessionData(user, workspace), secret=SECRET)
            for _ in range(2)
        ),
    ]
    assert _browser(copies[0]).post("/api/auth/mcp-tokens").status_code == 201

    async def change() -> None:
        async with metadata_session() as session, session.begin():
            await invalidate_access(session, user)
        # A request past the middleware check may still be waiting to grant.
        async with metadata_session() as session, session.begin():
            with pytest.raises(SessionInvalidError):
                await lock_current_credentials(session, user, cookie)
            assert (
                await session.scalar(
                    text("SELECT count(*) FROM mcp_tokens WHERE user_id=:user"),
                    {"user": user},
                )
                == 0
            )

    run_db(change())
    for value in copies:
        assert _browser(value).get("/api/auth/session").status_code == 401
        assert _browser(value).post("/api/auth/mcp-tokens").status_code == 401
        assert (
            _browser(value)
            .post("/api/auth/switch-workspace", json={"workspace_id": str(workspace)})
            .status_code
            == 401
        )


def test_reset_and_pending_assistant_approval_commit_in_the_right_order(
    member: tuple[UUID, UUID],
) -> None:
    workspace, user = member

    async def race() -> None:
        # Simulate the transaction in exchange() after it claims the code.
        owner = {"user": user, "ws": workspace, "code": uuid4().bytes}
        async with metadata_session() as session, session.begin():
            for key in (owner["code"], uuid4().bytes):
                await session.execute(
                    text("""INSERT INTO mcp_consents
                        (user_id, workspace_id, request_hash, challenge, code_hash,
                         resource, oauth_client)
                        VALUES (:user, :ws, :key, 'challenge', :key, 'test', 'Claude')
                    """),
                    {**owner, "key": key},
                )

        async with metadata_session() as granting, metadata_session() as changing:
            async with granting.begin():
                await granting.execute(
                    text(
                        "UPDATE mcp_consents SET code_hash=NULL WHERE code_hash=:code"
                    ),
                    owner,
                )
                backend = await changing.scalar(text("SELECT pg_backend_pid()"))
                change = asyncio.create_task(invalidate_access(changing, user))
                async with asyncio.timeout(5):
                    while not change.done():
                        if await granting.scalar(
                            text(
                                "SELECT pg_backend_pid() = ANY(pg_blocking_pids(:pid))"
                            ),
                            {"pid": backend},
                        ):
                            break
                        await asyncio.sleep(0.01)
                await create_token(granting, user, workspace)
            await change
            await changing.commit()
            assert (
                await granting.scalar(
                    text("SELECT count(*) FROM mcp_tokens WHERE user_id=:user"), owner
                )
                == 0
            )
            # Approvals cannot be exchanged or approved a second time.
            assert (
                await granting.execute(
                    text("SELECT code_hash FROM mcp_consents WHERE user_id=:user"),
                    owner,
                )
            ).scalars().all() == [None, None]

    run_db(race())
