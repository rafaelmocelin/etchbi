from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Awaitable

import pytest
import sqlalchemy as sa
from click.testing import CliRunner
from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.cli import cli
from backend.models.schema import (
    conversations_table,
    dashboards_table,
    dataset_members_table,
    pins_table,
    workspace_members_table,
    workspaces_table,
)
from backend.shared.config import get_settings
from backend.shared.db import get_engine, metadata_session
from backend.ux_fixtures import create_ux_fixture


def run_db[T](awaitable: Awaitable[T]) -> T:
    async def runner() -> T:
        get_engine.cache_clear()
        try:
            return await awaitable
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    return asyncio.run(runner())


def test_ux_fixture_cli_seeds_disposable_role_access_share_and_lifecycle_matrix(
    monkeypatch,
) -> None:
    monkeypatch.setenv("ETCHBI_ENVIRONMENT", "test")
    monkeypatch.setenv("ETCHBI_UX_FIXTURE_MUTATIONS", "1")
    get_settings.cache_clear()
    result = CliRunner().invoke(cli, ["ux-fixture", "create"])

    assert result.exit_code == 0, result.output
    fixture = json.loads(result.output)
    assert fixture["fixture_id"]
    assert len(fixture["workspace_ids"]) == 2
    assert set(fixture["users"]) == {"admin", "member", "viewer"}
    assert set(fixture["datasets"]) == {"member_chat", "viewer_view"}

    primary_workspace_id = fixture["workspace_ids"]["primary"]
    lifecycle = fixture["lifecycle"]
    try:

        async def inspect_seed() -> tuple[set[str], set[tuple[str, bool, bool]], int]:
            async with metadata_session() as session:
                roles = set(
                    (
                        await session.execute(
                            sa.select(workspace_members_table.c.role).where(
                                workspace_members_table.c.workspace_id
                                == primary_workspace_id
                            )
                        )
                    ).scalars()
                )
                grant_rows = (
                    await session.execute(
                        sa.select(
                            dataset_members_table.c.user_id,
                            dataset_members_table.c.can_view,
                            dataset_members_table.c.can_chat,
                        ).where(
                            dataset_members_table.c.workspace_id == primary_workspace_id
                        )
                    )
                ).all()
                grants = {
                    (str(row[0]), bool(row[1]), bool(row[2])) for row in grant_rows
                }
                deleted_count = 0
                for table, deleted_id in (
                    (conversations_table, lifecycle["conversation"]["deleted"]),
                    (pins_table, lifecycle["pin"]["deleted"]),
                    (dashboards_table, lifecycle["dashboard"]["deleted"]),
                ):
                    deleted_count += int(
                        await session.scalar(
                            sa.select(sa.func.count())
                            .select_from(table)
                            .where(
                                table.c.id == deleted_id,
                                table.c.soft_deleted_at.is_not(None),
                            )
                        )
                        or 0
                    )
                return roles, grants, deleted_count

        roles, grants, deleted_count = run_db(inspect_seed())
        assert roles == {"admin", "member", "viewer"}
        assert {grant[1:] for grant in grants} == {(True, True), (True, False)}
        assert deleted_count == 3

        # A share link opens for a signed-in member only (ADR 0011, amended
        # 2026-10-01): anonymous is asked to sign in.
        share = fixture["anonymous_share"]
        share_url = (
            f"/api/workspaces/{primary_workspace_id}/dashboards/{share['dashboard_id']}"
        )
        response = TestClient(create_app()).get(
            share_url, params={"share_token": share["token"]}
        )
        assert response.status_code == 401

        client = TestClient(create_app())
        for actor in fixture["users"].values():
            login = client.post(
                "/api/auth/login",
                json={"email": actor["email"], "password": actor["password"]},
            )
            assert login.status_code == 200
            assert login.json()["workspace_id"] == primary_workspace_id
            member_response = client.get(
                share_url, params={"share_token": share["token"]}
            )
            assert member_response.status_code == 200
            publication = member_response.json()
            assert publication["published_version"] == 1
            assert publication["can_edit"] is False
            assert publication["can_manage_sharing"] is False

        admin_headers = {
            "x-user-id": fixture["users"]["admin"]["id"],
            "x-workspace-id": primary_workspace_id,
        }
        for entity_name, route_segment in (
            ("conversation", "conversations"),
            ("pin", "pins"),
            ("dashboard", "dashboards"),
        ):
            entity_id = lifecycle[entity_name]["active"]
            entity_path = (
                f"/api/workspaces/{primary_workspace_id}/{route_segment}/{entity_id}"
            )
            deleted = client.delete(entity_path, headers=admin_headers)
            assert deleted.status_code == 204

            # A fresh client models leaving/reloading before using Restore.
            restored = TestClient(create_app()).post(
                f"{entity_path}/restore",
                headers=admin_headers,
            )
            assert restored.status_code == 200
            assert restored.json()["soft_deleted_at"] is None
    finally:
        cleanup = CliRunner().invoke(
            cli,
            ["ux-fixture", "clear", fixture["fixture_id"]],
        )
        assert cleanup.exit_code == 0, cleanup.output
        remaining = run_db(_count_workspaces_with_fixture_slug(fixture["fixture_id"]))
        assert remaining == 0
        get_settings.cache_clear()


