from __future__ import annotations

import asyncio
import importlib.util
import uuid
from collections.abc import Awaitable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend.api.app import create_app
from backend.auth.bootstrap import (
    BOOTSTRAP_PASSWORD_HASH,
    BOOTSTRAP_USER_ID,
    BOOTSTRAP_WORKSPACE_ID,
)
from backend.auth.passwords import hash_password, verify_password
from backend.evaluation.model_check.ids import MODEL_CHECK_USER_ID
from backend.shared.config import get_settings
from backend.shared.db import get_engine, metadata_session

PUBLIC_BOOTSTRAP_PASSWORD = "bootstrap"
NEW_PASSWORD = "a-long-new-password"
MIGRATION_0012 = (
    Path(__file__).resolve().parents[2]
    / "migrations"
    / "versions"
    / "0012_bootstrap_session_auth.py"
)


@dataclass
class Install:
    user_id: uuid.UUID
    workspace_id: uuid.UUID
    email: str
    # Extra users this test created, removed on teardown.
    extra_users: list[uuid.UUID] = field(default_factory=list)


def run_db[T](awaitable: Awaitable[T]) -> T:
    async def runner() -> T:
        get_engine.cache_clear()
        try:
            return await awaitable
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    return asyncio.run(runner())


@pytest.fixture(autouse=True)
def _fresh_settings() -> Iterator[None]:
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def use_environment(monkeypatch: pytest.MonkeyPatch, environment: str) -> None:
    monkeypatch.setenv("ETCHBI_ENVIRONMENT", environment)
    monkeypatch.setenv("ETCHBI_SESSION_SECRET", "test-session-secret")
    monkeypatch.setenv("KMS_MASTER_KEY", "f" * 64)
    monkeypatch.delenv("ETCHBI_COOKIE_SECURE", raising=False)
    get_settings.cache_clear()


@pytest.fixture
def install(monkeypatch: pytest.MonkeyPatch) -> Iterator[Install]:
    """A fresh bootstrap user and workspace, pointed at by ETCHBI_BOOTSTRAP_*.

    The shared test database holds human users from other tests, and setup asks whether
    any usable admin exists. So every other user's password hash is switched to an
    unverifiable value for the test, and restored afterwards.
    """
    ids = Install(
        user_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        email=f"bootstrap-{uuid.uuid4().hex[:10]}@example.com",
    )
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_USER_ID", str(ids.user_id))
    monkeypatch.setenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", str(ids.workspace_id))
    snapshot = run_db(_switch_off_other_sign_ins())
    run_db(_seed_bootstrap_rows(ids))
    try:
        yield ids
    finally:
        run_db(_remove_rows(ids))
        run_db(_restore_sign_ins(snapshot))


async def _switch_off_other_sign_ins() -> list[tuple[uuid.UUID, str]]:
    """Give every other user the public default hash, which cannot sign in outside dev.

    Any other hash, even an unverifiable one, counts as a usable login.
    """
    async with metadata_session() as session:
        rows = (
            await session.execute(
                text(
                    "SELECT id, hashed_password FROM users"
                    " WHERE hashed_password <> :default"
                ),
                {"default": BOOTSTRAP_PASSWORD_HASH},
            )
        ).all()
        await session.execute(
            text(
                "UPDATE users SET hashed_password = :default"
                " WHERE hashed_password <> :default"
            ),
            {"default": BOOTSTRAP_PASSWORD_HASH},
        )
        await session.commit()
    return [(row.id, row.hashed_password) for row in rows]


async def _restore_sign_ins(snapshot: list[tuple[uuid.UUID, str]]) -> None:
    async with metadata_session() as session:
        for user_id, hashed_password in snapshot:
            await session.execute(
                text("UPDATE users SET hashed_password = :hash WHERE id = :id"),
                {"hash": hashed_password, "id": user_id},
            )
        await session.commit()


async def _seed_bootstrap_rows(ids: Install) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO workspaces (id, name, slug, tagging)"
                " VALUES (:id, 'Bootstrap Workspace', 'bootstrap', 'internal')"
            ),
            {"id": ids.workspace_id},
        )
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Bootstrap Admin', :hash)"
            ),
            {"id": ids.user_id, "email": ids.email, "hash": BOOTSTRAP_PASSWORD_HASH},
        )
        await session.execute(
            text(
                "INSERT INTO workspace_members (workspace_id, user_id, role)"
                " VALUES (:workspace_id, :user_id, 'admin')"
            ),
            {"workspace_id": ids.workspace_id, "user_id": ids.user_id},
        )
        await session.commit()


