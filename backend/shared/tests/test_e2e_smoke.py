from __future__ import annotations

import json
from contextlib import nullcontext
from dataclasses import dataclass
from typing import Any, Self

import httpx
import pytest
from infra.scripts import e2e_smoke


@dataclass(frozen=True, slots=True)
class ExpectedRequest:
    method: str
    url: str
    response: httpx.Response
    json_body: dict[str, object] | None = None
    headers: dict[str, str] | None = None


class ScriptedClient:
    def __init__(self, expected: list[ExpectedRequest]) -> None:
        self._expected = expected

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: object | None,
    ) -> None:
        del exc_type, exc, traceback

    def post(
        self,
        url: str,
        *,
        json: dict[str, object] | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        return self._take("POST", url, json=json, headers=headers)

    def get(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        return self._take("GET", url, json=None, headers=headers)

    def patch(
        self,
        url: str,
        *,
        json: dict[str, object] | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        return self._take("PATCH", url, json=json, headers=headers)

    def put(
        self,
        url: str,
        *,
        json: dict[str, object] | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        return self._take("PUT", url, json=json, headers=headers)

    def delete(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        return self._take("DELETE", url, json=None, headers=headers)

    def stream(
        self,
        method: str,
        url: str,
        *,
        json: dict[str, object] | None = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        return nullcontext(self._take(method, url, json=json, headers=headers))

    def assert_exhausted(self) -> None:
        assert self._expected == []

    def _take(
        self,
        method: str,
        url: str,
        *,
        json: dict[str, object] | None,
        headers: dict[str, str] | None,
    ) -> httpx.Response:
        assert self._expected, f"Unexpected request: {method} {url}"
        expected = self._expected.pop(0)
        assert (method, url) == (expected.method, expected.url)
        if expected.json_body is not None:
            assert json == expected.json_body
        if expected.headers is not None:
            assert headers is not None
            for key, value in expected.headers.items():
                assert headers.get(key) == value
        return expected.response


class ScriptedClientFactory:
    def __init__(self, expected: list[ExpectedRequest]) -> None:
        self._expected = expected
        self.client: ScriptedClient | None = None

    def __call__(
        self,
        *,
        timeout: float,
        headers: dict[str, str] | None = None,
    ) -> ScriptedClient:
        del timeout, headers
        self.client = ScriptedClient(self._expected)
        return self.client


def _json_response(
    status_code: int,
    body: dict[str, object] | list[dict[str, object]],
    *,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    return httpx.Response(status_code, json=body, headers=headers)


def _sse_response(events: list[tuple[str, dict[str, object]]]) -> httpx.Response:
    body = "".join(
        f"event: {event}\ndata: {json.dumps(payload)}\n\n" for event, payload in events
    )
    return httpx.Response(200, text=body)


def _common_headers() -> dict[str, str]:
    return {
        "x-workspace-id": e2e_smoke.BOOTSTRAP_WORKSPACE_ID,
        "x-user-id": e2e_smoke.BOOTSTRAP_USER_ID,
    }


def _common_env() -> dict[str, str]:
    return {
        "ETCHBI_SAMPLE_DB_HOST": "127.0.0.1",
        "ETCHBI_SAMPLE_DB_PORT": "5433",
        "ETCHBI_SAMPLE_DB_NAME": "sample",
    }


def _phase1_expectations(
    *,
    api_base: str,
    headers: dict[str, str],
) -> list[ExpectedRequest]:
    return [
        ExpectedRequest(
            method="POST",
            url=f"{api_base}/api/workspaces/{headers['x-workspace-id']}/connections",
            json_body={
                "name": "Sample Orders smoke123",
                "host": "127.0.0.1",
                "port": 5433,
                "database_name": "sample",
                "username": "etchbi_sample",
                "password": "sample",
            },
            response=_json_response(201, {"id": "connection-1"}),
        ),
        ExpectedRequest(
            method="POST",
            url=(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                "/connections/connection-1/list-tables"
            ),
            response=_json_response(
                200,
                [
                    {
                        "schema_name": "public",
                        "table_name": "orders",
                        "kind": "table",
                    }
                ],
            ),
        ),
        ExpectedRequest(
            method="POST",
            url=f"{api_base}/api/workspaces/{headers['x-workspace-id']}/datasets",
            json_body={
                "connection_id": "connection-1",
                "schema_name": "public",
                "table_name": "orders",
                "kind": "table",
            },
            response=_json_response(
                201,
                {
                    "id": "dataset-1",
                    "schema_version": "v1",
                },
            ),
        ),
        ExpectedRequest(
            method="POST",
            url=(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                "/datasets/dataset-1/configurator/start"
            ),
            response=_json_response(200, {"status": "started"}),
        ),
        ExpectedRequest(
            method="POST",
            url=(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                "/datasets/dataset-1/conversations"
            ),
            response=_json_response(201, {"id": "conversation-1"}),
        ),
        ExpectedRequest(
            method="POST",
            url=(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                "/conversations/conversation-1/messages"
            ),
            json_body={"content": "Give me a smoke-test summary for this dataset."},
            response=_sse_response(
                [("done", {"turn_id": "turn-1", "state": "complete"})]
            ),
        ),
        ExpectedRequest(
            method="GET",
            url=f"{api_base}/api/conversations/conversation-1/turns/turn-1/trace",
            response=_json_response(200, {"turn_id": "turn-1"}),
        ),
    ]


def _follow_up_expectations(
    *,
    api_base: str,
    headers: dict[str, str],
) -> list[ExpectedRequest]:
    return [
        ExpectedRequest(
            method="POST",
            url=(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                "/conversations/conversation-1/messages"
            ),
            json_body={"content": "Now give me one follow-up detail."},
            response=_sse_response(
                [("done", {"turn_id": "turn-2", "state": "complete"})]
            ),
        ),
        ExpectedRequest(
            method="GET",
            url=(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                "/datasets/dataset-1/conversations"
            ),
            response=_json_response(
                200,
                [
                    {
                        "id": "conversation-1",
                        "workspace_id": headers["x-workspace-id"],
                        "dataset_id": "dataset-1",
                        "title": "Give me a smoke-test summary for this dataset.",
                        "created_at": "2026-05-13T00:00:00Z",
                        "soft_deleted_at": None,
                    }
                ],
            ),
        ),
    ]


def _phase2_acceptance_expectations(
    *,
    api_base: str,
    headers: dict[str, str],
) -> list[ExpectedRequest]:
    return _follow_up_expectations(api_base=api_base, headers=headers) + [
        ExpectedRequest(
            method="GET",
            url=f"{api_base}/api/workspaces/{headers['x-workspace-id']}/datasets/dataset-1",
            response=_json_response(
                200,
                {
                    "id": "dataset-1",
                    "schema_version": "v1",
                    "semantic_layer": {
                        "version": 1,
                        "table": {},
                        "columns": [],
                        "glossary": {},
                    },
                },
                headers={"etag": '"v1:before-patch"'},
            ),
        ),
        ExpectedRequest(
            method="PATCH",
            url=(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                "/datasets/dataset-1/semantic-layer"
            ),
            json_body={
                "table": {
                    "purpose": "Smoke-test semantic layer update.",
                    "business_context": "Acceptance coverage for merge-patch editing.",
                },
                "glossary": {"gross revenue": "Revenue before refunds and credits."},
            },
            headers={"if-match": '"v1:before-patch"'},
            response=_json_response(
                200,
                {
                    "id": "dataset-1",
                    "schema_version": "v1",
                    "semantic_layer": {
                        "version": 1,
                        "table": {
                            "purpose": "Smoke-test semantic layer update.",
                            "business_context": (
                                "Acceptance coverage for merge-patch editing."
                            ),
                        },
                        "columns": [],
                        "glossary": {
                            "gross revenue": ("Revenue before refunds and credits.")
                        },
                    },
                },
            ),
        ),
        ExpectedRequest(
            method="POST",
            url=f"{api_base}/api/turns/turn-2/feedback",
            json_body={"rating": 1},
            response=_json_response(
                200,
                {
                    "turn_id": "turn-2",
                    "aggregate": {"positive": 1, "negative": 0},
                    "mine": {
                        "rating": 1,
                        "reason_code": None,
                        "comment": None,
                    },
                },
            ),
        ),
        ExpectedRequest(
            method="POST",
            url=f"{api_base}/api/turns/turn-2/feedback",
            json_body={
                "rating": -1,
                "reason_code": "wrong_number",
                "comment": "Smoke-test update should overwrite earlier feedback.",
            },
            response=_json_response(
                200,
                {
                    "turn_id": "turn-2",
                    "aggregate": {"positive": 0, "negative": 1},
                    "mine": {
                        "rating": -1,
                        "reason_code": "wrong_number",
                        "comment": (
                            "Smoke-test update should overwrite earlier feedback."
                        ),
                    },
                },
            ),
        ),
        ExpectedRequest(
            method="GET",
            url=f"{api_base}/api/turns/turn-2/feedback",
            response=_json_response(
                200,
                {
                    "turn_id": "turn-2",
                    "aggregate": {"positive": 0, "negative": 1},
                    "mine": {
                        "rating": -1,
                        "reason_code": "wrong_number",
                        "comment": (
                            "Smoke-test update should overwrite earlier feedback."
                        ),
                    },
                },
            ),
        ),
        ExpectedRequest(
            method="DELETE",
            url=(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                "/conversations/conversation-1"
            ),
            response=httpx.Response(204),
        ),
        ExpectedRequest(
            method="GET",
            url=(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                "/datasets/dataset-1/conversations"
            ),
            response=_json_response(200, []),
        ),
        ExpectedRequest(
            method="POST",
            url=(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                "/conversations/conversation-1/restore"
            ),
            response=_json_response(
                200,
                {
                    "id": "conversation-1",
                    "workspace_id": headers["x-workspace-id"],
                    "dataset_id": "dataset-1",
                    "title": "Give me a smoke-test summary for this dataset.",
                    "created_at": "2026-05-13T00:00:00Z",
                    "soft_deleted_at": None,
                },
            ),
        ),
        ExpectedRequest(
            method="GET",
            url=(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                "/datasets/dataset-1/conversations"
            ),
            response=_json_response(
                200,
                [
                    {
                        "id": "conversation-1",
                        "workspace_id": headers["x-workspace-id"],
                        "dataset_id": "dataset-1",
                        "title": "Give me a smoke-test summary for this dataset.",
                        "created_at": "2026-05-13T00:00:00Z",
                        "soft_deleted_at": None,
                    }
                ],
            ),
        ),
        ExpectedRequest(
            method="GET",
            url=f"{api_base}/api/conversations/conversation-1/turns/turn-2/trace",
            response=_json_response(
                200,
                {
                    "turn_id": "turn-2",
                    "feedback": {
                        "aggregate": {"positive": 0, "negative": 1},
                        "entries": [],
                    },
                },
            ),
        ),
        ExpectedRequest(
            method="DELETE",
            url=(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                "/connections/connection-1"
            ),
            response=httpx.Response(204),
        ),
    ]


def _phase3_expectations(
    *,
    api_base: str,
    headers: dict[str, str],
) -> list[ExpectedRequest]:
    return [
        ExpectedRequest(
            method="POST",
            url=(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                "/conversations/conversation-1/turns/turn-2/keep"
            ),
            response=_json_response(
                201,
                {"pin_id": "pin-1", "title": "Total orders", "report_id": None},
            ),
        ),
        ExpectedRequest(
            method="POST",
            url=(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                "/pins/pin-1/refresh"
            ),
            response=_json_response(202, {"job_id": "job-1"}),
        ),
        ExpectedRequest(
            method="GET",
            url=(f"{api_base}/api/workspaces/{headers['x-workspace-id']}/pins/pin-1"),
            response=_json_response(
                200,
                {
                    "id": "pin-1",
                    "last_refreshed_at": "2026-05-18T10:00:00Z",
                    "last_result_rows": [{"total_orders": 1000}],
                },
            ),
        ),
        ExpectedRequest(
            method="GET",
            url=(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                "/datasets/dataset-1/pins"
            ),
            response=_json_response(200, [{"id": "pin-1"}]),
        ),
        ExpectedRequest(
            method="DELETE",
            url=(f"{api_base}/api/workspaces/{headers['x-workspace-id']}/pins/pin-1"),
            response=httpx.Response(204),
        ),
        ExpectedRequest(
            method="GET",
            url=(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                "/datasets/dataset-1/pins"
            ),
            response=_json_response(200, []),
        ),
        ExpectedRequest(
            method="POST",
            url=(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                "/pins/pin-1/restore"
            ),
            response=_json_response(200, {"id": "pin-1", "soft_deleted_at": None}),
        ),
        ExpectedRequest(
            method="GET",
            url=(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                "/datasets/dataset-1/pins"
            ),
            response=_json_response(200, [{"id": "pin-1"}]),
        ),
    ]


def _phase4_5_10_expectations(
    *,
    api_base: str,
    headers: dict[str, str],
) -> list[ExpectedRequest]:
    return [
        ExpectedRequest(
            method="POST",
            url=(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                "/datasets/dataset-1/dashboards"
            ),
            json_body={"title": "Smoke Test Dashboard"},
            response=_json_response(201, {"id": "dashboard-1"}),
        ),
        ExpectedRequest(
            method="PUT",
            url=(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                "/dashboards/dashboard-1"
            ),
            json_body={"layout": [{"i": "pin-1", "x": 0, "y": 0, "w": 4, "h": 8}]},
            response=_json_response(
                200,
                {"layout": [{"i": "pin-1", "x": 0, "y": 0, "w": 4, "h": 8}]},
            ),
        ),
        ExpectedRequest(
            method="POST",
            url=(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                "/dashboards/dashboard-1/conversation"
            ),
            response=_json_response(200, {"conversation_id": "conversation-report"}),
        ),
        ExpectedRequest(
            method="GET",
            url=(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                "/conversations/conversation-report"
            ),
            response=_json_response(200, {"turns": []}),
        ),
        ExpectedRequest(
            method="POST",
            url=(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                "/conversations/conversation-report/messages"
            ),
            json_body={"content": "How many orders are there?"},
            response=_sse_response(
                [("done", {"turn_id": "turn-3", "state": "complete"})]
            ),
        ),
        ExpectedRequest(
            method="GET",
            url=(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                "/dashboards/dashboard-1"
            ),
            response=_json_response(
                200,
                {
                    "id": "dashboard-1",
                    "visibility": "dataset",
                    "can_manage_sharing": True,
                    "layout": [{"i": "pin-1"}],
                },
            ),
        ),
        ExpectedRequest(
            method="PUT",
            url=(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                "/dashboards/dashboard-1/visibility"
            ),
            json_body={"visibility": "workspace"},
            response=_json_response(
                200,
                {"visibility": "workspace", "can_manage_sharing": True},
            ),
        ),
        ExpectedRequest(
            method="PUT",
            url=(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                "/dashboards/dashboard-1/visibility"
            ),
            json_body={"visibility": "private"},
            response=_json_response(
                200,
                {"visibility": "private", "can_manage_sharing": True},
            ),
        ),
        ExpectedRequest(
            method="POST",
            url=(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                "/dashboards/dashboard-1/shares/links"
            ),
            response=_json_response(
                201,
                {
                    "id": "share-link-1",
                    "share_url": (
                        "http://etchbi.test/datasets/dataset-1/dashboards/dashboard-1"
                        "?share_token=share-token-1"
                    ),
                },
            ),
        ),
        ExpectedRequest(
            method="GET",
            url=(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                "/dashboards/dashboard-1?share_token=share-token-1"
            ),
            response=_json_response(
                200,
                {"can_edit": False, "can_manage_sharing": False},
            ),
        ),
        ExpectedRequest(
            method="GET",
            url=(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                "/dashboards/dashboard-1/tiles/pin-1/data?share_token=share-token-1"
            ),
            response=_json_response(
                200,
                {"widget_spec": {"widget": "single_number"}},
            ),
        ),
        ExpectedRequest(
            method="PUT",
            url=(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                "/dashboards/dashboard-1?share_token=share-token-1"
            ),
            json_body={"title": "Nope"},
            response=_json_response(
                401,
                {
                    "code": "session_invalid",
                    "detail": "Not authenticated",
                    "other_workspaces": [],
                },
            ),
        ),
        ExpectedRequest(
            method="DELETE",
            url=(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                "/dashboards/dashboard-1/shares/links/share-link-1"
            ),
            response=httpx.Response(204),
        ),
        ExpectedRequest(
            method="GET",
            url=(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                "/dashboards/dashboard-1?share_token=share-token-1"
            ),
            response=_json_response(
                403,
                {"code": "PermissionDenied", "detail": "Missing dashboard access"},
            ),
        ),
    ]


def _widget_catalog_and_cleanup_expectations(
    *,
    api_base: str,
    headers: dict[str, str],
) -> list[ExpectedRequest]:
    return [
        ExpectedRequest(
            method="GET",
            url=(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}/widget-catalog"
            ),
            response=_json_response(
                200,
                [
                    {"widget": "prose"},
                    {"widget": "single_number"},
                    {"widget": "time_trend"},
                    {"widget": "ranked_breakdown"},
                    {"widget": "tabular"},
                    {"widget": "pivot_table"},
                ],
            ),
        ),
        ExpectedRequest(
            method="DELETE",
            url=(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                "/connections/connection-1"
            ),
            response=httpx.Response(204),
        ),
    ]


def test_run_smoke_sequence_covers_phase10_dashboard_sharing_flow(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api_base = "http://etchbi.test"
    headers = _common_headers()
    env = _common_env()
    factory = ScriptedClientFactory(
        _phase1_expectations(api_base=api_base, headers=headers)
        + _phase2_acceptance_expectations(api_base=api_base, headers=headers)[:-1]
        + _phase3_expectations(api_base=api_base, headers=headers)
        + _phase4_5_10_expectations(api_base=api_base, headers=headers)
        + _widget_catalog_and_cleanup_expectations(api_base=api_base, headers=headers)
    )
    monkeypatch.setattr(e2e_smoke, "uuid", _FixedUuidModule())
    monkeypatch.setattr("infra.scripts.e2e_smoke.httpx.Client", factory)

    e2e_smoke.run_smoke_sequence(
        api_base=api_base,
        headers=headers,
        env=env,
    )

    assert factory.client is not None
    factory.client.assert_exhausted()


def test_run_smoke_sequence_rejects_trace_without_feedback_aggregate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api_base = "http://etchbi.test"
    headers = _common_headers()
    env = _common_env()
    phase2_expectations = _phase2_acceptance_expectations(
        api_base=api_base,
        headers=headers,
    )
    phase2_expectations[-2] = ExpectedRequest(
        method="GET",
        url=f"{api_base}/api/conversations/conversation-1/turns/turn-2/trace",
        response=_json_response(
            200,
            {
                "turn_id": "turn-2",
                "feedback": {},
            },
        ),
    )
    factory = ScriptedClientFactory(
        _phase1_expectations(api_base=api_base, headers=headers) + phase2_expectations
    )
    monkeypatch.setattr(e2e_smoke, "uuid", _FixedUuidModule())
    monkeypatch.setattr("infra.scripts.e2e_smoke.httpx.Client", factory)

    with pytest.raises(
        AssertionError,
        match="expected feedback aggregate",
    ):
        e2e_smoke.run_smoke_sequence(
            api_base=api_base,
            headers=headers,
            env=env,
        )


def test_run_smoke_sequence_rejects_semantic_layer_schema_version_mismatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api_base = "http://etchbi.test"
    headers = _common_headers()
    env = _common_env()
    phase2_expectations = _phase2_acceptance_expectations(
        api_base=api_base,
        headers=headers,
    )
    phase2_expectations[3] = ExpectedRequest(
        method="PATCH",
        url=(
            f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
            "/datasets/dataset-1/semantic-layer"
        ),
        json_body={
            "table": {
                "purpose": "Smoke-test semantic layer update.",
                "business_context": "Acceptance coverage for merge-patch editing.",
            },
            "glossary": {"gross revenue": "Revenue before refunds and credits."},
        },
        headers={"if-match": '"v1:before-patch"'},
        response=_json_response(
            200,
            {
                "id": "dataset-1",
                "schema_version": "v2",
                "semantic_layer": {
                    "version": 1,
                    "table": {
                        "purpose": "Smoke-test semantic layer update.",
                        "business_context": (
                            "Acceptance coverage for merge-patch editing."
                        ),
                    },
                    "columns": [],
                    "glossary": {
                        "gross revenue": ("Revenue before refunds and credits.")
                    },
                },
            },
        ),
    )
    factory = ScriptedClientFactory(
        _phase1_expectations(api_base=api_base, headers=headers) + phase2_expectations
    )
    monkeypatch.setattr(e2e_smoke, "uuid", _FixedUuidModule())
    monkeypatch.setattr("infra.scripts.e2e_smoke.httpx.Client", factory)

    with pytest.raises(
        AssertionError,
        match="round-trip schema_version",
    ):
        e2e_smoke.run_smoke_sequence(
            api_base=api_base,
            headers=headers,
            env=env,
        )


class _FixedUuidModule:
    @staticmethod
    def uuid4() -> _FixedUuid:
        return _FixedUuid()


class _FixedUuid:
    hex = "smoke1234feedface"


# ─── smoke-run cleanup: a run must not leave workspace objects behind ────────


def test_run_smoke_sequence_registers_created_connection_for_cleanup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api_base = "http://etchbi.test"
    headers = _common_headers()
    env = _common_env()
    factory = ScriptedClientFactory(
        _phase1_expectations(api_base=api_base, headers=headers)
        + _phase2_acceptance_expectations(api_base=api_base, headers=headers)[:-1]
        + _phase3_expectations(api_base=api_base, headers=headers)
        + _phase4_5_10_expectations(api_base=api_base, headers=headers)
        + _widget_catalog_and_cleanup_expectations(api_base=api_base, headers=headers)
    )
    monkeypatch.setattr(e2e_smoke, "uuid", _FixedUuidModule())
    monkeypatch.setattr("infra.scripts.e2e_smoke.httpx.Client", factory)

    created_connection_ids: list[str] = []
    e2e_smoke.run_smoke_sequence(
        api_base=api_base,
        headers=headers,
        env=env,
        created_connection_ids=created_connection_ids,
    )

    assert created_connection_ids == ["connection-1"]


def test_cleanup_smoke_connections_deletes_every_registered_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api_base = "http://etchbi.test"
    headers = _common_headers()
    workspace_id = headers["x-workspace-id"]
    other_connection_id = "00000000-0000-0000-0000-0000000000ff"
    factory = ScriptedClientFactory(
        [
            ExpectedRequest(
                method="DELETE",
                url=(
                    f"{api_base}/api/workspaces/{workspace_id}"
                    f"/connections/{'connection-1'}"
                ),
                response=httpx.Response(204),
            ),
            ExpectedRequest(
                method="DELETE",
                url=(
                    f"{api_base}/api/workspaces/{workspace_id}"
                    f"/connections/{other_connection_id}"
                ),
                response=httpx.Response(204),
            ),
        ]
    )
    monkeypatch.setattr("infra.scripts.e2e_smoke.httpx.Client", factory)

    e2e_smoke._cleanup_smoke_connections(
        api_base=api_base,
        headers=headers,
        connection_ids=["connection-1", other_connection_id],
    )

    assert factory.client is not None
    factory.client.assert_exhausted()


def test_cleanup_smoke_connections_makes_no_request_when_nothing_was_created(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    factory = ScriptedClientFactory([])
    monkeypatch.setattr("infra.scripts.e2e_smoke.httpx.Client", factory)

    e2e_smoke._cleanup_smoke_connections(
        api_base="http://etchbi.test",
        headers=_common_headers(),
        connection_ids=[],
    )

    assert factory.client is None


def test_cleanup_smoke_connections_reports_failures_without_raising(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A run that already failed must surface its own error, not a cleanup one."""
    api_base = "http://etchbi.test"
    headers = _common_headers()
    workspace_id = headers["x-workspace-id"]
    factory = ScriptedClientFactory(
        [
            ExpectedRequest(
                method="DELETE",
                url=(
                    f"{api_base}/api/workspaces/{workspace_id}"
                    f"/connections/{'connection-1'}"
                ),
                response=_json_response(500, {"detail": "boom"}),
            ),
        ]
    )
    monkeypatch.setattr("infra.scripts.e2e_smoke.httpx.Client", factory)

    e2e_smoke._cleanup_smoke_connections(
        api_base=api_base,
        headers=headers,
        connection_ids=["connection-1"],
    )

    assert "not deleted" in capsys.readouterr().out
