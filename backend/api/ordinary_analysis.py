"""HTTP seam for ANA-006 ordinary analysis.

Chat, dashboard authoring, Ask, repair, and quick-tile all start analysis of a
Dataset. Members are blocked on empty or blocked readiness; administrators may
continue in labeled test mode. The compiler reads bound test instructions so
every model call on that request is labeled, not only chat.
"""

from __future__ import annotations

import uuid

from fastapi import HTTPException, status

from backend.permissions.resolver import Capability, has_capability, resolve_role
from backend.query.dialect import Dialect
from backend.semantic.analysis_gate import (
    AnalysisReadinessDecision,
    bind_analysis_test_instructions,
    decide_ordinary_analysis,
)


async def ordinary_analysis_decision(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    semantic_layer: object,
    *,
    dialect: Dialect = Dialect.POSTGRESQL,
) -> AnalysisReadinessDecision:
    role = await resolve_role(workspace_id, user_id)
    is_admin = role is not None and has_capability(role, Capability.MANAGE_DATASETS)
    return decide_ordinary_analysis(semantic_layer, is_admin=is_admin, dialect=dialect)


def raise_if_ordinary_analysis_blocked(decision: AnalysisReadinessDecision) -> None:
    if decision.decision == "block":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=decision.message,
        )


async def require_ordinary_analysis(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    semantic_layer: object,
    *,
    dialect: Dialect = Dialect.POSTGRESQL,
) -> AnalysisReadinessDecision:
    decision = await ordinary_analysis_decision(
        workspace_id, user_id, semantic_layer, dialect=dialect
    )
    raise_if_ordinary_analysis_blocked(decision)
    bind_analysis_test_instructions(decision.role_instructions_suffix)
    return decision