def test_ux_fixture_cli_refuses_non_disposable_environment(monkeypatch) -> None:
    monkeypatch.setenv("ETCHBI_ENVIRONMENT", "production")
    monkeypatch.setenv("ETCHBI_UX_FIXTURE_MUTATIONS", "1")
    monkeypatch.setenv("ETCHBI_SESSION_SECRET", "fixture-test-session-secret")
    monkeypatch.setenv("KMS_MASTER_KEY", "f" * 64)
    get_settings.cache_clear()

    try:
        result = CliRunner().invoke(cli, ["ux-fixture", "create"])

        assert result.exit_code != 0
        assert "only run in dev, development, or test" in str(result.exception)
    finally:
        get_settings.cache_clear()


@pytest.mark.parametrize(
    "command",
    [
        ["create"],
        ["clear", str(uuid.uuid4())],
    ],
)
def test_ux_fixture_cli_requires_explicit_mutation_opt_in(
    monkeypatch,
    command: list[str],
) -> None:
    monkeypatch.setenv("ETCHBI_ENVIRONMENT", "test")
    monkeypatch.delenv("ETCHBI_UX_FIXTURE_MUTATIONS", raising=False)
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+asyncpg://postgres:postgres@localhost:1/etchbi",
    )
    get_settings.cache_clear()

    try:
        result = CliRunner().invoke(cli, ["ux-fixture", *command])

        assert result.exit_code != 0
        assert "explicit opt-in" in str(result.exception)
    finally:
        get_settings.cache_clear()


@pytest.mark.parametrize(
    "command",
    [
        ["create"],
        ["clear", str(uuid.uuid4())],
    ],
)
def test_ux_fixture_cli_refuses_unsafe_database_host(
    monkeypatch,
    command: list[str],
) -> None:
    monkeypatch.setenv("ETCHBI_ENVIRONMENT", "test")
    monkeypatch.setenv("ETCHBI_UX_FIXTURE_MUTATIONS", "1")
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+asyncpg://postgres:postgres@production.example.invalid:5432/etchbi",
    )
    get_settings.cache_clear()

    try:
        result = CliRunner().invoke(cli, ["ux-fixture", *command])

        assert result.exit_code != 0
        assert "local/test database host" in str(result.exception)
    finally:
        get_settings.cache_clear()


def test_ux_fixture_creation_cleans_up_when_share_creation_fails(monkeypatch) -> None:
    monkeypatch.setenv("ETCHBI_ENVIRONMENT", "test")
    monkeypatch.setenv("ETCHBI_UX_FIXTURE_MUTATIONS", "1")
    get_settings.cache_clear()
    fixture_id = uuid.uuid4()
    original_uuid4 = uuid.uuid4
    is_first_id = True

    def next_uuid() -> uuid.UUID:
        nonlocal is_first_id
        if is_first_id:
            is_first_id = False
            return fixture_id
        return original_uuid4()

    async def fail_share_creation(*args, **kwargs):
        raise RuntimeError("synthetic share failure")

    monkeypatch.setattr("backend.ux_fixtures.uuid.uuid4", next_uuid)
    monkeypatch.setattr(
        "backend.ux_fixtures.create_share_link",
        fail_share_creation,
    )

    try:
        with pytest.raises(RuntimeError, match="synthetic share failure"):
            run_db(create_ux_fixture())

        assert run_db(_count_workspaces_with_fixture_slug(str(fixture_id))) == 0
    finally:
        get_settings.cache_clear()


async def _count_workspaces_with_fixture_slug(fixture_id: str) -> int:
    async with metadata_session() as session:
        return int(
            await session.scalar(
                sa.select(sa.func.count())
                .select_from(workspaces_table)
                .where(workspaces_table.c.slug.like(f"ux-fixture-{fixture_id}-%"))
            )
            or 0
        )
