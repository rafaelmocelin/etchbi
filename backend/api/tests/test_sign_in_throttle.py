"""Shared password-failure throttle across sign-in and invitation acceptance."""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from collections.abc import Awaitable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.api.app import create_app
from backend.auth.passwords import hash_password
from backend.models.schema import sign_in_throttles_table
from backend.shared.config import get_settings
from backend.shared.db import get_engine, metadata_session
from backend.storage import sign_in_throttle

PASSWORD = "correct-password"
THROTTLED = {"detail": "Too many sign-in attempts. Try again later."}
INVALID = {"detail": "Invalid email or password"}


def run_db[T](awaitable: Awaitable[T]) -> T:
    async def runner() -> T:
        get_engine.cache_clear()
        try:
            return await awaitable
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    return asyncio.run(runner())


@pytest.fixture
def account(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, object]]:
    monkeypatch.setenv("ETCHBI_SESSION_SECRET", "throttle-test-session-secret")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", "")
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", "")
    get_settings.cache_clear()
    workspace_id, user_id = uuid.uuid4(), uuid.uuid4()
    email = f"throttle-{user_id.hex[:12]}@example.com"
    run_db(_seed(workspace_id, user_id, email))
    try:
        yield {"workspace_id": workspace_id, "user_id": user_id, "email": email}
    finally:
        run_db(_cleanup(workspace_id, user_id, email))
        get_settings.cache_clear()


async def _seed(workspace_id: uuid.UUID, user_id: uuid.UUID, email: str) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Acme Corp', :slug, 'internal')"
            ),
            {"id": workspace_id, "slug": f"workspace-{workspace_id.hex[:8]}"},
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Member User', :hashed)"
            ),
            {"id": user_id, "email": email, "hashed": hash_password(PASSWORD)},
        )
        await session.execute(
            text(
                "INSERT INTO workspace_members (workspace_id, user_id, role)"
                " VALUES (:workspace_id, :user_id, 'member')"
            ),
            {"workspace_id": workspace_id, "user_id": user_id},
        )
        await session.commit()


async def _cleanup(workspace_id: uuid.UUID, user_id: uuid.UUID, email: str) -> None:
    async with metadata_session() as session:
        for statement in (
            "DELETE FROM audit_log_entries WHERE workspace_id = :workspace_id",
            "DELETE FROM workspace_members WHERE user_id = :user_id",
            "DELETE FROM invitations WHERE email = :email",
            "DELETE FROM users WHERE id = :user_id",
            "DELETE FROM workspaces WHERE id = :workspace_id",
        ):
            await session.execute(
                text(statement),
                {"workspace_id": workspace_id, "user_id": user_id, "email": email},
            )
        await session.execute(
            sa.delete(sign_in_throttles_table).where(
                sign_in_throttles_table.c.identity_key
                == sign_in_throttle.identity_key(email)
            )
        )
        await session.commit()


async def _invite(email: str) -> str:
    """A pending invitation into a second Workspace for an existing account."""
    token = uuid.uuid4().hex
    workspace_id = uuid.uuid4()
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Beta Corp', :slug, 'internal')"
            ),
            {"id": workspace_id, "slug": f"workspace-{workspace_id.hex[:8]}"},
        )
        await session.execute(
            text(
                "INSERT INTO invitations (id, workspace_id, email, role,"
                " token_hash, expires_at)"
                " VALUES (:id, :workspace_id, :email, 'viewer', :hash, :exp)"
            ),
            {
                "id": uuid.uuid4(),
                "workspace_id": workspace_id,
                "email": email,
                "hash": hashlib.sha256(token.encode()).hexdigest(),
                "exp": datetime.now(UTC) + timedelta(days=1),
            },
        )
        await session.commit()
    return token


async def _invitation_state(token: str) -> tuple[object, int]:
    async with metadata_session() as session:
        row = (
            await session.execute(
                text(
                    "SELECT i.accepted_at, (SELECT count(*) FROM workspace_members m"
                    " WHERE m.workspace_id = i.workspace_id) FROM invitations i"
                    " WHERE token_hash = :hash"
                ),
                {"hash": hashlib.sha256(token.encode()).hexdigest()},
            )
        ).one()
    return row[0], int(row[1])


async def _drop_invitation_workspace(token: str) -> None:
    async with metadata_session() as session:
        workspace_id = (
            await session.execute(
                text("SELECT workspace_id FROM invitations WHERE token_hash = :hash"),
                {"hash": hashlib.sha256(token.encode()).hexdigest()},
            )
        ).scalar_one()
        for table in ("audit_log_entries", "workspace_members", "invitations"):
            await session.execute(
                text(f"DELETE FROM {table} WHERE workspace_id = :id"),
                {"id": workspace_id},
            )
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :id"), {"id": workspace_id}
        )
        await session.commit()


async def _throttle_rows() -> list[dict[str, object]]:
    async with metadata_session() as session:
        rows = await session.execute(sa.select(sign_in_throttles_table))
    return [dict(row) for row in rows.mappings()]


