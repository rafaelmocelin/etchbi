"""Absolute links from MCP tool results back to the web app.

Each shape is a route the frontend really serves (`frontend/src/lib/routePolicy.ts`:
`datasetPins` and `dashboardDetail`) plus the query parameter the page reads to open
one visual (`pin`, `answer` + `visual`, `view` + `tile`). A link carries no
credential: it opens as whoever is signed in to the web app, so the page applies that
member's own access.
"""

from urllib.parse import urlencode
from uuid import UUID


def _query(**params: object) -> str:
    return urlencode(
        {key: str(value) for key, value in params.items() if value is not None}
    )


def kept_answer_link(
    base_url: str,
    dataset_id: UUID | str,
    kind: str,
    item_id: UUID | str,
    visual_id: str | None = None,
) -> str:
    """Open a Kept Answer: `pin` is a single visual, `group` a complete Answer."""
    root = f"{base_url}/datasets/{dataset_id}/kept-answers"
    if kind == "pin":
        return f"{root}?{_query(pin=item_id)}"
    if kind == "group":
        return f"{root}?{_query(answer=item_id, visual=visual_id)}"
    raise ValueError("Unknown Kept Answer kind")


def report_link(
    base_url: str,
    dataset_id: UUID | str,
    report_id: UUID | str,
    tile_id: str | None = None,
) -> str:
    """Open the published view of a Report, optionally scrolled to one Report view."""
    root = f"{base_url}/datasets/{dataset_id}/reports/{report_id}"
    return f"{root}?{_query(view='published', tile=tile_id)}"
