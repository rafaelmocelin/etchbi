"""The page a direct model's answer is judged in: its text and its HTML visual.

The direct model (`present-v1`) returns markdown plus one self-contained HTML
visual. Both are composed into one page that a throwaway browser page renders
for the blind review's screenshot. The visual is model-written code, so it runs
in a sandboxed iframe under a Content Security Policy that allows inline code
and cdnjs only: it can draw a chart, and it cannot reach the local app. The
review page itself only ever shows the screenshot.

An inline presentation run (`present-answer-v3`) returns several visuals and
places each in its markdown with `[[visual:<id>]]` on a line of its own. The
page then draws each one where it was placed, in its own sandboxed iframe that
grows to its content. A visual the text never placed is drawn at the end, and a
placement with no visual says so, so neither failure is hidden.

The page is deliberately plain (system font, no EtchBI chrome), so the model is
judged on its answer, not on our styling.

Pure: no I/O.
"""

from __future__ import annotations

import html
import json
import re

from backend.widgets.placements import split_placements

__all__ = [
    "CONTENT_HEIGHT_JS",
    "CONTENT_SECURITY_POLICY",
    "MARKED_URL",
    "compose_sol_page",
    "split_placements",
]

#: Inline code and cdnjs only. No connect-src, so `fetch` to anything fails.
CONTENT_SECURITY_POLICY = (
    "default-src 'none'; "
    "script-src 'unsafe-inline' https://cdnjs.cloudflare.com; "
    "style-src 'unsafe-inline'; "
    "img-src data:; "
    "font-src data:"
)

#: Pinned so every run renders the answer's markdown the same way.
MARKED_URL = "https://cdnjs.cloudflare.com/ajax/libs/marked/12.0.2/marked.min.js"

_CSP_META = (
    f'<meta http-equiv="Content-Security-Policy" '
    f'content="{html.escape(CONTENT_SECURITY_POLICY, quote=True)}">'
)
_HEAD_OPEN = re.compile(r"<head(?:\s[^>]*)?>", re.IGNORECASE)
_HTML_OPEN = re.compile(r"<html(?:\s[^>]*)?>", re.IGNORECASE)
_BODY_CLOSE = re.compile(r"</body\s*>", re.IGNORECASE)

#: How tall a visual's content is. Not `scrollHeight`, which is never less
#: than the frame itself, so a frame could never shrink to fit.
CONTENT_HEIGHT_JS = (
    "function(){var b=document.body;if(!b)return document.documentElement"
    ".scrollHeight;var m=0;for(var i=0;i<b.children.length;i++){var r=b"
    ".children[i].getBoundingClientRect();m=Math.max(m,r.bottom+window"
    ".scrollY)}var c=getComputedStyle(b);return Math.ceil(m+parseFloat("
    "c.marginBottom)+parseFloat(c.paddingBottom))}"
)

#: Inside each inline visual: report its height so the page can fit the frame.
_REPORT_HEIGHT = (
    f"<script>(function(){{var h={CONTENT_HEIGHT_JS};function s(){{"
    "parent.postMessage({etchbiVisualHeight:h()},'*')}"
    "new ResizeObserver(s).observe(document.body||document.documentElement);"
    "addEventListener('load',s);s()})();</script>"
)

