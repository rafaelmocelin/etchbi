"""First-run setup: is the install claimed yet, and the claim itself.

Outside dev the migration-seeded bootstrap admin is still on its public default
password and cannot sign in, so an install needs setup until some user with a usable
login exists. The claim reuses the bootstrap user and workspace rows in place, so the
ids the migration seeded (and any ETCHBI_BOOTSTRAP_* overrides) keep meaning the same
thing.
"""

from __future__ import annotations

import re
import uuid

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from backend.auth.bootstrap import (
    BOOTSTRAP_PASSWORD_HASH,
    BOOTSTRAP_USER_ID,
    BOOTSTRAP_WORKSPACE_ID,
)
from backend.auth.passwords import hash_password
from backend.evaluation.model_check.ids import MODEL_CHECK_USER_ID
from backend.models.schema import (
    users_table,
    workspace_members_table,
    workspaces_table,
)
from backend.shared.config import get_settings
from backend.shared.db import metadata_session
from backend.shared.errors import InstallAlreadySetUp, SetupEmailAlreadyRegistered

#: Serialises concurrent claims. Distinct from the ops provisioning lock (120167),
#: the model-check setup lock (120168) and the sample dataset lock (220167).
SETUP_CLAIM_LOCK_KEY = 120169

_SLUG_FALLBACK = "workspace"
_SLUG_MAX_LENGTH = 64


async def needs_setup() -> bool:
    async with metadata_session() as session:
        return await _needs_setup(session)


async def _needs_setup(session: AsyncSession) -> bool:
    """Setup is needed until a user other than the model-check identity can sign in.

    Sign-in means a Workspace membership plus a hash that verifies, which is what login
    joins on. Outside dev, a user still holding the public default hash cannot sign in.
    Inside dev it counts as able, so dev installs never need setup.
    """
    query = (
        sa.select(users_table.c.id)
        .select_from(
            users_table.join(
                workspace_members_table,
                workspace_members_table.c.user_id == users_table.c.id,
            )
        )
        .where(users_table.c.id != MODEL_CHECK_USER_ID)
    )
    if not get_settings().etchbi_development_auth_enabled:
        query = query.where(users_table.c.hashed_password != BOOTSTRAP_PASSWORD_HASH)
    result = await session.execute(query.limit(1))
    return result.first() is None


async def claim_install(
    workspace_name: str,
    display_name: str,
    email: str,
    password: str,
) -> tuple[uuid.UUID, uuid.UUID]:
    """Claim the install for a new admin. Returns (user_id, workspace_id).

    One transaction under an advisory lock. Setup is re-checked inside the lock, so two
    concurrent claims cannot both succeed. Existing bootstrap rows are updated in place;
    missing ones are created with fresh ids. The admin is always an `admin` member.
    """
    settings = get_settings()
    bootstrap_user_id = settings.etchbi_bootstrap_user_id or BOOTSTRAP_USER_ID
    bootstrap_workspace_id = (
        settings.etchbi_bootstrap_workspace_id or BOOTSTRAP_WORKSPACE_ID
    )
    normalized_email = email.strip().lower()
    trimmed_name = workspace_name.strip()
    trimmed_display_name = display_name.strip()
    # The slow part (PBKDF2) runs before the lock is taken.
    hashed_password = hash_password(password)

    async with metadata_session() as session, session.begin():
        await session.execute(
            sa.text("SELECT pg_advisory_xact_lock(:lock_key)"),
            {"lock_key": SETUP_CLAIM_LOCK_KEY},
        )
        if not await _needs_setup(session):
            raise InstallAlreadySetUp("This install is already set up.")

        user_id = await _existing_id(session, users_table, bootstrap_user_id)
        if user_id is None:
            user_id = uuid.uuid4()
        workspace_id = await _existing_id(
            session, workspaces_table, bootstrap_workspace_id
        )
        if workspace_id is None:
            workspace_id = uuid.uuid4()

        email_owner = await session.execute(
            sa.select(users_table.c.id)
            .where(sa.func.lower(users_table.c.email) == normalized_email)
            .where(users_table.c.id != user_id)
            .limit(1)
        )
        if email_owner.first() is not None:
            raise SetupEmailAlreadyRegistered(
                "An account already uses that email address."
            )

        if await _existing_id(session, users_table, user_id) is not None:
            await session.execute(
                sa.update(users_table)
                .where(users_table.c.id == user_id)
                .values(
                    email=normalized_email,
                    display_name=trimmed_display_name,
                    hashed_password=hashed_password,
                )
            )
        else:
            await session.execute(
                sa.insert(users_table).values(
                    id=user_id,
                    email=normalized_email,
                    display_name=trimmed_display_name,
                    hashed_password=hashed_password,
                )
            )

        slug = await _unique_slug(session, trimmed_name, workspace_id)
        if await _existing_id(session, workspaces_table, workspace_id) is not None:
            await session.execute(
                sa.update(workspaces_table)
                .where(workspaces_table.c.id == workspace_id)
                .values(name=trimmed_name, slug=slug)
            )
        else:
            await session.execute(
                sa.insert(workspaces_table).values(
                    id=workspace_id,
                    name=trimmed_name,
                    slug=slug,
                    tagging="internal",
                )
            )

        membership = await session.execute(
            sa.select(workspace_members_table.c.user_id).where(
                workspace_members_table.c.workspace_id == workspace_id,
                workspace_members_table.c.user_id == user_id,
            )
        )
        if membership.first() is None:
            await session.execute(
                sa.insert(workspace_members_table).values(
                    workspace_id=workspace_id,
                    user_id=user_id,
                    role="admin",
                )
            )
        else:
            await session.execute(
                sa.update(workspace_members_table)
                .where(
                    workspace_members_table.c.workspace_id == workspace_id,
                    workspace_members_table.c.user_id == user_id,
                )
                .values(role="admin")
            )

    return user_id, workspace_id


async def provision_after_setup(workspace_id: uuid.UUID) -> None:
    """Hook run once after a successful claim: the new workspace's sample data.

    The route logs and swallows any failure here, so setup itself never depends on it.
    """
    from backend.storage.sample_daily_kpis import provision_sample_daily_kpis

    await provision_sample_daily_kpis(workspace_id)


async def _existing_id(
    session: AsyncSession,
    table: sa.Table,
    row_id: uuid.UUID,
) -> uuid.UUID | None:
    result = await session.execute(sa.select(table.c.id).where(table.c.id == row_id))
    found = result.scalar_one_or_none()
    return None if found is None else uuid.UUID(str(found))


async def _unique_slug(
    session: AsyncSession,
    workspace_name: str,
    workspace_id: uuid.UUID,
) -> str:
    base = _slugify(workspace_name)
    candidate = base
    suffix = 2
    while True:
        taken = await session.execute(
            sa.select(workspaces_table.c.id)
            .where(workspaces_table.c.slug == candidate)
            .where(workspaces_table.c.id != workspace_id)
            .limit(1)
        )
        if taken.first() is None:
            return candidate
        candidate = f"{base}-{suffix}"
        suffix += 1


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    slug = slug[:_SLUG_MAX_LENGTH].strip("-")
    return slug or _SLUG_FALLBACK
