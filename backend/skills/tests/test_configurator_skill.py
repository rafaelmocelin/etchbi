"""Behavioral tests for the configurator skill."""

from backend.models.skill_loader import load_skill


def test_named_metrics_are_optional_and_never_called_representative() -> None:
    body = load_skill("configurator", 1).body
    compact = " ".join(body.lower().split())

    assert "optional" in compact
    assert '"metrics": []' in body
    assert "must not block finalize" in compact
    assert "I'd keep Signups → FTD" in body
    assert "never invent a metric to satisfy a checklist" in compact
    assert "a representative ratio metric is checked" not in compact
    assert 'never ask the admin to pick a "representative metric"' in compact
    assert "do not re-ask a confirmed fact" in compact
