"""UX-006 Slice A item 2 — the canonical capability contract.

`shared/capabilities.json` is the ONE authoritative statement of the capability
vocabulary and the role x capability matrix, in the same spirit as
`shared/sse-events.json`. The backend owns the policy; this test proves the
shared artifact still describes it exactly, and its frontend counterpart
(`frontend/src/lib/__tests__/capabilities.test.ts`) proves the TypeScript union
and every test fixture read the same artifact rather than a hand-kept copy.

A rename, addition, or removal on either side that is not carried into the
artifact fails here — which is what the UX-006 acceptance checklist means by
"no frontend role-name matrix can drift from backend capability policy".
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import cast

from backend.permissions.resolver import Capability, Role, has_capability


def shared_capabilities_path() -> Path:
    return Path(__file__).resolve().parents[3] / "shared" / "capabilities.json"


def load_shared_contract() -> dict[str, object]:
    return cast(dict[str, object], json.loads(shared_capabilities_path().read_text()))


def test_capability_enum_matches_shared_contract() -> None:
    contract = load_shared_contract()
    assert [capability.value for capability in Capability] == contract["capabilities"]


def test_role_matrix_matches_shared_contract() -> None:
    contract = load_shared_contract()
    roles = cast(dict[str, list[str]], contract["roles"])

    assert sorted(roles) == sorted(role.value for role in Role)

    for role in Role:
        granted = {
            capability.value
            for capability in Capability
            if has_capability(role, capability)
        }
        assert granted == set(roles[role.value]), role.value


def test_shared_contract_lists_each_role_in_canonical_capability_order() -> None:
    """Ordering is part of the contract so the artifact stays diff-stable and a
    frontend fixture can compare arrays without sorting first."""
    contract = load_shared_contract()
    capabilities = cast(list[str], contract["capabilities"])
    roles = cast(dict[str, list[str]], contract["roles"])

    for role_name, granted in roles.items():
        assert granted == [
            capability for capability in capabilities if capability in set(granted)
        ], role_name
