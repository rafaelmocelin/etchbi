from __future__ import annotations


def test_migrate_to_latest_upgrades_legacy_table_purpose_shape() -> None:
    from backend.semantic.migrations import migrate_to_latest

    migrated = migrate_to_latest(
        {
            "table_purpose": "Sales orders",
            "glossary": {"gross revenue": "Revenue before refunds."},
            "default_time_dimension": "ordered_at",
        }
    )

    assert migrated == {
        "version": 1,
        "table": {
            "purpose": "Sales orders",
        },
        "columns": [],
        "glossary": {"gross revenue": "Revenue before refunds."},
        "default_time_dimension": "ordered_at",
    }


def test_migrate_to_latest_accepts_explicit_legacy_version_zero() -> None:
    from backend.semantic.migrations import migrate_to_latest

    assert migrate_to_latest({"version": 0, "table_purpose": "Orders"}) == {
        "version": 1,
        "table": {"purpose": "Orders"},
        "columns": [],
        "glossary": {},
    }


def test_migrate_to_latest_leaves_v1_shape_unchanged() -> None:
    from backend.semantic.migrations import migrate_to_latest

    layer = {
        "version": 1,
        "table": {"purpose": "Sales orders"},
        "columns": [{"name": "status", "description": "Order lifecycle state."}],
        "glossary": {"net revenue": "Revenue after refunds."},
    }

    assert migrate_to_latest(layer) == layer


def test_migrate_to_latest_rejects_unknown_version() -> None:
    import pytest

    from backend.semantic.migrations import (
        SemanticLayerMigrationError,
        migrate_to_latest,
    )

    with pytest.raises(SemanticLayerMigrationError):
        migrate_to_latest({"version": 99, "table": {}})