async def _remove_rows(ids: Install) -> None:
    user_ids = [ids.user_id, *ids.extra_users]
    async with metadata_session() as session:
        for user_id in user_ids:
            await session.execute(
                text("DELETE FROM workspace_members WHERE user_id = :id"),
                {"id": user_id},
            )
        await session.execute(
            text("DELETE FROM workspace_members WHERE workspace_id = :id"),
            {"id": ids.workspace_id},
        )
        for user_id in user_ids:
            await session.execute(
                text("DELETE FROM users WHERE id = :id"), {"id": user_id}
            )
        await session.execute(
            text("DELETE FROM workspaces WHERE id = :id"), {"id": ids.workspace_id}
        )
        await session.commit()


async def _add_extra_user(
    ids: Install,
    *,
    email: str,
    hashed_password: str,
    member_of: uuid.UUID | None = None,
) -> uuid.UUID:
    user_id = uuid.uuid4()
    ids.extra_users.append(user_id)
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, :email, 'Other User', :hash)"
            ),
            {"id": user_id, "email": email, "hash": hashed_password},
        )
        if member_of is not None:
            await session.execute(
                text(
                    "INSERT INTO workspace_members (workspace_id, user_id, role)"
                    " VALUES (:workspace_id, :user_id, 'member')"
                ),
                {"workspace_id": member_of, "user_id": user_id},
            )
        await session.commit()
    return user_id


async def _user_row(user_id: uuid.UUID) -> dict[str, Any]:
    async with metadata_session() as session:
        row = (
            (
                await session.execute(
                    text(
                        "SELECT email, display_name, hashed_password FROM users"
                        " WHERE id = :id"
                    ),
                    {"id": user_id},
                )
            )
            .mappings()
            .one()
        )
    return dict(row)


async def _workspace_row(workspace_id: uuid.UUID) -> dict[str, Any]:
    async with metadata_session() as session:
        row = (
            (
                await session.execute(
                    text("SELECT name, slug FROM workspaces WHERE id = :id"),
                    {"id": workspace_id},
                )
            )
            .mappings()
            .one()
        )
    return dict(row)


async def _membership_role(user_id: uuid.UUID, workspace_id: uuid.UUID) -> str | None:
    async with metadata_session() as session:
        return (
            await session.execute(
                text(
                    "SELECT role FROM workspace_members"
                    " WHERE user_id = :user_id AND workspace_id = :workspace_id"
                ),
                {"user_id": user_id, "workspace_id": workspace_id},
            )
        ).scalar_one_or_none()


def _claim_body(email: str, **overrides: str) -> dict[str, str]:
    body = {
        "workspace_name": "EtchBI Labs",
        "display_name": "Ada Owner",
        "email": email,
        "password": NEW_PASSWORD,
    }
    body.update(overrides)
    return body


def _new_owner_email() -> str:
    return f"owner-{uuid.uuid4().hex[:10]}@example.com"


def test_setup_status_needs_setup_in_production_with_only_default_bootstrap(
    monkeypatch: pytest.MonkeyPatch,
    install: Install,
) -> None:
    use_environment(monkeypatch, "production")

    response = TestClient(create_app()).get("/api/setup/status")

    assert response.status_code == 200
    assert response.json() == {"needs_setup": True}


def test_setup_status_is_false_in_dev_with_default_bootstrap(
    monkeypatch: pytest.MonkeyPatch,
    install: Install,
) -> None:
    use_environment(monkeypatch, "dev")

    response = TestClient(create_app()).get("/api/setup/status")

    assert response.json() == {"needs_setup": False}


def test_model_check_identity_does_not_count_as_an_admin(
    monkeypatch: pytest.MonkeyPatch,
    install: Install,
) -> None:
    use_environment(monkeypatch, "production")
    unusable = hash_password(uuid.uuid4().hex)
    run_db(_insert_model_check_identity(install, unusable))

    response = TestClient(create_app()).get("/api/setup/status")

    assert response.json() == {"needs_setup": True}


async def _insert_model_check_identity(install: Install, hashed_password: str) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "INSERT INTO users (id, email, display_name, hashed_password)"
                " VALUES (:id, 'model-check@etchbi.invalid', 'Model check', :hash)"
                " ON CONFLICT (id) DO UPDATE"
                " SET hashed_password = EXCLUDED.hashed_password"
            ),
            {"id": MODEL_CHECK_USER_ID, "hash": hashed_password},
        )
        await session.execute(
            text(
                "INSERT INTO workspace_members (workspace_id, user_id, role)"
                " VALUES (:workspace_id, :user_id, 'member')"
            ),
            {"workspace_id": install.workspace_id, "user_id": MODEL_CHECK_USER_ID},
        )
        await session.commit()


