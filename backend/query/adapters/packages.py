"""Find reviewed adapter packages. Also runs in the dependency-free image stage."""

import re
from collections.abc import Iterator
from pathlib import Path


def packages(root: Path) -> Iterator[Path]:
    """Only direct packages with a declaration may contribute code or drivers."""
    for directory in sorted(root.iterdir()):
        manifest = directory / "engine.json"
        requirements = directory / "requirements.lock"
        if not manifest.exists() and not requirements.exists():
            continue
        entry = directory / "__init__.py"
        name = directory.name
        if (
            name == "file"
            or not re.fullmatch("[a-z][a-z0-9_]{0,31}", name)
            or directory.is_symlink()
            or entry.is_symlink()
            or not entry.is_file()
            or manifest.is_symlink()
            or not manifest.is_file()
            or requirements.is_symlink()
            or (requirements.exists() and not requirements.is_file())
        ):
            raise ValueError(f"Invalid database adapter package: {name}")
        yield directory


def driver_requirements(root: Path) -> str:
    """Combine all adapter locks so conflicting pins fail one dependency install."""
    locks = (directory / "requirements.lock" for directory in packages(root))
    return "\n".join(
        lock.read_text(encoding="utf-8") for lock in locks if lock.is_file()
    )


if __name__ == "__main__":
    print(driver_requirements(Path(__file__).resolve().parent), end="")
