"""Disposable synthetic data for cross-role UX acceptance tests."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import cast

import sqlalchemy as sa
from sqlalchemy.engine import make_url

from backend.auth.passwords import hash_password
from backend.models.schema import (
    connections_table,
    conversations_table,
    dashboards_table,
    dataset_members_table,
    datasets_table,
    pins_table,
    users_table,
    workspace_members_table,
    workspaces_table,
)
from backend.shared.config import get_settings
from backend.shared.db import metadata_session
from backend.storage.dashboard_sharing import create_share_link
from backend.storage.kept_answer_versions import create_version_in_session
from backend.storage.report_versions import publish_report

_SAFE_ENVIRONMENTS = frozenset({"dev", "development", "test"})
_SAFE_DATABASE_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "postgres"})
_PASSWORD = "ux-fixture-password"


async def create_ux_fixture() -> dict[str, object]:
    """Create one isolated role, access, share, and lifecycle test matrix."""
    _require_safe_environment()
    fixture_id = uuid.uuid4()
    primary_workspace_id = uuid.uuid4()
    secondary_workspace_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    member_id = uuid.uuid4()
    viewer_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    member_dataset_id = uuid.uuid4()
    viewer_dataset_id = uuid.uuid4()
    conversation_ids = _lifecycle_ids()
    pin_ids = _lifecycle_ids()
    dashboard_ids = _lifecycle_ids()
    prefix = f"ux-fixture-{fixture_id}"
    now = datetime.now(UTC)
    hashed_password = hash_password(_PASSWORD)

    users = {
        "admin": admin_id,
        "member": member_id,
        "viewer": viewer_id,
    }
    async with metadata_session() as session:
        await session.execute(
            sa.insert(workspaces_table),
            [
                {
                    "id": primary_workspace_id,
                    "name": "UX Fixture Primary",
                    "slug": f"{prefix}-primary",
                    "tagging": "internal",
                },
                {
                    "id": secondary_workspace_id,
                    "name": "UX Fixture Secondary",
                    "slug": f"{prefix}-secondary",
                    "tagging": "internal",
                },
            ],
        )
        await session.execute(
            sa.insert(users_table),
            [
                {
                    "id": user_id,
                    "email": f"{prefix}-{role}@etchbi.invalid",
                    "display_name": f"UX Fixture {role.title()}",
                    "hashed_password": hashed_password,
                }
                for role, user_id in users.items()
            ],
        )
        await session.execute(
            sa.insert(workspace_members_table),
            [
                {
                    "workspace_id": primary_workspace_id,
                    "user_id": admin_id,
                    "role": "admin",
                    "created_at": now,
                },
                {
                    "workspace_id": primary_workspace_id,
                    "user_id": member_id,
                    "role": "member",
                    "created_at": now,
                },
                {
                    "workspace_id": primary_workspace_id,
                    "user_id": viewer_id,
                    "role": "viewer",
                    "created_at": now,
                },
                {
                    "workspace_id": secondary_workspace_id,
                    "user_id": admin_id,
                    "role": "admin",
                    "created_at": now + timedelta(seconds=1),
                },
            ],
        )
        await session.execute(
            sa.insert(connections_table).values(
                id=connection_id,
                workspace_id=primary_workspace_id,
                name="UX Fixture Warehouse",
                host="fixture.invalid",
                port=5432,
                database_name="fixture",
                username="fixture_reader",
                password_ciphertext=b"fixture",
                password_nonce=b"fixture",
                password_key_version="fixture",
            )
        )
        await session.execute(
            sa.insert(datasets_table),
            [
                _dataset_values(
                    member_dataset_id,
                    primary_workspace_id,
                    connection_id,
                    "member_orders",
                ),
                _dataset_values(
                    viewer_dataset_id,
                    primary_workspace_id,
                    connection_id,
                    "viewer_inventory",
                ),
            ],
        )
        await session.execute(
            sa.insert(dataset_members_table),
            [
                {
                    "dataset_id": member_dataset_id,
                    "workspace_id": primary_workspace_id,
                    "user_id": member_id,
                    "can_view": True,
                    "can_chat": True,
                },
                {
                    "dataset_id": viewer_dataset_id,
                    "workspace_id": primary_workspace_id,
                    "user_id": viewer_id,
                    "can_view": True,
                    "can_chat": False,
                },
            ],
        )
        await session.execute(
            sa.insert(conversations_table),
            [
                _conversation_values(
                    conversation_ids["active"],
                    primary_workspace_id,
                    member_dataset_id,
                    "Active UX fixture conversation",
                ),
                _conversation_values(
                    conversation_ids["restored"],
                    primary_workspace_id,
                    member_dataset_id,
                    "Restored UX fixture conversation",
                ),
                _conversation_values(
                    conversation_ids["deleted"],
                    primary_workspace_id,
                    member_dataset_id,
                    "Deleted UX fixture conversation",
                    deleted_at=now,
                ),
            ],
        )
        await session.execute(
            sa.insert(pins_table),
            [
                _pin_values(
                    pin_ids[state],
                    primary_workspace_id,
                    member_dataset_id,
                    admin_id,
                    state,
                    deleted_at=now if state == "deleted" else None,
                )
                for state in ("active", "restored", "deleted")
            ],
        )
        for state in ("active", "restored", "deleted"):
            pin_id = pin_ids[state]
            values = _pin_values(
                pin_id,
                primary_workspace_id,
                member_dataset_id,
                admin_id,
                state,
                deleted_at=now if state == "deleted" else None,
            )
            version_id = await create_version_in_session(
                session,
                workspace_id=primary_workspace_id,
                pin_id=pin_id,
                version=1,
                change_reason="created",
                changed_fields=(),
                created_by=admin_id,
                sql=str(values["sql"]),
                statements=None,
                widget_spec=dict(cast(dict[str, object], values["widget_spec"])),
                semantic_layer_version=None,
                widget_catalog_version=str(values["widget_catalog_version"]),
                skill_version=str(values["skill_version"]),
                time_reference_mode=str(values["time_reference_mode"]),
            )
            await session.execute(
                sa.update(pins_table)
                .where(pins_table.c.id == pin_id)
                .values(current_version_id=version_id)
            )
        await session.execute(
            sa.insert(dashboards_table),
            [
                _dashboard_values(
                    dashboard_ids[state],
                    primary_workspace_id,
                    member_dataset_id,
                    admin_id,
                    state,
                    deleted_at=now if state == "deleted" else None,
                )
                for state in ("active", "restored", "deleted")
            ],
        )
        await session.commit()

    try:
        # Even a signed-in fixture user can follow only a published link.
        await publish_report(
            primary_workspace_id,
            dashboard_ids["active"],
            expected_dashboard_version=1,
            published_by=admin_id,
        )
        share = await create_share_link(
            primary_workspace_id,
            dashboard_ids["active"],
            created_by=admin_id,
            saved_view={"fixture": str(fixture_id)},
        )
    except Exception:
        await clear_ux_fixture(str(fixture_id))
        raise
    return {
        "fixture_id": str(fixture_id),
        "workspace_ids": {
            "primary": str(primary_workspace_id),
            "secondary": str(secondary_workspace_id),
        },
        "users": {
            role: {
                "id": str(user_id),
                "email": f"{prefix}-{role}@etchbi.invalid",
                "password": _PASSWORD,
            }
            for role, user_id in users.items()
        },
        "datasets": {
            "member_chat": str(member_dataset_id),
            "viewer_view": str(viewer_dataset_id),
        },
        "anonymous_share": {
            "dashboard_id": str(share.dashboard_id),
            "token": share.share_token,
        },
        "lifecycle": {
            "conversation": _stringify_ids(conversation_ids),
            "pin": _stringify_ids(pin_ids),
            "dashboard": _stringify_ids(dashboard_ids),
        },
    }


async def clear_ux_fixture(fixture_id: str) -> int:
    """Remove one fixture and all of its synthetic data by its opaque id."""
    _require_safe_environment()
    parsed_id = uuid.UUID(fixture_id)
    prefix = f"ux-fixture-{parsed_id}"
    async with metadata_session() as session:
        workspace_ids = list(
            (
                await session.execute(
                    sa.select(workspaces_table.c.id).where(
                        workspaces_table.c.slug.in_(
                            [f"{prefix}-primary", f"{prefix}-secondary"]
                        )
                    )
                )
            ).scalars()
        )
        if workspace_ids:
            await session.execute(
                sa.delete(workspaces_table).where(
                    workspaces_table.c.id.in_(workspace_ids)
                )
            )
        user_ids = list(
            (
                await session.execute(
                    sa.select(users_table.c.id).where(
                        users_table.c.email.in_(
                            [
                                f"{prefix}-admin@etchbi.invalid",
                                f"{prefix}-member@etchbi.invalid",
                                f"{prefix}-viewer@etchbi.invalid",
                            ]
                        )
                    )
                )
            ).scalars()
        )
        await session.execute(
            sa.delete(users_table).where(users_table.c.id.in_(user_ids))
        )
        await session.commit()
    return len(user_ids)


def _require_safe_environment() -> None:
    settings = get_settings()
    if not settings.etchbi_ux_fixture_mutations:
        raise RuntimeError(
            "UX fixture mutations require explicit opt-in: "
            "set ETCHBI_UX_FIXTURE_MUTATIONS=1."
        )

    environment = settings.etchbi_environment.lower()
    if environment not in _SAFE_ENVIRONMENTS:
        raise RuntimeError(
            "UX fixtures may only run in dev, development, or test environments."
        )

    database_host = make_url(settings.database_url).host
    if (
        database_host is None
        or database_host.rstrip(".").lower() not in _SAFE_DATABASE_HOSTS
    ):
        raise RuntimeError(
            "UX fixture mutations require a local/test database host "
            "(localhost, 127.0.0.1, ::1, or postgres)."
        )


def _lifecycle_ids() -> dict[str, uuid.UUID]:
    return {state: uuid.uuid4() for state in ("active", "restored", "deleted")}


def _dataset_values(
    dataset_id: uuid.UUID,
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    table_name: str,
) -> dict[str, object]:
    return {
        "id": dataset_id,
        "workspace_id": workspace_id,
        "connection_id": connection_id,
        "schema_name": "fixture",
        "table_name": table_name,
        "kind": "table",
        "semantic_layer": {},
        "profiling": {},
        "starter_questions": [],
        "configurator_state": "ready",
    }


def _conversation_values(
    conversation_id: uuid.UUID,
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    title: str,
    *,
    deleted_at: datetime | None = None,
) -> dict[str, object]:
    return {
        "id": conversation_id,
        "workspace_id": workspace_id,
        "dataset_id": dataset_id,
        "title": title,
        "soft_deleted_at": deleted_at,
    }


def _pin_values(
    pin_id: uuid.UUID,
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    created_by: uuid.UUID,
    state: str,
    *,
    deleted_at: datetime | None,
) -> dict[str, object]:
    return {
        "id": pin_id,
        "workspace_id": workspace_id,
        "dataset_id": dataset_id,
        "origin": "manual",
        "title": f"{state.title()} UX fixture pin",
        "original_question": "What is in the fixture?",
        "sql": "SELECT 1 AS fixture_value",
        "widget_spec": {},
        "widget_catalog_version": "fixture",
        "skill_version": "fixture",
        "time_reference_mode": "fixed",
        "created_by": created_by,
        "soft_deleted_at": deleted_at,
    }


def _dashboard_values(
    dashboard_id: uuid.UUID,
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    created_by: uuid.UUID,
    state: str,
    *,
    deleted_at: datetime | None,
) -> dict[str, object]:
    title = f"{state.title()} UX fixture dashboard"
    return {
        "id": dashboard_id,
        "workspace_id": workspace_id,
        "dataset_id": dataset_id,
        "title": title,
        "accepted_title": title if state == "active" else None,
        "visibility": "private",
        "layout": [],
        "created_by": created_by,
        "soft_deleted_at": deleted_at,
    }


def _stringify_ids(ids: dict[str, uuid.UUID]) -> dict[str, str]:
    return {state: str(entity_id) for state, entity_id in ids.items()}
