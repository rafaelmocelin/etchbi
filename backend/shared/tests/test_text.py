"""Pure copy helpers — the "never (s) in shipped copy" contract."""

from __future__ import annotations

from backend.shared.text import count_noun, plural


def test_plural_agrees_with_the_count() -> None:
    assert plural("tile", 1) == "tile"
    assert plural("tile", 0) == "tiles"
    assert plural("tile", 2) == "tiles"


def test_count_noun_pairs_the_number_with_the_agreeing_noun() -> None:
    assert count_noun(1, "control") == "1 control"
    assert count_noun(2, "control") == "2 controls"
    assert count_noun(0, "control") == "0 controls"


def test_counted_copy_never_emits_the_machine_plural() -> None:
    for count in range(0, 4):
        assert "(s)" not in count_noun(count, "tile")
        assert "(s)" not in plural("tile", count)