_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
{csp}
<title>Answer</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
         color: #1a1a18; background: #ffffff; max-width: 860px;
         margin: 0 auto; padding: 24px; line-height: 1.5; }}
  #answer table {{ border-collapse: collapse; margin: 12px 0; }}
  #answer th, #answer td {{ border-bottom: 1px solid #e5e4df; padding: 4px 10px;
                            text-align: left; }}
  #visual {{ display: block; width: 100%; height: 600px; border: 0;
             margin-top: 16px; }}
  .no-visual {{ margin-top: 16px; color: #888780; font-size: 13px; }}
</style>
</head>
<body>
<div id="answer"></div>
{visual}
<script type="application/json" id="answer-markdown">{markdown}</script>
<script src="{marked}"></script>
<script>
  const source = JSON.parse(
    document.getElementById("answer-markdown").textContent
  );
  const target = document.getElementById("answer");
  if (window.marked) {{
    target.innerHTML = window.marked.parse(source);
  }} else {{
    target.textContent = source;
  }}
</script>
</body>
</html>
"""


_INLINE_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
{csp}
<title>Answer</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
         color: #1a1a18; background: #ffffff; max-width: 860px;
         margin: 0 auto; padding: 24px; line-height: 1.5; }}
  .md table {{ border-collapse: collapse; margin: 12px 0; }}
  .md th, .md td {{ border-bottom: 1px solid #e5e4df; padding: 4px 10px;
                    text-align: left; }}
  iframe.visual {{ display: block; width: 100%; height: 320px; border: 0;
                   margin: 4px 0 12px; }}
  .missing-visual {{ color: #888780; font-size: 13px; }}
</style>
</head>
<body>
<div id="answer">
{parts}
</div>
<script type="application/json" id="answer-markdown">{markdown}</script>
<script src="{marked}"></script>
<script>
  const sources = JSON.parse(
    document.getElementById("answer-markdown").textContent
  );
  document.querySelectorAll(".md").forEach((target) => {{
    const source = sources[Number(target.dataset.part)];
    if (window.marked) {{
      target.innerHTML = window.marked.parse(source);
    }} else {{
      target.textContent = source;
    }}
  }});
  window.addEventListener("message", (event) => {{
    const height = event.data && event.data.etchbiVisualHeight;
    if (typeof height !== "number") return;
    for (const frame of document.querySelectorAll("iframe.visual")) {{
      if (frame.contentWindow === event.source) {{
        frame.style.height = Math.min(height + 4, 1600) + "px";
      }}
    }}
  }});
</script>
</body>
</html>
"""


def compose_sol_page(
    answer_markdown: str | None,
    visual_html: str | None,
    visuals: list[dict[str, str]] | None = None,
) -> str:
    """One self-contained page: the answer's markdown, then its visual.

    With `visuals` (an inline run), each visual is drawn where the markdown
    places it instead.
    """
    if visuals is not None:
        return _compose_inline(answer_markdown or "", visuals)
    visual = (
        '<iframe id="visual" title="Visual" sandbox="allow-scripts" '
        f'srcdoc="{html.escape(_with_csp(visual_html), quote=True)}"></iframe>'
        if isinstance(visual_html, str) and visual_html.strip()
        else '<p class="no-visual">No visual returned.</p>'
    )
    return _PAGE.format(
        csp=_CSP_META,
        visual=visual,
        markdown=_script_safe_json(answer_markdown or ""),
        marked=MARKED_URL,
    )


def _compose_inline(markdown: str, visuals: list[dict[str, str]]) -> str:
    by_id = {visual["id"]: visual["html"] for visual in visuals}
    placed: set[str] = set()
    sources: list[str] = []
    html_parts: list[str] = []
    for kind, value in split_placements(markdown):
        if kind == "md":
            html_parts.append(f'<div class="md" data-part="{len(sources)}"></div>')
            sources.append(value)
        elif value in by_id and value not in placed:
            placed.add(value)
            html_parts.append(_inline_frame(value, by_id[value]))
        else:
            html_parts.append(
                f'<p class="missing-visual">No visual returned for '
                f"&ldquo;{html.escape(value)}&rdquo;.</p>"
            )
    for visual in visuals:
        if visual["id"] not in placed:
            placed.add(visual["id"])
            html_parts.append(_inline_frame(visual["id"], visual["html"]))
    return _INLINE_PAGE.format(
        csp=_CSP_META,
        parts="\n".join(html_parts),
        markdown=_script_safe_json(sources),
        marked=MARKED_URL,
    )


def _inline_frame(visual_id: str, document: str) -> str:
    srcdoc = _with_height_report(_with_csp(document))
    return (
        f'<iframe class="visual" data-visual-id="{html.escape(visual_id, quote=True)}" '
        f'title="Visual: {html.escape(visual_id, quote=True)}" sandbox="allow-scripts" '
        f'srcdoc="{html.escape(srcdoc, quote=True)}"></iframe>'
    )


def _with_height_report(document: str) -> str:
    closes = list(_BODY_CLOSE.finditer(document))
    if closes:
        close = closes[-1]
        return f"{document[: close.start()]}{_REPORT_HEIGHT}{document[close.start() :]}"
    return f"{document}{_REPORT_HEIGHT}"


def _with_csp(document: str) -> str:
    """The visual with the policy as the first thing in its `<head>`."""
    head = _HEAD_OPEN.search(document)
    if head is not None:
        return f"{document[: head.end()]}{_CSP_META}{document[head.end() :]}"
    opening = _HTML_OPEN.search(document)
    if opening is not None:
        cut = opening.end()
        return f"{document[:cut]}<head>{_CSP_META}</head>{document[cut:]}"
    return f"<head>{_CSP_META}</head>{document}"


def _script_safe_json(value: str | list[str]) -> str:
    """JSON that cannot close the `<script>` element it sits in."""
    return (
        json.dumps(value)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )
