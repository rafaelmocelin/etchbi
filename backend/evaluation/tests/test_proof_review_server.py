from __future__ import annotations

import http.client
import json
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from backend.evaluation.proof.review_server import ReviewState, make_server

PNG = b"\x89PNG\r\n\x1a\n-fake"


def _run_dir(tmp_path: Path) -> Path:
    run = tmp_path / "run"
    manifest = {
        "version": 1,
        "items": [
            {"id": "q01", "kind": "question", "question": "How did revenue do?"},
            {"id": "r01", "kind": "report", "question": "Build a report."},
        ],
    }
    (run / "captures" / "etchbi").mkdir(parents=True)
    (run / "captures" / "sol").mkdir(parents=True)
    (run / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    for item in ("q01", "r01"):
        (run / "captures" / "etchbi" / f"{item}.png").write_bytes(PNG + b"etchbi")
        (run / "captures" / "sol" / f"{item}.png").write_bytes(PNG + b"sol")
    (tmp_path / "secret.png").write_bytes(b"outside")
    return run


class Client:
    def __init__(self, port: int) -> None:
        self.port = port

    def request(
        self,
        method: str,
        path: str,
        body: Any = None,
        *,
        host: str | None = None,
        raw: bytes | None = None,
    ) -> tuple[int, bytes]:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {"Host": host or f"127.0.0.1:{self.port}"}
        data = raw
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        connection.request(method, path, body=data, headers=headers)
        response = connection.getresponse()
        payload = response.read()
        connection.close()
        return response.status, payload

    def json(self, method: str, path: str, body: Any = None) -> tuple[int, Any]:
        status, payload = self.request(method, path, body)
        return status, json.loads(payload)


@pytest.fixture
def served(tmp_path: Path) -> Iterator[tuple[Client, Path]]:
    run = _run_dir(tmp_path)
    server = make_server(ReviewState(run, seed=5), port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield Client(server.server_address[1]), run
    finally:
        server.shutdown()
        server.server_close()


def test_the_page_and_state_name_no_setup(served: tuple[Client, Path]) -> None:
    client, run = served
    status, page = client.request("GET", "/")
    assert status == 200 and b"Proof review" in page

    status, state = client.json("GET", "/api/state")
    assert status == 200
    text = json.dumps(state)
    assert "etchbi" not in text and "sol" not in text
    assert [item["id"] for item in state["items"]] == ["q01", "r01"]
    assert state["items"][1]["takeaway"] == "/img/r01/takeaway.png"
    assert (run / "pairs.json").is_file()


def test_images_map_through_the_saved_pairs(served: tuple[Client, Path]) -> None:
    client, run = served
    pairs = json.loads((run / "pairs.json").read_text(encoding="utf-8"))
    for label in ("A", "B"):
        status, body = client.request("GET", f"/img/q01/{label}.png")
        assert status == 200
        assert body.endswith(pairs["items"]["q01"][label].encode())
    status, body = client.request("GET", "/img/r01/takeaway.png")
    assert status == 200 and body.endswith(b"etchbi")


@pytest.mark.parametrize(
    "path",
    ["/img/../secret.png", "/img/q01/C.png", "/img/zz9/A.png", "/../secret.png"],
)
def test_nothing_outside_the_captures_is_served(
    served: tuple[Client, Path], path: str
) -> None:
    client, _run = served
    status, body = client.request("GET", path)
    assert status == 404
    assert b"outside" not in body


def test_a_non_local_host_is_refused(served: tuple[Client, Path]) -> None:
    client, _run = served
    status, _body = client.request("GET", "/api/state", host="evil.example")
    assert status == 403


def test_a_verdict_persists_and_unlocks_the_reveal(served: tuple[Client, Path]) -> None:
    client, run = served
    status, _ = client.json("GET", "/api/reveal/q01")
    assert status == 409

    status, saved = client.json(
        "POST", "/api/verdict", {"item": "q01", "verdict": "B", "reason": "Clearer."}
    )
    assert status == 200 and saved["verdict"] == "B"
    on_disk = json.loads((run / "verdicts.json").read_text(encoding="utf-8"))
    assert on_disk["q01"]["reason"] == "Clearer."

    status, order = client.json("GET", "/api/reveal/q01")
    assert status == 200 and set(order.values()) == {"etchbi", "sol"}

    status, checked = client.json(
        "POST", "/api/sol-check", {"item": "q01", "sol_visual_shows_numbers": True}
    )
    assert status == 200 and checked["sol_visual_shows_numbers"] is True


def test_bad_and_oversized_posts_are_refused(served: tuple[Client, Path]) -> None:
    client, run = served
    status, error = client.json("POST", "/api/verdict", {"item": "q01", "verdict": "Z"})
    assert status == 400 and "verdict" in error["error"]

    status, _ = client.request("POST", "/api/verdict", raw=b"x" * (17 * 1024))
    assert status == 413

    status, _ = client.request("POST", "/api/verdict", raw=b"[1, 2]")
    assert status == 400
    assert not (run / "verdicts.json").exists()


def test_a_takeaway_is_saved_for_a_report(served: tuple[Client, Path]) -> None:
    client, run = served
    status, saved = client.json(
        "POST",
        "/api/takeaway",
        {"item": "r01", "seconds": 7.5, "takeaway": "Aug was up.", "reader": "Me"},
    )
    assert status == 200 and saved["seconds"] == 7.5
    assert (run / "takeaways.json").is_file()


def test_a_restart_keeps_the_pairs_and_the_verdicts(tmp_path: Path) -> None:
    run = _run_dir(tmp_path)
    first = ReviewState(run, seed=5)
    first.save_verdict({"item": "q01", "verdict": "A", "reason": "Fine."})

    second = ReviewState(run, seed=999)
    assert second.pairs == first.pairs
    assert second.verdicts["q01"]["verdict"] == "A"
