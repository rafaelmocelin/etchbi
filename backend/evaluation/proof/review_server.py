"""The local blind-review server for a proof run (AV-1).

`serve` shows each proof item as two screenshots labelled A and B and records
the reviewer's verdict, the post-verdict check of the direct model's visual,
and the 10-second takeaway test for the reports. It listens on 127.0.0.1 only,
answers only to a local `Host`, serves nothing outside the run directory, and
shows images only: the direct model's HTML never runs here.

Files in the run directory:

- `pairs.json`: the seeded A/B order, written once and reused.
- `verdicts.json`, `takeaways.json`: written atomically after every save.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from backend.evaluation.proof.pairs import (
    VerdictError,
    apply_sol_check,
    apply_takeaway,
    apply_verdict,
    make_pairs,
)

__all__ = ["ReviewState", "load_or_make_pairs", "make_server", "serve"]

MAX_BODY = 16 * 1024
_PAGE = Path(__file__).with_name("review_page.html")
_IMAGE = re.compile(r"^/img/([A-Za-z0-9_-]+)/(A|B|takeaway)\.png$")
_REVEAL = re.compile(r"^/api/reveal/([A-Za-z0-9_-]+)$")
_LOCAL_HOSTS = {"127.0.0.1", "localhost"}


def read_json(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def write_json_atomic(path: Path, data: Any) -> None:
    """Write `data` so a crash never leaves half a file behind."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(data, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def load_or_make_pairs(
    run_dir: Path, item_ids: list[str], *, seed: int
) -> dict[str, Any]:
    """The run's A/B order: the saved one, or a new one saved now."""
    path = run_dir / "pairs.json"
    existing = read_json(path, None)
    if isinstance(existing, dict) and isinstance(existing.get("items"), dict):
        return existing
    pairs = make_pairs(item_ids, seed=seed)
    write_json_atomic(path, pairs)
    return pairs


