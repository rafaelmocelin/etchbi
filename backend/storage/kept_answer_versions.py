"""A Kept Answer's recipe history — immutable, append-only.

A `kept_answer_versions` row is written once (by `create_pin` for version 1,
by `backend.storage.pins.revise_pin_recipe` for every later one) and never
updated after. Refresh rewrites the *cache* columns on `pins`
(`last_result_rows`, `last_result_version_id`, ...); it never touches a
version row, because `widget_spec` is not part of what a version means — see
`backend.kept_answers.recipe`.

`meaning_of_version` / `meaning_of_pin` are the two ways callers turn a stored
row into the pure `RecipeMeaning` that module compares. Kept here rather than
on `recipe.py` itself because they read storage dataclasses; `recipe.py` stays
free of any dependency on how a recipe is stored.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.schema import KeptAnswerVersion, kept_answer_versions_table
from backend.shared.db import metadata_session
from backend.shared.jsonable import json_safe

if TYPE_CHECKING:
    # Deferred to break a real import cycle: `backend.kept_answers` (package
    # `__init__.py`) transitively imports `backend.storage.pins`, which
    # imports this module at load time — so importing
    # `backend.kept_answers.recipe` here eagerly would try to re-enter
    # `backend.storage.pins` before it finishes defining `StoredPin`.
    # `meaning_of_version` / `meaning_of_pin` import the runtime name locally.
    from backend.kept_answers.recipe import RecipeMeaning
    from backend.storage.pins import StoredPin

__all__ = [
    "StoredKeptAnswerVersion",
    "create_version_in_session",
    "get_version",
    "get_version_in_session",
    "list_versions",
    "meaning_of_pin",
    "meaning_of_version",
]


@dataclass(frozen=True, slots=True)
class StoredKeptAnswerVersion:
    id: uuid.UUID
    workspace_id: uuid.UUID
    pin_id: uuid.UUID
    version: int
    sql: str
    statements: list[dict[str, object]] | None
    widget_spec: dict[str, object]
    semantic_layer_version: str | None
    widget_catalog_version: str
    skill_version: str
    time_reference_mode: str
    change_reason: str
    changed_fields: list[str]
    created_at: datetime
    created_by: uuid.UUID | None


async def list_versions(
    workspace_id: uuid.UUID, pin_id: uuid.UUID
) -> tuple[StoredKeptAnswerVersion, ...]:
    """Newest first."""
    async with metadata_session() as session:
        result = await session.execute(
            sa.select(KeptAnswerVersion)
            .where(
                kept_answer_versions_table.c.workspace_id == workspace_id,
                kept_answer_versions_table.c.pin_id == pin_id,
            )
            .order_by(kept_answer_versions_table.c.version.desc())
        )
        models = result.scalars().all()
    return tuple(_to_stored_version(model) for model in models)


async def get_version(
    workspace_id: uuid.UUID, version_id: uuid.UUID
) -> StoredKeptAnswerVersion | None:
    async with metadata_session() as session:
        result = await session.execute(
            sa.select(KeptAnswerVersion).where(
                kept_answer_versions_table.c.workspace_id == workspace_id,
                kept_answer_versions_table.c.id == version_id,
            )
        )
        model = result.scalar_one_or_none()
    if model is None:
        return None
    return _to_stored_version(model)


async def get_version_in_session(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    version_id: uuid.UUID,
) -> StoredKeptAnswerVersion | None:
    """Resolve a version without leaving the caller's transaction."""
    result = await session.execute(
        sa.select(KeptAnswerVersion).where(
            kept_answer_versions_table.c.workspace_id == workspace_id,
            kept_answer_versions_table.c.id == version_id,
        )
    )
    model = result.scalar_one_or_none()
    return _to_stored_version(model) if model is not None else None


async def create_version_in_session(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    pin_id: uuid.UUID,
    version: int,
    change_reason: str,
    changed_fields: Sequence[str],
    created_by: uuid.UUID | None,
    sql: str,
    statements: list[dict[str, object]] | None,
    widget_spec: dict[str, object],
    semantic_layer_version: str | None,
    widget_catalog_version: str,
    skill_version: str,
    time_reference_mode: str,
) -> uuid.UUID:
    """Flush a version row. Never commits — the caller owns the transaction."""
    model = KeptAnswerVersion(
        id=uuid.uuid4(),
        workspace_id=workspace_id,
        pin_id=pin_id,
        version=version,
        sql=sql,
        statements=json_safe(statements) if statements is not None else None,
        widget_spec=json_safe(widget_spec),
        semantic_layer_version=semantic_layer_version,
        widget_catalog_version=widget_catalog_version,
        skill_version=skill_version,
        time_reference_mode=time_reference_mode,
        change_reason=change_reason,
        changed_fields=json_safe(list(changed_fields)),
        created_by=created_by,
    )
    session.add(model)
    await session.flush()
    return model.id


def meaning_of_version(version: StoredKeptAnswerVersion) -> RecipeMeaning:
    from backend.kept_answers.recipe import meaning_from_fields

    return meaning_from_fields(
        sql=version.sql,
        statements=version.statements,
        semantic_layer_version=version.semantic_layer_version,
    )


def meaning_of_pin(pin: StoredPin) -> RecipeMeaning:
    from backend.kept_answers.recipe import meaning_from_fields

    return meaning_from_fields(
        sql=pin.sql,
        statements=pin.statements,
        semantic_layer_version=pin.semantic_layer_version,
    )


def _to_stored_version(model: KeptAnswerVersion) -> StoredKeptAnswerVersion:
    return StoredKeptAnswerVersion(
        id=model.id,
        workspace_id=model.workspace_id,
        pin_id=model.pin_id,
        version=int(model.version),
        sql=model.sql,
        statements=(
            [dict(statement) for statement in model.statements]
            if model.statements is not None
            else None
        ),
        widget_spec=dict(model.widget_spec),
        semantic_layer_version=model.semantic_layer_version,
        widget_catalog_version=model.widget_catalog_version,
        skill_version=model.skill_version,
        time_reference_mode=model.time_reference_mode,
        # Nullable in storage only because the backfill predates any
        # writer; every row this codebase writes names a reason.
        change_reason=model.change_reason or "created",
        changed_fields=list(model.changed_fields),
        created_at=model.created_at,
        created_by=model.created_by,
    )
