"""
The internal model-check identity: a session for the system workspace, minted in
process.

The model check's EtchBI arm calls the chat API in process as this user. The session is
the same signed cookie a browser login receives, so the chat routes run their normal
membership, capability and dataset checks. No password is involved: the login is
unusable by design (setup.py).
"""

from __future__ import annotations

from backend.auth.session_context import resolve_session_context
from backend.auth.session_cookie import (
    SESSION_COOKIE_NAME,
    SessionData,
    encode_session_cookie,
)
from backend.evaluation.model_check.ids import (
    MODEL_CHECK_USER_ID,
    MODEL_CHECK_WORKSPACE_ID,
)
from backend.shared.config import get_settings


async def mint_model_check_session() -> tuple[str, str]:
    """
    ``(cookie name, cookie value)`` for the internal user in the system workspace.

    Resolves the pair first, so a model check run before `model-check setup` fails with
    the typed session error rather than producing a cookie the chat routes would reject.
    """
    await resolve_session_context(MODEL_CHECK_USER_ID, MODEL_CHECK_WORKSPACE_ID)
    value = encode_session_cookie(
        SessionData(
            user_id=MODEL_CHECK_USER_ID,
            workspace_id=MODEL_CHECK_WORKSPACE_ID,
        ),
        secret=get_settings().etchbi_session_secret,
    )
    return SESSION_COOKIE_NAME, value