async def _throttle_row(email: str) -> dict[str, object] | None:
    key = sign_in_throttle.identity_key(email)
    rows = [row for row in await _throttle_rows() if row["identity_key"] == key]
    return rows[0] if rows else None


async def _age_failures(email: str, seconds: int) -> None:
    """Move recorded failures into the past instead of sleeping."""
    async with metadata_session() as session:
        await session.execute(
            text(
                "UPDATE sign_in_throttles SET failed_at = ARRAY(SELECT"
                " f - make_interval(secs => :s) FROM unnest(failed_at) f),"
                " expires_at = expires_at - make_interval(secs => :s)"
                " WHERE identity_key = :key"
            ),
            {"s": seconds, "key": sign_in_throttle.identity_key(email)},
        )
        await session.commit()


def _login(client: TestClient, email: str, password: str) -> Any:
    return client.post("/api/auth/login", json={"email": email, "password": password})


def _accept(client: TestClient, token: str, password: str) -> Any:
    return client.post(
        "/api/auth/invitations/accept",
        json={"token": token, "existing_account": True, "password": password},
    )


def _assert_throttled(response: Any) -> int:
    assert response.status_code == 429
    assert response.json() == THROTTLED
    assert "set-cookie" not in response.headers
    retry_after = response.headers["retry-after"]
    assert retry_after.isdigit()
    assert 1 <= int(retry_after) <= 60
    return int(retry_after)