def test_claim_updates_bootstrap_rows_and_session_is_accepted(
    monkeypatch: pytest.MonkeyPatch,
    install: Install,
) -> None:
    use_environment(monkeypatch, "production")
    owner_email = _new_owner_email()
    # The Secure cookie is only sent back over HTTPS, so the client speaks HTTPS.
    client = TestClient(create_app(), base_url="https://testserver")

    response = client.post(
        "/api/setup",
        json=_claim_body(
            f"  {owner_email.upper()} ",
            workspace_name="  EtchBI Labs  ",
            display_name="  Ada Owner ",
        ),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["user_id"] == str(install.user_id)
    assert body["workspace_id"] == str(install.workspace_id)
    assert body["workspace_name"] == "EtchBI Labs"
    assert body["user_email"] == owner_email
    assert body["role"] == "admin"
    assert "Secure" in response.headers["set-cookie"]

    session = client.get("/api/auth/session")
    assert session.status_code == 200
    assert session.json() == body

    user = run_db(_user_row(install.user_id))
    assert user["email"] == owner_email
    assert user["display_name"] == "Ada Owner"
    assert verify_password(NEW_PASSWORD, user["hashed_password"])
    workspace = run_db(_workspace_row(install.workspace_id))
    assert workspace == {"name": "EtchBI Labs", "slug": "etchbi-labs"}
    assert run_db(_membership_role(install.user_id, install.workspace_id)) == "admin"

    assert client.get("/api/setup/status").json() == {"needs_setup": False}


def test_second_claim_is_refused_with_409(
    monkeypatch: pytest.MonkeyPatch,
    install: Install,
) -> None:
    use_environment(monkeypatch, "production")
    first_email = _new_owner_email()
    first = TestClient(create_app()).post("/api/setup", json=_claim_body(first_email))
    assert first.status_code == 200

    second = TestClient(create_app()).post(
        "/api/setup", json=_claim_body(_new_owner_email())
    )

    assert second.status_code == 409
    assert second.json()["code"] == "InstallAlreadySetUp"
    assert run_db(_user_row(install.user_id))["email"] == first_email


def test_claim_is_refused_in_dev_where_setup_is_never_needed(
    monkeypatch: pytest.MonkeyPatch,
    install: Install,
) -> None:
    use_environment(monkeypatch, "dev")

    response = TestClient(create_app()).post(
        "/api/setup", json=_claim_body(_new_owner_email())
    )

    assert response.status_code == 409
    assert run_db(_user_row(install.user_id))["email"] == install.email


@pytest.mark.parametrize(
    "overrides",
    [
        {"password": "eleven-char"},
        {"email": "not-an-email"},
        {"workspace_name": "   "},
        {"display_name": "x" * 101},
    ],
)
def test_invalid_claim_is_422_and_changes_nothing(
    monkeypatch: pytest.MonkeyPatch,
    install: Install,
    overrides: dict[str, str],
) -> None:
    use_environment(monkeypatch, "production")
    client = TestClient(create_app())

    body = _claim_body(_new_owner_email())
    body.update(overrides)

    response = client.post("/api/setup", json=body)

    assert response.status_code == 422
    assert client.get("/api/setup/status").json() == {"needs_setup": True}
    assert run_db(_user_row(install.user_id))["email"] == install.email


def test_claim_refuses_an_email_owned_by_another_user(
    monkeypatch: pytest.MonkeyPatch,
    install: Install,
) -> None:
    use_environment(monkeypatch, "production")
    taken = _new_owner_email()
    run_db(
        _add_extra_user(
            install,
            email=taken,
            hashed_password=hash_password("someone-elses-password"),
        )
    )

    response = TestClient(create_app()).post("/api/setup", json=_claim_body(taken))

    assert response.status_code == 409
    assert response.json()["code"] == "SetupEmailAlreadyRegistered"
    assert run_db(_user_row(install.user_id))["email"] == install.email


def test_post_setup_hook_failure_is_logged_and_setup_still_succeeds(
    monkeypatch: pytest.MonkeyPatch,
    install: Install,
) -> None:
    use_environment(monkeypatch, "production")
    hook_calls: list[uuid.UUID] = []

    async def failing_hook(workspace_id: uuid.UUID) -> None:
        hook_calls.append(workspace_id)
        raise RuntimeError("sample data unavailable")

    monkeypatch.setattr("backend.api.routes.setup.provision_after_setup", failing_hook)
    client = TestClient(create_app(), base_url="https://testserver")

    response = client.post("/api/setup", json=_claim_body(_new_owner_email()))

    assert response.status_code == 200
    assert hook_calls == [install.workspace_id]
    assert client.get("/api/auth/session").status_code == 200


def test_default_bootstrap_password_is_refused_in_production(
    monkeypatch: pytest.MonkeyPatch,
    install: Install,
) -> None:
    use_environment(monkeypatch, "production")
    client = TestClient(create_app())

    response = client.post(
        "/api/auth/login",
        json={"email": install.email, "password": PUBLIC_BOOTSTRAP_PASSWORD},
    )

    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid email or password"}
    assert "etchbi_session=" not in response.headers.get("set-cookie", "")


def test_default_bootstrap_password_signs_in_in_dev(
    monkeypatch: pytest.MonkeyPatch,
    install: Install,
) -> None:
    use_environment(monkeypatch, "dev")

    response = TestClient(create_app()).post(
        "/api/auth/login",
        json={"email": install.email, "password": PUBLIC_BOOTSTRAP_PASSWORD},
    )

    assert response.status_code == 200
    assert response.json()["user_id"] == str(install.user_id)


def test_claimed_admin_signs_in_with_the_new_password(
    monkeypatch: pytest.MonkeyPatch,
    install: Install,
) -> None:
    use_environment(monkeypatch, "production")
    owner_email = _new_owner_email()
    claim = TestClient(create_app()).post("/api/setup", json=_claim_body(owner_email))
    assert claim.status_code == 200
    client = TestClient(create_app())

    wrong = client.post(
        "/api/auth/login",
        json={"email": owner_email, "password": "not-the-password-x"},
    )
    right = client.post(
        "/api/auth/login",
        json={"email": owner_email, "password": NEW_PASSWORD},
    )

    assert wrong.status_code == 401
    assert right.status_code == 200
    assert right.json()["user_id"] == str(install.user_id)
    assert right.json()["role"] == "admin"


def test_cookie_secure_follows_the_cookie_setting_not_the_environment(
    monkeypatch: pytest.MonkeyPatch,
    install: Install,
) -> None:
    use_environment(monkeypatch, "production")
    monkeypatch.setenv("ETCHBI_COOKIE_SECURE", "false")
    get_settings.cache_clear()
    client = TestClient(create_app(), base_url="http://localhost")

    response = client.post("/api/setup", json=_claim_body(_new_owner_email()))

    assert response.status_code == 200
    assert "Secure" not in response.headers["set-cookie"]
    assert client.get("/api/auth/session").status_code == 200


def test_claim_on_migrated_default_rows_updates_them_in_place(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The real fresh-install path: the ids the migration seeds, no overrides."""
    monkeypatch.delenv("ETCHBI_BOOTSTRAP_USER_ID", raising=False)
    monkeypatch.delenv("ETCHBI_BOOTSTRAP_WORKSPACE_ID", raising=False)
    use_environment(monkeypatch, "production")
    before_user = run_db(_user_row(BOOTSTRAP_USER_ID))
    before_workspace = run_db(_workspace_row(BOOTSTRAP_WORKSPACE_ID))
    before_role = run_db(_membership_role(BOOTSTRAP_USER_ID, BOOTSTRAP_WORKSPACE_ID))
    snapshot = run_db(_switch_off_other_sign_ins())
    owner_email = _new_owner_email()
    try:
        client = TestClient(create_app(), base_url="https://testserver")
        response = client.post("/api/setup", json=_claim_body(owner_email))

        assert response.status_code == 200
        assert response.json()["user_id"] == str(BOOTSTRAP_USER_ID)
        assert response.json()["workspace_id"] == str(BOOTSTRAP_WORKSPACE_ID)
        assert run_db(_user_row(BOOTSTRAP_USER_ID))["email"] == owner_email
    finally:
        run_db(
            _restore_default_rows(
                BOOTSTRAP_USER_ID,
                BOOTSTRAP_WORKSPACE_ID,
                before_user,
                before_workspace,
                before_role,
            )
        )
        run_db(_restore_sign_ins(snapshot))


async def _restore_default_rows(
    user_id: uuid.UUID,
    workspace_id: uuid.UUID,
    user: dict[str, Any],
    workspace: dict[str, Any],
    role: str | None,
) -> None:
    async with metadata_session() as session:
        await session.execute(
            text(
                "UPDATE users SET email = :email, display_name = :display_name,"
                " hashed_password = :hashed_password WHERE id = :id"
            ),
            {"id": user_id, **user},
        )
        await session.execute(
            text("UPDATE workspaces SET name = :name, slug = :slug WHERE id = :id"),
            {"id": workspace_id, **workspace},
        )
        if role is not None:
            await session.execute(
                text(
                    "UPDATE workspace_members SET role = :role"
                    " WHERE user_id = :user_id AND workspace_id = :workspace_id"
                ),
                {"role": role, "user_id": user_id, "workspace_id": workspace_id},
            )
        await session.commit()


def test_bootstrap_password_hash_matches_the_migration_that_seeds_it() -> None:
    spec = importlib.util.spec_from_file_location("migration_0012", MIGRATION_0012)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    assert migration.BOOTSTRAP_PASSWORD_HASH == BOOTSTRAP_PASSWORD_HASH
