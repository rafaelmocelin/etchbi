from __future__ import annotations

from collections.abc import Callable, Mapping
from copy import deepcopy
from types import MappingProxyType

LATEST_VERSION = 1
LEGACY_VERSION = 0


class SemanticLayerMigrationError(Exception):
    """Raised when a semantic layer cannot be migrated to the current schema."""


Migration = Callable[[dict[str, object]], dict[str, object]]


def _migrate_legacy_to_v1(layer: dict[str, object]) -> dict[str, object]:
    working = deepcopy(layer)
    working.pop("version", None)
    migrated: dict[str, object] = {
        "version": LATEST_VERSION,
        "table": {},
        "columns": [],
        "glossary": {},
    }

    table_purpose = working.pop("table_purpose", None)
    if isinstance(table_purpose, str) and table_purpose:
        migrated["table"] = {"purpose": table_purpose}

    glossary = working.pop("glossary", None)
    if isinstance(glossary, dict):
        migrated["glossary"] = glossary

    migrated.update(working)
    return migrated


def _migrate_v1_to_v1(layer: dict[str, object]) -> dict[str, object]:
    return deepcopy(layer)


_MIGRATIONS: Mapping[tuple[int, int], Migration] = MappingProxyType(
    {
        (LEGACY_VERSION, LATEST_VERSION): _migrate_legacy_to_v1,
        (LATEST_VERSION, LATEST_VERSION): _migrate_v1_to_v1,
    }
)


def migrate_to_latest(layer: dict[str, object]) -> dict[str, object]:
    version = _read_version(layer)
    migration = _MIGRATIONS.get((version, LATEST_VERSION))
    if migration is None:
        raise SemanticLayerMigrationError(
            f"Unsupported semantic layer version: {version}"
        )
    return migration(layer)


def _read_version(layer: dict[str, object]) -> int:
    version = layer.get("version", LEGACY_VERSION)
    if isinstance(version, bool) or not isinstance(version, int):
        raise SemanticLayerMigrationError(
            f"Unsupported semantic layer version: {version!r}"
        )
    return version