def test_invitation_cannot_authenticate_with_default_hash_in_production(
    account, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.api.tests.test_setup_api import (
        PUBLIC_BOOTSTRAP_PASSWORD,
        use_environment,
    )
    from backend.auth.bootstrap import BOOTSTRAP_PASSWORD_HASH

    async def set_default_hash() -> None:
        async with metadata_session() as session:
            await session.execute(
                text("UPDATE users SET hashed_password = :hash WHERE id = :id"),
                {"id": account["user_id"], "hash": BOOTSTRAP_PASSWORD_HASH},
            )
            await session.commit()

    use_environment(monkeypatch, "production")
    email = str(account["email"])
    run_db(set_default_hash())
    token = run_db(_invite(email))
    try:
        response = _accept(TestClient(create_app()), token, PUBLIC_BOOTSTRAP_PASSWORD)
        assert response.status_code == 401
        assert "set-cookie" not in response.headers
        assert run_db(_invitation_state(token)) == (None, 0)
        assert run_db(_throttle_row(email)) is not None
    finally:
        run_db(_drop_invitation_workspace(token))


def test_login_allows_five_failures_then_refuses_without_session(account) -> None:
    email = str(account["email"])
    client = TestClient(create_app())

    for _ in range(5):
        response = _login(client, email, "wrong-password")
        assert response.status_code == 401
        assert response.json() == INVALID

    # Even the right password is refused until the window passes.
    _assert_throttled(_login(client, email, PASSWORD))
    # Normalization: case and surrounding space share one budget.
    _assert_throttled(_login(client, f"  {email.upper()} ", PASSWORD))
    assert client.cookies.get("etchbi_session") is None


def test_unknown_identity_is_throttled_like_a_known_one(account) -> None:
    unknown = f"nobody-{uuid.uuid4().hex[:12]}@example.com"
    client = TestClient(create_app())
    try:
        for _ in range(5):
            response = _login(client, unknown, "wrong-password")
            assert response.status_code == 401
            assert response.json() == INVALID
        _assert_throttled(_login(client, unknown, "wrong-password"))
    finally:
        run_db(_cleanup(uuid.uuid4(), uuid.uuid4(), unknown))


def test_budget_is_shared_between_login_and_invitation_and_replicas(
    account,
) -> None:
    email = str(account["email"])
    token = run_db(_invite(email))
    # Two app instances stand in for separate API processes.
    first, second = TestClient(create_app()), TestClient(create_app())
    try:
        for client in (first, second, first):
            assert _login(client, email, "wrong-password").status_code == 401
        for client in (second, first):
            rejected = _accept(client, token, "wrong-password")
            assert rejected.status_code == 401
            assert rejected.json() == INVALID

        _assert_throttled(_accept(second, token, PASSWORD))
        _assert_throttled(_login(first, email, PASSWORD))
        # Failures survived the rolled-back acceptance; the invitation did not.
        accepted_at, members = run_db(_invitation_state(token))
        assert accepted_at is None
        assert members == 0
        row = run_db(_throttle_row(email))
        assert row is not None
        assert len(row["failed_at"]) == 5  # type: ignore[arg-type]
    finally:
        run_db(_drop_invitation_workspace(token))


def test_refused_retries_do_not_extend_the_window(account) -> None:
    email = str(account["email"])
    client = TestClient(create_app())
    for _ in range(5):
        _login(client, email, "wrong-password")
    before = run_db(_throttle_row(email))

    waits = [
        _assert_throttled(_login(client, email, "wrong-password")) for _ in range(3)
    ]

    assert run_db(_throttle_row(email)) == before
    assert waits == sorted(waits, reverse=True)

    run_db(_age_failures(email, 61))
    assert _login(client, email, PASSWORD).status_code == 200


def test_sliding_window_counts_only_the_last_sixty_seconds(account) -> None:
    email = str(account["email"])
    client = TestClient(create_app())
    for _ in range(4):
        _login(client, email, "wrong-password")
    run_db(_age_failures(email, 61))

    for _ in range(5):
        assert _login(client, email, "wrong-password").status_code == 401
    _assert_throttled(_login(client, email, PASSWORD))
    row = run_db(_throttle_row(email))
    assert row is not None
    assert len(row["failed_at"]) == 5  # type: ignore[arg-type]


def test_successful_credentials_reset_the_budget(account) -> None:
    email = str(account["email"])
    token = run_db(_invite(email))
    client = TestClient(create_app())
    try:
        for _ in range(4):
            assert _login(client, email, "wrong-password").status_code == 401
        assert _login(client, email, PASSWORD).status_code == 200
        assert run_db(_throttle_row(email)) is None

        for _ in range(4):
            assert _accept(client, token, "wrong-password").status_code == 401
        assert _accept(client, token, PASSWORD).status_code == 200
        assert run_db(_throttle_row(email)) is None
        accepted_at, members = run_db(_invitation_state(token))
        assert accepted_at is not None
        assert members == 1
    finally:
        run_db(_drop_invitation_workspace(token))


def test_correct_password_without_membership_keeps_reinvitation_usable(account) -> None:
    email = str(account["email"])

    async def remove_memberships() -> None:
        async with metadata_session() as session:
            await session.execute(
                text("DELETE FROM workspace_members WHERE user_id = :id"),
                {"id": account["user_id"]},
            )
            await session.commit()

    run_db(remove_memberships())
    token = run_db(_invite(email))
    client = TestClient(create_app())
    try:
        for _ in range(4):
            assert _login(client, email, "wrong-password").status_code == 401
        response = _login(client, email, PASSWORD)
        assert response.status_code == 401
        assert response.json() == INVALID
        assert "set-cookie" not in response.headers
        assert _accept(client, token, PASSWORD).status_code == 200
    finally:
        run_db(_drop_invitation_workspace(token))


def test_concurrent_failures_cannot_exceed_the_budget(account) -> None:
    email = str(account["email"])
    token = run_db(_invite(email))

    async def attempts() -> list[int]:
        get_engine.cache_clear()
        app = create_app()
        active = peak = 0

        @sa.event.listens_for(get_engine().sync_engine, "checkout")
        def checkout(*_: Any) -> None:
            nonlocal active, peak
            active += 1
            peak = max(peak, active)

        @sa.event.listens_for(get_engine().sync_engine, "checkin")
        def checkin(*_: Any) -> None:
            nonlocal active
            active -= 1

        try:
            async with (
                app.router.lifespan_context(app),
                httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url="http://test"
                ) as client,
            ):

                async def attempt(index: int) -> int:
                    if index % 2:
                        response = await client.post(
                            "/api/auth/login",
                            json={"email": email, "password": "wrong-password"},
                        )
                    else:
                        response = await client.post(
                            "/api/auth/invitations/accept",
                            json={
                                "token": token,
                                "existing_account": True,
                                "password": "wrong-password",
                            },
                        )
                    return response.status_code

                responses = await asyncio.gather(*(attempt(i) for i in range(20)))
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()
        assert 0 < peak <= 8
        return sorted(responses)

    try:
        assert asyncio.run(attempts()) == [401] * 5 + [429] * 15
    finally:
        run_db(_drop_invitation_workspace(token))
    row = run_db(_throttle_row(email))
    assert row is not None
    assert len(row["failed_at"]) == 5  # type: ignore[arg-type]


def test_counters_hold_no_email_and_stale_rows_are_pruned(account) -> None:
    email = str(account["email"])
    stale_keys = [uuid.uuid4().hex for _ in range(3)]

    async def seed_stale() -> None:
        async with metadata_session() as session:
            for key in stale_keys:
                await session.execute(
                    sa.insert(sign_in_throttles_table).values(
                        identity_key=key,
                        failed_at=[datetime.now(UTC) - timedelta(minutes=5)],
                        expires_at=datetime.now(UTC) - timedelta(minutes=4),
                    )
                )
            await session.commit()

    run_db(seed_stale())
    client = TestClient(create_app())
    _login(client, email, "wrong-password")

    rows = run_db(_throttle_rows())
    keys = {row["identity_key"] for row in rows}
    assert not keys & set(stale_keys)
    assert sign_in_throttle.identity_key(email) in keys
    for row in rows:
        assert email not in repr(row).lower()
        assert email.split("@")[0] not in repr(row).lower()
    assert sign_in_throttle.identity_key(email) == sign_in_throttle.identity_key(
        f" {email.upper()} "
    )
