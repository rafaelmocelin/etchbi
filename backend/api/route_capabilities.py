"""UX-006 Slice D — read the capability every API endpoint requires.

`require_capability(...)` captures its capability in a closure, and also
publishes it on the dependency callable (see
`backend/permissions/decorators.py`). This module walks the live FastAPI app and
collects that declaration per (method, path), producing the inventory written to
`shared/route-capabilities.json`.

Generated, never hand-kept: `backend/api/tests/test_route_capability_contract.py`
regenerates and compares on every run, and
`python -m backend.cli route-capabilities` rewrites the artifact.

Only the WORKSPACE-level capability is collected. Per-Dataset and per-Dashboard
grants (`require_dataset_access`, dashboard viewer grants) are entity decisions
the frontend cannot evaluate from a session alone, so they stay out — the
consumer is a presentation-drift detector, not a second authorization layer.
"""
from __future__ import annotations

from typing import Any

from fastapi.routing import APIRoute

from backend.api.app import create_app

__all__ = ["collect_route_capabilities"]

# HEAD/OPTIONS are added by Starlette for free and carry no separate contract.
_IGNORED_METHODS = frozenset({"HEAD", "OPTIONS"})


def _declared_capability(route: APIRoute) -> str | None:
    for dependency in route.dependant.dependencies:
        call: Any = dependency.call
        capability = getattr(call, "required_capability", None)
        if capability is not None:
            return str(capability.value)
    return None


def collect_route_capabilities() -> list[dict[str, str]]:
    """Every (method, path, capability) the app declares, sorted and unique."""
    app = create_app()
    collected: dict[tuple[str, str], str] = {}

    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        capability = _declared_capability(route)
        if capability is None:
            continue
        for method in route.methods or set():
            if method in _IGNORED_METHODS:
                continue
            collected[(method, route.path)] = capability

    return [
        {"method": method, "path": path, "capability": collected[(method, path)]}
        for method, path in sorted(collected)
    ]
