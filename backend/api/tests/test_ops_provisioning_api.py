from __future__ import annotations

from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.shared.config import get_settings


def test_app_lifespan_provisions_ops_dataset_when_enabled(monkeypatch) -> None:
    import backend.api.app as app_module

    calls: list[str] = []

    async def stub_provision_operations_dataset() -> None:
        calls.append("called")

    monkeypatch.setenv("ETCHBI_PROVISION_OPS", "1")
    get_settings.cache_clear()
    monkeypatch.setattr(
        app_module,
        "provision_operations_dataset",
        stub_provision_operations_dataset,
    )

    try:
        with TestClient(create_app()):
            pass
    finally:
        get_settings.cache_clear()

    assert calls == ["called"]
