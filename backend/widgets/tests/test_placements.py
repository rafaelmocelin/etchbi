"""`[[visual:<id>]]` placements in an answer's markdown."""

from __future__ import annotations

from backend.widgets.placements import placed_ids, split_placements, strip_placements

MARKDOWN = (
    "Revenue rose 8%.\n\n"
    "[[visual:answer]]\n\n"
    "Europe drove it.\n"
    "  [[visual:by-site]]  \n"
    "That is the pattern."
)


def test_the_markdown_splits_into_text_and_visuals_in_order() -> None:
    assert split_placements(MARKDOWN) == [
        ("md", "Revenue rose 8%."),
        ("visual", "answer"),
        ("md", "Europe drove it."),
        ("visual", "by-site"),
        ("md", "That is the pattern."),
    ]


def test_a_marker_inside_a_line_of_text_is_not_a_placement() -> None:
    markdown = "See [[visual:answer]] for the chart.\n\n[[visual:answer]]"

    assert split_placements(markdown) == [
        ("md", "See [[visual:answer]] for the chart."),
        ("visual", "answer"),
    ]
    assert placed_ids(markdown) == ["answer"]


def test_placed_ids_keep_order_and_duplicates() -> None:
    markdown = "[[visual:a]]\n\ntext\n\n[[visual:b]]\n\n[[visual:a]]"

    assert placed_ids(markdown) == ["a", "b", "a"]


def test_stripping_removes_the_markers_and_collapses_the_blank_lines() -> None:
    assert strip_placements(MARKDOWN) == (
        "Revenue rose 8%.\n\nEurope drove it.\n\nThat is the pattern."
    )


def test_text_without_markers_is_unchanged_apart_from_trimming() -> None:
    assert split_placements("  Just text.  ") == [("md", "Just text.")]
    assert placed_ids("Just text.") == []
    assert strip_placements("  Just text.  ") == "Just text."
