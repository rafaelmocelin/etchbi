"""Root pytest isolation for the hermetic suite.

``make test`` (and PR CI) must use a dedicated disposable metadata database,
never the development ``DATABASE_URL``, and must be incapable of loading a
repository ``.env`` or constructing a live provider client. The live gate sets
``ETCHBI_LIVE_SUITE=1`` before ``pytest -m live_opper`` so this file stays inert.
"""

from __future__ import annotations

import pytest

from backend.shared.hermetic import install_hermetic_isolation, is_live_suite


def pytest_configure(config: pytest.Config) -> None:
    if is_live_suite():
        # The flag alone can leak from a developer's shell. Only an explicit
        # live-only selection may bypass protection for destructive fixtures.
        selection = " ".join(config.option.markexpr.split())
        if selection not in {
            "live_opper",
            "live_bedrock",
            "live_opper or live_bedrock",
            "live_bedrock or live_opper",
        }:
            raise pytest.UsageError(
                "ETCHBI_LIVE_SUITE=1 requires explicit live-only selection "
                "(-m 'live_opper or live_bedrock'); use -k to narrow live tests. "
                "Unset ETCHBI_LIVE_SUITE for hermetic tests."
            )
        return
    install_hermetic_isolation()
    try:
        from backend.shared.config import get_settings
    except ImportError:
        return
    get_settings.cache_clear()
