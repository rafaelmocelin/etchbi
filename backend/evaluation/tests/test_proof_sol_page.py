from __future__ import annotations

import html
import json
import re

from backend.evaluation.proof.sol_page import (
    CONTENT_SECURITY_POLICY,
    MARKED_URL,
    compose_sol_page,
    split_placements,
)

ESCAPED_POLICY = html.escape(CONTENT_SECURITY_POLICY, quote=True)


def _srcdoc(page: str) -> str:
    match = re.search(r'srcdoc="([^"]*)"', page)
    assert match is not None
    return html.unescape(match.group(1))


def _markdown_payload(page: str) -> str:
    match = re.search(
        r'<script type="application/json" id="answer-markdown">(.*?)</script>',
        page,
        re.DOTALL,
    )
    assert match is not None
    return match.group(1)


def test_the_page_and_the_visual_both_carry_the_policy() -> None:
    page = compose_sol_page(
        "Revenue was **$4.78M**.",
        "<html><head><title>x</title></head><body><canvas></canvas></body></html>",
    )

    assert f'content="{ESCAPED_POLICY}"' in page
    visual = _srcdoc(page)
    assert visual.startswith(
        '<html><head><meta http-equiv="Content-Security-Policy"'
    ), visual[:120]
    assert 'sandbox="allow-scripts"' in page
    assert "allow-same-origin" not in page


def test_the_policy_allows_cdnjs_and_inline_code_only() -> None:
    assert "default-src 'none'" in CONTENT_SECURITY_POLICY
    assert "connect-src" not in CONTENT_SECURITY_POLICY
    assert "https://cdnjs.cloudflare.com" in CONTENT_SECURITY_POLICY
    assert MARKED_URL.startswith("https://cdnjs.cloudflare.com/")


def test_markdown_cannot_close_its_script_element() -> None:
    markdown = "Hi </script><script>alert(1)</script> & done"
    page = compose_sol_page(markdown, None)

    payload = _markdown_payload(page)
    assert "</script>" not in payload
    assert json.loads(payload) == markdown


def test_a_visual_is_escaped_into_the_srcdoc_attribute() -> None:
    visual = '<body><p title="a">x</p></iframe><script>top.x=1</script></body>'
    page = compose_sol_page("Answer", visual)

    attribute = re.search(r'srcdoc="([^"]*)"', page)
    assert attribute is not None
    assert "</iframe>" not in attribute.group(1)
    assert _srcdoc(page).endswith(visual)


def test_a_visual_without_a_head_still_gets_the_policy() -> None:
    with_html = _srcdoc(compose_sol_page("A", "<html><body>x</body></html>"))
    assert with_html.startswith(
        '<html><head><meta http-equiv="Content-Security-Policy"'
    )

    bare = _srcdoc(compose_sol_page("A", "<div>x</div>"))
    assert bare.startswith('<head><meta http-equiv="Content-Security-Policy"')
    assert bare.endswith("<div>x</div>")


def test_no_visual_shows_a_note_and_no_frame() -> None:
    for missing in (None, "", "   "):
        page = compose_sol_page("Answer", missing)
        assert "No visual returned." in page
        assert "<iframe" not in page


def test_placements_split_the_text_where_the_visuals_go() -> None:
    markdown = (
        "Revenue rose.\n\n[[visual:trend]]\n\n"
        "CPA drove it. [[visual:inline]] stays text."
    )
    assert split_placements(markdown) == [
        ("md", "Revenue rose."),
        ("visual", "trend"),
        ("md", "CPA drove it. [[visual:inline]] stays text."),
    ]


def test_an_inline_page_draws_each_visual_where_the_text_places_it() -> None:
    page = compose_sol_page(
        "Revenue rose.\n\n[[visual:trend]]\n\nCPA drove it.\n\n[[visual:gone]]",
        None,
        [
            {"id": "split", "sql": "SELECT 2", "html": "<body><svg></svg></body>"},
            {
                "id": "trend",
                "sql": "SELECT 1",
                "html": "<body><canvas></canvas></body>",
            },
        ],
    )

    trend = page.index('data-visual-id="trend"')
    split = page.index('data-visual-id="split"')
    missing = page.index("No visual returned for &ldquo;gone&rdquo;")
    second_text = page.index('data-part="1"')
    assert page.index('data-part="0"') < trend < second_text < missing < split
    assert json.loads(_markdown_payload(page)) == ["Revenue rose.", "CPA drove it."]
    frames = [html.unescape(m) for m in re.findall(r'srcdoc="([^"]*)"', page)]
    assert len(frames) == 2
    for frame in frames:
        assert f'content="{ESCAPED_POLICY}"' in frame
        assert "etchbiVisualHeight" in frame
        assert frame.index("etchbiVisualHeight") < frame.index("</body>")
    assert 'sandbox="allow-scripts"' in page


def test_an_inline_answer_without_visuals_is_just_its_text() -> None:
    page = compose_sol_page("Revenue was **$100**.", None, [])

    assert "<iframe" not in page
    assert "No visual returned" not in page
    assert json.loads(_markdown_payload(page)) == ["Revenue was **$100**."]
