"""Every `*/tests` directory must be in `testpaths`, or CI never runs it.

`construction`, `dashboard_briefs`, `kept_answers`, `pin_refresh` and
`migrations` were all absent. Their suites passed when run by hand and were
never executed by `make test` or CI, which is how a stale assertion in
`pin_refresh` survived a green pipeline — and how three of the newest deep
modules shipped with coverage nobody was running.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]


def _declared_testpaths() -> set[str]:
    config = tomllib.loads((BACKEND / "pyproject.toml").read_text())
    paths = config["tool"]["pytest"]["ini_options"]["testpaths"]
    return {str(path).strip("/") for path in paths}


def _discovered_test_dirs() -> set[str]:
    found: set[str] = set()
    for candidate in BACKEND.glob("*/tests"):
        if not candidate.is_dir() or candidate.parts[-2].startswith("."):
            continue
        if not any(candidate.glob("test_*.py")):
            continue
        found.add(f"{candidate.parts[-2]}/tests")
    return found


def test_every_test_directory_is_collected() -> None:
    missing = _discovered_test_dirs() - _declared_testpaths()
    assert not missing, (
        "These test directories exist but are not in `testpaths`, so `make test` "
        f"and CI never run them: {sorted(missing)}. Add them to "
        "backend/pyproject.toml."
    )


def test_declared_testpaths_all_exist() -> None:
    """A path that no longer exists silently narrows the suite too."""
    stale = {
        path
        for path in _declared_testpaths()
        if not (BACKEND / path).is_dir()
    }
    assert not stale, (
        f"`testpaths` names directories that do not exist: {sorted(stale)}"
    )