class ReviewState:
    """The run's manifest, pairs, verdicts and takeaways, guarded by a lock."""

    def __init__(self, run_dir: Path, *, seed: int) -> None:
        self.run_dir = run_dir.resolve()
        manifest = read_json(self.run_dir / "manifest.json", None)
        if not isinstance(manifest, dict):
            raise FileNotFoundError(f"No manifest.json in {self.run_dir}.")
        self.items: list[dict[str, Any]] = list(manifest.get("items", []))
        self.pairs = load_or_make_pairs(
            self.run_dir, [item["id"] for item in self.items], seed=seed
        )
        self.verdicts: dict[str, Any] = read_json(self.run_dir / "verdicts.json", {})
        self.takeaways: dict[str, Any] = read_json(self.run_dir / "takeaways.json", {})
        self.lock = threading.Lock()

    @property
    def report_ids(self) -> list[str]:
        return [item["id"] for item in self.items if item.get("kind") == "report"]

    def public_state(self) -> dict[str, Any]:
        """Everything the page needs, with no setup names in it."""
        return {
            "items": [
                {
                    "id": item["id"],
                    "kind": item.get("kind"),
                    "question": item.get("question", ""),
                    "A": f"/img/{item['id']}/A.png",
                    "B": f"/img/{item['id']}/B.png",
                    "takeaway": (
                        f"/img/{item['id']}/takeaway.png"
                        if item.get("kind") == "report"
                        else None
                    ),
                }
                for item in self.items
                if item["id"] in self.pairs["items"]
            ],
            "verdicts": {
                item_id: {
                    "verdict": verdict["verdict"],
                    "reason": verdict["reason"],
                    "sol_visual_shows_numbers": verdict.get("sol_visual_shows_numbers"),
                }
                for item_id, verdict in self.verdicts.items()
            },
            "takeaways": self.takeaways,
        }

    def image_path(self, item_id: str, label: str) -> Path | None:
        order = self.pairs["items"].get(item_id)
        if order is None:
            return None
        setup = "etchbi" if label == "takeaway" else order[label]
        path = (self.run_dir / "captures" / setup / f"{item_id}.png").resolve()
        if self.run_dir not in path.parents or not path.is_file():
            return None
        return path

    def reveal(self, item_id: str) -> dict[str, str] | None:
        """The item's A/B order, once its verdict is saved."""
        if item_id not in self.verdicts:
            return None
        order: dict[str, str] = self.pairs["items"][item_id]
        return order

    def save_verdict(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            self.verdicts = apply_verdict(
                self.verdicts, payload, pairs=self.pairs, now=_now()
            )
            write_json_atomic(self.run_dir / "verdicts.json", self.verdicts)
            return dict(self.verdicts[payload["item"]])

    def save_sol_check(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            self.verdicts = apply_sol_check(self.verdicts, payload)
            write_json_atomic(self.run_dir / "verdicts.json", self.verdicts)
            return dict(self.verdicts[payload["item"]])

    def save_takeaway(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            self.takeaways = apply_takeaway(
                self.takeaways, payload, report_ids=self.report_ids, now=_now()
            )
            write_json_atomic(self.run_dir / "takeaways.json", self.takeaways)
            return dict(self.takeaways[payload["item"]])


def make_server(state: ReviewState, *, port: int) -> ThreadingHTTPServer:
    """A server on 127.0.0.1:`port` (0 picks a free port)."""

    class Handler(BaseHTTPRequestHandler):
        server_version = "EtchBIProofReview/1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _local(self) -> bool:
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
            return host in _LOCAL_HOSTS

        def _send(self, status: HTTPStatus, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: HTTPStatus, data: Any) -> None:
            self._send(status, json.dumps(data).encode(), "application/json")

        def do_GET(self) -> None:  # noqa: N802
            if not self._local():
                self._json(HTTPStatus.FORBIDDEN, {"error": "Local access only."})
                return
            path = self.path.split("?", 1)[0]
            if path == "/":
                self._send(
                    HTTPStatus.OK, _PAGE.read_bytes(), "text/html; charset=utf-8"
                )
                return
            if path == "/api/state":
                with state.lock:
                    self._json(HTTPStatus.OK, state.public_state())
                return
            image = _IMAGE.match(path)
            if image is not None:
                found = state.image_path(image.group(1), image.group(2))
                if found is None:
                    self._json(HTTPStatus.NOT_FOUND, {"error": "No capture."})
                else:
                    self._send(HTTPStatus.OK, found.read_bytes(), "image/png")
                return
            reveal = _REVEAL.match(path)
            if reveal is not None:
                with state.lock:
                    order = state.reveal(reveal.group(1))
                if order is None:
                    self._json(HTTPStatus.CONFLICT, {"error": "Save a verdict first."})
                else:
                    self._json(HTTPStatus.OK, order)
                return
            self._json(HTTPStatus.NOT_FOUND, {"error": "Not found."})

        def do_POST(self) -> None:  # noqa: N802
            if not self._local():
                self._json(HTTPStatus.FORBIDDEN, {"error": "Local access only."})
                return
            savers = {
                "/api/verdict": state.save_verdict,
                "/api/sol-check": state.save_sol_check,
                "/api/takeaway": state.save_takeaway,
            }
            saver = savers.get(self.path)
            if saver is None:
                self._json(HTTPStatus.NOT_FOUND, {"error": "Not found."})
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if length < 0 or length > MAX_BODY:
                self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "Too large."})
                return
            try:
                payload = json.loads(self.rfile.read(length) or b"{}")
                if not isinstance(payload, dict):
                    raise VerdictError("Send a JSON object.")
                saved = saver(payload)
            except (VerdictError, json.JSONDecodeError) as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            self._json(HTTPStatus.OK, saved)

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def serve(
    run_dir: Path, *, port: int, seed: int, announce: Callable[[str], None]
) -> None:
    """Serve the review until interrupted; `announce` gets the page's URL."""
    state = ReviewState(run_dir, seed=seed)
    server = make_server(state, port=port)
    announce(f"http://127.0.0.1:{server.server_address[1]}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")
