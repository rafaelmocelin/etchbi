"""Verification -- an authorized human's assertion that a Kept Answer is right.

P8 (ANS-005): promoting a Kept Answer to Verified is a claim about the
Dataset's semantics, not a quality score the product computes for itself.
Nothing in this module ever sets ``verification_status`` to ``'verified'``
except `promote`, and `promote` never runs without an authorized human calling
it -- the capability check lives at the route (`Capability.EDIT_SEMANTIC_LAYER`,
the same authority that owns the semantic layer itself), not here.

The harder half of the job is staying right after the promotion: a Dataset's
semantic layer can move under a verified answer through more than one writer
(`update_semantic_layer`, the Configurator's finalisation, the drift job's
column patching), and a hook on any one of them can be forgotten by whoever
adds the next one. So the status a reader is shown is never the stored column
by itself -- `effective_verification_status` derives it fresh against the
Dataset's current semantic version on every read. `stored_pin.verification_status`
plus `mark_needs_reverification_for_dataset` exist only so a listing can filter
by a plain column without joining out to the Dataset on every row; nothing here
depends on that reconciliation having actually run.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

import sqlalchemy as sa

from backend.models.schema import Dataset, Pin, datasets_table, pins_table
from backend.query.dialect import Dialect
from backend.semantic.schema import normalize_semantic_layer
from backend.shared.db import metadata_session
from backend.shared.errors import PinNotFoundError
from backend.shared.jsonable import json_safe
from backend.storage.datasets import build_semantic_layer_etag
from backend.storage.datasets import get as get_dataset
from backend.storage.kept_answer_versions import (
    StoredKeptAnswerVersion,
    get_version,
    get_version_in_session,
)
from backend.storage.pins import StoredPin, get_pin, to_stored_pin

VERIFICATION_NONE = "none"
VERIFICATION_VERIFIED = "verified"
VERIFICATION_NEEDS_REVERIFICATION = "needs_reverification"

# `create_pin`/`revise_pin_recipe` guarantee every reachable Pin has a current
# version, so a review that cannot resolve one is reporting a broken invariant,
# not a normal outcome. `blocking_reasons` is what a reader acts on in that
# case; these placeholders are never persisted or otherwise trusted.
_NO_VERSION_SENTINEL = uuid.UUID(int=0)


class VerificationRefused(Exception):
    """The promotion or revocation could not proceed. ``message`` is shown verbatim."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True, slots=True)
class VerificationReview:
    """What a steward is shown before promoting. Deterministic; no model call."""

    pin_id: uuid.UUID
    version_id: uuid.UUID
    version: int
    question: str
    sql: str
    semantic_layer_version: str | None
    current_semantic_layer_version: str
    semantic_version_matches: bool
    accepted_paraphrases: tuple[str, ...]
    blocking_reasons: tuple[str, ...]


async def review_for_promotion(
    workspace_id: uuid.UUID, pin_id: uuid.UUID
) -> VerificationReview:
    """Everything a steward needs to decide, and why promotion would refuse.

    Loads the pin even when archived or soft-deleted, because those are
    reasons this review reports to the steward rather than a 404 the caller
    has to reverse-engineer.
    """
    pin = await get_pin(workspace_id, pin_id, include_deleted=True)
    if pin is None:
        raise PinNotFoundError("Pin not found.")

    current_semantic_layer_version = await _current_semantic_layer_version(
        workspace_id, pin.dataset_id
    )
    version = (
        await get_version(workspace_id, pin.current_version_id)
        if pin.current_version_id is not None
        else None
    )

    return _build_review(pin, version, current_semantic_layer_version)


