from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

SUPPORTED_SKILL_VERSIONS = {
    "answer": frozenset({1, 2, 3, 4, 5, 6}),
    "configurator": frozenset({1}),
}

LATEST_SKILL_VERSIONS = {
    role: max(versions) for role, versions in SUPPORTED_SKILL_VERSIONS.items()
}

ANSWER_INSTRUCTIONS_VERSIONS = tuple(
    f"answer-v{version}" for version in sorted(SUPPORTED_SKILL_VERSIONS["answer"])
)


@dataclass(frozen=True, slots=True)
class Skill:
    role: str
    version: int
    body: str


SKILLS_DIR = Path(__file__).resolve().parents[1] / "skills"


def load_skill(role: str, version: int) -> Skill:
    if role not in SUPPORTED_SKILL_VERSIONS:
        msg = f"Unknown skill role: {role!r}"
        raise FileNotFoundError(msg)

    if version not in SUPPORTED_SKILL_VERSIONS[role]:
        msg = f"Unknown skill version for role {role!r}: v{version}"
        raise FileNotFoundError(msg)

    skill_path = SKILLS_DIR / role / f"v{version}.md"
    if not skill_path.is_file():
        msg = f"Registered skill file is missing for role {role!r}: v{version}"
        raise FileNotFoundError(msg)

    return Skill(
        role=role,
        version=version,
        body=skill_path.read_text(encoding="utf-8").strip(),
    )


def load_latest_skill(role: str) -> Skill:
    try:
        version = LATEST_SKILL_VERSIONS[role]
    except KeyError as exc:
        msg = f"Unknown skill role: {role!r}"
        raise FileNotFoundError(msg) from exc

    return load_skill(role, version)
