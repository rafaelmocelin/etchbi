"""UX-006 Slice D — the route x capability inventory.

`shared/route-capabilities.json` records, for every API endpoint that declares
`require_capability(...)`, the method + path template + capability it requires.
It is GENERATED from the live FastAPI app rather than hand-kept, and this test
regenerates and compares so it cannot drift: adding, moving, or re-gating an
endpoint fails here until the artifact is refreshed.

Its consumer is the frontend's development-time guard
(`frontend/src/lib/capabilityGuard.ts`), which flags any request the UI issues
for a capability the session says it does not hold — the
`ui_action_capability_mismatch` signal named in UX-006's rollout section. That
guard is a drift detector for NEW UI actions; the server remains the
authorization boundary in every environment.

Run `python -m backend.cli route-capabilities` to rewrite the artifact.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import cast

from backend.api.route_capabilities import collect_route_capabilities


def shared_route_capabilities_path() -> Path:
    return Path(__file__).resolve().parents[3] / "shared" / "route-capabilities.json"


def load_shared_inventory() -> list[dict[str, str]]:
    fixture = json.loads(shared_route_capabilities_path().read_text())
    return cast(list[dict[str, str]], fixture["routes"])


def test_route_inventory_matches_the_live_app() -> None:
    assert collect_route_capabilities() == load_shared_inventory()


def test_inventory_is_sorted_and_unique() -> None:
    """Stable ordering keeps the artifact diff-readable, and a duplicate
    (method, path) would make the frontend guard's lookup ambiguous."""
    routes = load_shared_inventory()
    keys = [(route["method"], route["path"]) for route in routes]
    assert keys == sorted(keys)
    assert len(keys) == len(set(keys))


def test_inventory_only_names_contract_capabilities() -> None:
    shared = Path(__file__).resolve().parents[3] / "shared"
    contract = json.loads((shared / "capabilities.json").read_text())
    known = set(contract["capabilities"])
    assert {route["capability"] for route in load_shared_inventory()} <= known


def test_inventory_covers_a_representative_endpoint_per_capability_family() -> None:
    """A generated artifact that silently collected nothing would still pass the
    comparison above (empty == empty). These spot checks make that impossible."""
    by_key = {
        (route["method"], route["path"]): route["capability"]
        for route in load_shared_inventory()
    }
    base = "/api/workspaces/{workspace_id}"
    assert by_key[("GET", f"{base}/connections")] == "view_connections"
    assert by_key[("POST", f"{base}/connections")] == "manage_connections"
    assert by_key[("GET", f"{base}/datasets")] == "view_dataset"
    assert by_key[("GET", f"{base}/admin/jobs")] == "view_operations"