def _build_review(
    pin: StoredPin,
    version: StoredKeptAnswerVersion | None,
    current_semantic_layer_version: str,
) -> VerificationReview:
    reasons: list[str] = []
    if version is None:
        reasons.append("no current version")
    if pin.archived_at is not None or pin.soft_deleted_at is not None:
        reasons.append("Kept Answer is archived or deleted")

    semantic_layer_version = (
        version.semantic_layer_version
        if version is not None
        else pin.semantic_layer_version
    )
    semantic_version_matches = semantic_layer_version == current_semantic_layer_version
    if not semantic_version_matches:
        reasons.append(
            "semantic layer version differs from the Dataset's current version"
        )

    return VerificationReview(
        pin_id=pin.id,
        version_id=version.id if version is not None else _NO_VERSION_SENTINEL,
        version=version.version if version is not None else 0,
        question=pin.original_question,
        sql=version.sql if version is not None else pin.sql,
        semantic_layer_version=semantic_layer_version,
        current_semantic_layer_version=current_semantic_layer_version,
        semantic_version_matches=semantic_version_matches,
        accepted_paraphrases=tuple(pin.accepted_paraphrases),
        blocking_reasons=tuple(reasons),
    )


async def promote(
    workspace_id: uuid.UUID,
    pin_id: uuid.UUID,
    *,
    user_id: uuid.UUID,
    accepted_paraphrases: Sequence[str],
) -> StoredPin:
    """The only code path that sets ``verification_status`` to ``'verified'``."""
    # Promotion and recipe revision both lock the Pin. The reviewed version and
    # the verification write therefore belong to one serialization point: a
    # concurrent revision is either wholly before this review or wholly after
    # it, never between review and write.
    async with metadata_session() as session:
        pin_row = await session.execute(
            sa.select(Pin)
            .where(
                pins_table.c.workspace_id == workspace_id,
                pins_table.c.id == pin_id,
            )
            .with_for_update()
        )
        pin_model = pin_row.scalar_one_or_none()
        if pin_model is None:
            raise PinNotFoundError("Pin not found.")
        pin = to_stored_pin(pin_model)

        version = (
            await get_version_in_session(session, workspace_id, pin.current_version_id)
            if pin.current_version_id is not None
            else None
        )
        dataset_row = await session.execute(
            sa.select(Dataset).where(
                datasets_table.c.workspace_id == workspace_id,
                datasets_table.c.id == pin.dataset_id,
            )
        )
        dataset = dataset_row.scalar_one_or_none()
        if dataset is None:
            raise PinNotFoundError("Dataset not found for pin.")
        current_semantic_layer_version = build_semantic_layer_etag(
            schema_version=dataset.schema_version,
            semantic_layer=normalize_semantic_layer(
                dataset.semantic_layer, dialect=Dialect.of(dataset)
            ),
        )
        review = _build_review(pin, version, current_semantic_layer_version)
        if review.blocking_reasons:
            raise VerificationRefused(
                "This Kept Answer cannot be verified: "
                + "; ".join(review.blocking_reasons)
                + "."
            )

        pin_model.verification_status = VERIFICATION_VERIFIED
        pin_model.verified_version_id = review.version_id
        pin_model.verified_at = datetime.now(UTC)
        pin_model.verified_by = user_id
        pin_model.verified_semantic_layer_version = (
            review.current_semantic_layer_version
        )
        pin_model.accepted_paraphrases = list(accepted_paraphrases)
        await session.commit()
        await session.refresh(pin_model)
        return to_stored_pin(pin_model)


async def revoke(
    workspace_id: uuid.UUID, pin_id: uuid.UUID, *, user_id: uuid.UUID
) -> StoredPin:
    """Return a Kept Answer to `'none'`. Always available -- undoing a wrong
    promotion must not itself require the answer to still pass review."""
    del user_id  # Nothing to stamp: revoking clears the record `promote` wrote.
    updated = await _write_verification(
        workspace_id,
        pin_id,
        verification_status=VERIFICATION_NONE,
        verified_version_id=None,
        verified_at=None,
        verified_by=None,
        verified_semantic_layer_version=None,
        accepted_paraphrases=None,
    )
    if updated is None:
        raise PinNotFoundError("Pin not found.")
    return updated


