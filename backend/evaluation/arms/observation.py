from __future__ import annotations

from backend.widgets.placements import strip_placements


def asked_trailing_question(answer_text: str | None, designated_sql: list[str]) -> bool:
    # A placed visual's marker is not part of what the answer says.
    text = strip_placements(answer_text or "")
    return not designated_sql and bool(text and text.endswith("?"))


DEFAULT_INSTRUCTIONS_VERSION = "control-v1"


def arm_label(arm: str, instructions_version: str | None) -> str:
    """The arm's name in reports and resume keys.

    A direct-model run on the default instructions keeps the plain name (it is
    what every stored run used); any other instructions are named explicitly,
    so two control runs with different instructions never merge.
    """
    if instructions_version in (None, DEFAULT_INSTRUCTIONS_VERSION):
        return arm
    return f"{arm}[{instructions_version}]"
