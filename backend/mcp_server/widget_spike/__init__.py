"""Opt-in presentation hooks for the synthetic MCP Apps experiment."""

from pathlib import Path

RESOURCE_URI = "ui://etchbi/single-number.html"
MIME_TYPE = "text/html;profile=mcp-app"
TOOL_META = {"ui": {"resourceUri": RESOURCE_URI}}


def read_resource() -> str:
    """Read the data-free HTML for the transport resource handler."""
    return Path(__file__).with_name("widget.html").read_text(encoding="utf-8")


def result_meta(widget_spec: dict, link: str) -> dict:
    """Call with one current, authorized visual and its normal authenticated link."""
    if widget_spec.get("widget") != "single_number":
        return {}
    return {"etchbi/visual": {"spec": widget_spec, "link": link}}