async def mark_needs_reverification_for_dataset(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    *,
    current_semantic_layer_version: str,
) -> int:
    """Reconcile the stored column so listings can filter without a join.

    Deterministic drift, not a decision: every verified Pin on this Dataset
    whose ``verified_semantic_layer_version`` no longer matches flips to
    ``needs_reverification``. Never the reverse -- nothing here ever writes
    ``'verified'``. Correctness of what a reader is *shown* never depends on
    this having run; see `effective_verification_status`.
    """
    async with metadata_session() as session:
        result = await session.execute(
            sa.update(pins_table)
            .where(
                pins_table.c.workspace_id == workspace_id,
                pins_table.c.dataset_id == dataset_id,
                pins_table.c.verification_status == VERIFICATION_VERIFIED,
                pins_table.c.verified_semantic_layer_version.is_not(None),
                pins_table.c.verified_semantic_layer_version
                != current_semantic_layer_version,
            )
            .values(verification_status=VERIFICATION_NEEDS_REVERIFICATION)
            .returning(pins_table.c.id)
        )
        updated_ids = result.scalars().all()
        await session.commit()
    return len(updated_ids)


def effective_verification_status(
    pin: StoredPin, *, current_semantic_layer_version: str
) -> str:
    """The status a reader is shown. Pure; the authority on ANS-005.

    Reads `pin.verification_status` and `pin.verified_semantic_layer_version`
    straight off the row -- no I/O, no dependency on
    `mark_needs_reverification_for_dataset` having ever run against this
    Dataset. A stored ``'verified'`` whose semantic version no longer matches
    the Dataset's current one is drift: the Dataset's meaning moved under a
    verified answer, so it reads as `needs_reverification` even though the
    column still says otherwise.
    """
    if pin.verification_status != VERIFICATION_VERIFIED:
        return pin.verification_status
    if (
        pin.verified_version_id is None
        or pin.verified_version_id != pin.current_version_id
    ):
        return VERIFICATION_NEEDS_REVERIFICATION
    if pin.verified_semantic_layer_version == current_semantic_layer_version:
        return VERIFICATION_VERIFIED
    return VERIFICATION_NEEDS_REVERIFICATION


async def _current_semantic_layer_version(
    workspace_id: uuid.UUID, dataset_id: uuid.UUID
) -> str:
    dataset = await get_dataset(workspace_id, dataset_id)
    if dataset is None:
        raise PinNotFoundError("Dataset not found for pin.")
    return build_semantic_layer_etag(
        schema_version=dataset.schema_version,
        semantic_layer=dataset.semantic_layer,
    )


async def _write_verification(
    workspace_id: uuid.UUID,
    pin_id: uuid.UUID,
    *,
    verification_status: str,
    verified_version_id: uuid.UUID | None,
    verified_at: datetime | None,
    verified_by: uuid.UUID | None,
    verified_semantic_layer_version: str | None,
    accepted_paraphrases: list[str] | None,
) -> StoredPin | None:
    """The only write path for the verification columns on `pins`.

    Not folded into `storage.pins.update_pin`: that module belongs to a
    parallel workstream on this milestone, and its one documented change is
    the `last_result_version_id` cascade -- not these columns. Writing
    directly against `pins_table` here matches how other narrow-concern
    modules already touch `pins` from outside `storage/pins.py` (for example
    `jobs/handlers/purge_soft_deletes.py`, `api/routes/admin.py`).
    """
    values: dict[str, object] = {
        "verification_status": verification_status,
        "verified_version_id": verified_version_id,
        "verified_at": verified_at,
        "verified_by": verified_by,
        "verified_semantic_layer_version": verified_semantic_layer_version,
    }
    if accepted_paraphrases is not None:
        values["accepted_paraphrases"] = json_safe(accepted_paraphrases)

    async with metadata_session() as session:
        result = await session.execute(
            sa.update(pins_table)
            .where(
                pins_table.c.workspace_id == workspace_id,
                pins_table.c.id == pin_id,
            )
            .values(**values)
            .returning(pins_table.c.id)
        )
        updated_id = result.scalar_one_or_none()
        await session.commit()

    if updated_id is None:
        return None
    return await get_pin(workspace_id, pin_id, include_deleted=True)
