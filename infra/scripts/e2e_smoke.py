from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Iterator
from contextlib import ExitStack
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx

ROOT = Path(__file__).resolve().parents[2]
BOOTSTRAP_WORKSPACE_ID = "11111111-1111-1111-1111-111111111111"
BOOTSTRAP_USER_ID = "22222222-2222-2222-2222-222222222222"
DEV_MASTER_KEY = (
    "0123456789abcdef0123456789abcdef"
    "0123456789abcdef0123456789abcdef"
)

# Ops leg constants (must match backend/storage/operations_dataset.py)
_OPS_DATASET_SCHEMA_NAME = "etchbi_ops"
_OPS_ANCHOR_TABLE_NAME = "v_cost_daily"
_OPS_DASHBOARD_ID = "55555555-5555-5555-5555-555555555550"
_EXPECTED_OPS_DATASET_COUNT = 6
_EXPECTED_OPS_TILE_COUNT = 8


def main() -> None:
    api_host = os.getenv("ETCHBI_E2E_SMOKE_API_HOST", "127.0.0.1")
    api_port = int(os.getenv("ETCHBI_E2E_SMOKE_API_PORT", "8000"))
    api_base = f"http://{api_host}:{api_port}"
    managed_dbs = os.getenv("ETCHBI_E2E_SMOKE_MANAGED_DBS", "1") == "1"

    env = os.environ.copy()
    env.setdefault(
        "DATABASE_URL",
        "postgresql+asyncpg://postgres:postgres@127.0.0.1:5432/etchbi",
    )
    env.setdefault("KMS_MASTER_KEY", DEV_MASTER_KEY)
    env.setdefault("ETCHBI_MODEL_FAKE", "1")
    env.setdefault("ETCHBI_PROVISION_OPS", "1")
    env.setdefault("LOG_LEVEL", "INFO")
    env.setdefault("ETCHBI_BOOTSTRAP_WORKSPACE_ID", BOOTSTRAP_WORKSPACE_ID)
    env.setdefault("ETCHBI_BOOTSTRAP_USER_ID", BOOTSTRAP_USER_ID)
    env.setdefault("ETCHBI_SAMPLE_DB_HOST", "127.0.0.1")
    env.setdefault("ETCHBI_SAMPLE_DB_PORT", "5433")
    env.setdefault("ETCHBI_SAMPLE_DB_NAME", "sample")
    env.setdefault("ETCHBI_SAMPLE_DB_ADMIN_USER", "postgres")
    env.setdefault("ETCHBI_SAMPLE_DB_ADMIN_PASSWORD", "postgres")

    headers = {
        "x-workspace-id": env["ETCHBI_BOOTSTRAP_WORKSPACE_ID"],
        "x-user-id": env["ETCHBI_BOOTSTRAP_USER_ID"],
    }

    with ExitStack() as stack:
        if managed_dbs:
            run(
                ["docker", "compose", "up", "-d", "postgres", "sample-postgres"],
                env=env,
            )
            stack.callback(_best_effort_compose_down, env)

        wait_for_port("127.0.0.1", 5432, "metadata postgres")
        wait_for_port(
            env["ETCHBI_SAMPLE_DB_HOST"],
            int(env["ETCHBI_SAMPLE_DB_PORT"]),
            "sample postgres",
        )

        run(
            [
                "uv",
                "run",
                "--project",
                "backend",
                "alembic",
                "-c",
                "backend/alembic.ini",
                "upgrade",
                "head",
            ],
            env=env,
        )
        run(
            ["uv", "run", "--project", "backend", "python", "infra/scripts/seed_sample_db.py"],
            env=env,
        )

        api_log = stack.enter_context(
            tempfile.NamedTemporaryFile(mode="w+", encoding="utf-8")
        )
        api_process = subprocess.Popen(
            [
                "uv",
                "run",
                "--project",
                "backend",
                "python",
                "-m",
                "backend.cli",
                "api",
                "--host",
                api_host,
                "--port",
                str(api_port),
            ],
            cwd=ROOT,
            env=env,
            stdout=api_log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        stack.callback(_terminate_process, api_process)

        worker_log = stack.enter_context(
            tempfile.NamedTemporaryFile(mode="w+", encoding="utf-8")
        )
        worker_process = subprocess.Popen(
            [
                "uv",
                "run",
                "--project",
                "backend",
                "python",
                "-m",
                "backend.cli",
                "worker",
            ],
            cwd=ROOT,
            env=env,
            stdout=worker_log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        stack.callback(_terminate_process, worker_process)

        wait_for_http(f"{api_base}/health")

        # Registered after the process callbacks so it unwinds *first* — the
        # API has to still be serving for the deletes to land.
        created_connection_ids: list[str] = []
        stack.callback(
            _cleanup_smoke_connections,
            api_base=api_base,
            headers=headers,
            connection_ids=created_connection_ids,
        )

        try:
            run_smoke_sequence(
                api_base=api_base,
                headers=headers,
                env=env,
                created_connection_ids=created_connection_ids,
            )
            run_operations_smoke_sequence(api_base=api_base, headers=headers, env=env)
        except Exception as exc:
            api_log.flush()
            api_log.seek(0)
            raise AssertionError(
                f"{exc}\n\nAPI log tail:\n{api_log.read().strip()}"
            ) from exc
        print("E2E smoke passed.")


def run_smoke_sequence(
    *,
    api_base: str,
    headers: dict[str, str],
    env: dict[str, str],
    created_connection_ids: list[str] | None = None,
) -> None:
    """Drive the full connect → configure → chat → pin → dashboard journey.

    Pass ``created_connection_ids`` to have the connection this run creates
    registered as it is created, so the caller can delete it afterwards even
    if the run fails partway. Without it the run leaves its workspace objects
    behind, which is how a dev database accumulates ``Sample Orders <hash>``
    rows one smoke run at a time.
    """
    suffix = uuid.uuid4().hex[:8]
    sample_host = env["ETCHBI_SAMPLE_DB_HOST"]
    sample_port = int(env["ETCHBI_SAMPLE_DB_PORT"])

    with httpx.Client(timeout=30.0, headers=headers) as client:
        connection_payload = {
            "name": f"Sample Orders {suffix}",
            "host": sample_host,
            "port": sample_port,
            "database_name": env["ETCHBI_SAMPLE_DB_NAME"],
            "username": "etchbi_sample",
            "password": "sample",
        }
        created_connection = assert_json_response(
            client.post(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}/connections",
                json=connection_payload,
            ),
            expected_status=201,
            label="create connection",
        )
        connection_id = created_connection["id"]
        if created_connection_ids is not None:
            created_connection_ids.append(connection_id)

        listed_tables = assert_json_response(
            client.post(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                f"/connections/{connection_id}/list-tables"
            ),
            expected_status=200,
            label="list tables",
        )
        assert any(
            row["schema_name"] == "public" and row["table_name"] == "orders"
            for row in listed_tables
        ), "orders table was not listed from the sample database"

        created_dataset = assert_json_response(
            client.post(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}/datasets",
                json={
                    "connection_id": connection_id,
                    "schema_name": "public",
                    "table_name": "orders",
                    "kind": "table",
                },
            ),
            expected_status=201,
            label="create dataset",
        )
        dataset_id = created_dataset["id"]

        assert_json_response(
            client.post(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                f"/datasets/{dataset_id}/configurator/start"
            ),
            expected_status=200,
            label="start configurator",
        )

        created_conversation = assert_json_response(
            client.post(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                f"/datasets/{dataset_id}/conversations"
            ),
            expected_status=201,
            label="create conversation",
        )
        conversation_id = created_conversation["id"]

        message_frames = stream_sse(
            client=client,
            method="POST",
            url=(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                f"/conversations/{conversation_id}/messages"
            ),
            json_payload={"content": "Give me a smoke-test summary for this dataset."},
            label="post message",
        )
        turn_id = require_done_turn_id(
            message_frames,
            label="chat stream",
        )

        trace_payload = assert_json_response(
            client.get(
                f"{api_base}/api/conversations/{conversation_id}/turns/{turn_id}/trace"
            ),
            expected_status=200,
            label="get trace",
        )
        if trace_payload["turn_id"] != turn_id:
            raise AssertionError("trace payload did not match the persisted assistant turn")

        follow_up_frames = stream_sse(
            client=client,
            method="POST",
            url=(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                f"/conversations/{conversation_id}/messages"
            ),
            json_payload={"content": "Now give me one follow-up detail."},
            label="post follow-up message",
        )
        follow_up_turn_id = require_done_turn_id(
            follow_up_frames,
            label="follow-up chat stream",
        )

        conversations_payload = assert_json_response(
            client.get(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                f"/datasets/{dataset_id}/conversations"
            ),
            expected_status=200,
            label="list dataset conversations",
        )
        assert_conversation_present(
            conversations_payload,
            conversation_id=conversation_id,
            label="dataset conversation listing",
        )

        dataset_response = client.get(
            f"{api_base}/api/workspaces/{headers['x-workspace-id']}/datasets/{dataset_id}"
        )
        dataset_payload = assert_json_response(
            dataset_response,
            expected_status=200,
            label="get dataset",
        )
        schema_version = dataset_payload.get("schema_version")
        if not isinstance(schema_version, str) or not schema_version:
            raise AssertionError("dataset payload did not include a schema_version")
        dataset_etag = dataset_response.headers.get("etag")
        if not dataset_etag:
            raise AssertionError("dataset response did not include an etag")

        semantic_patch = {
            "table": {
                "purpose": "Smoke-test semantic layer update.",
                "business_context": "Acceptance coverage for merge-patch editing.",
            },
            "glossary": {
                "gross revenue": "Revenue before refunds and credits."
            },
        }
        patched_dataset = assert_json_response(
            client.patch(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                f"/datasets/{dataset_id}/semantic-layer",
                headers={"if-match": dataset_etag},
                json=semantic_patch,
            ),
            expected_status=200,
            label="patch semantic layer",
        )
        if patched_dataset.get("schema_version") != schema_version:
            raise AssertionError("semantic-layer patch did not round-trip schema_version")
        semantic_layer = patched_dataset.get("semantic_layer")
        if not isinstance(semantic_layer, dict):
            raise AssertionError("semantic-layer patch response did not include semantic_layer")
        if semantic_layer.get("table") != semantic_patch["table"]:
            raise AssertionError("semantic-layer patch did not apply the table merge")
        if semantic_layer.get("glossary") != semantic_patch["glossary"]:
            raise AssertionError("semantic-layer patch did not apply the glossary merge")

        positive_feedback = assert_json_response(
            client.post(
                f"{api_base}/api/turns/{follow_up_turn_id}/feedback",
                json={"rating": 1},
            ),
            expected_status=200,
            label="post positive feedback",
        )
        assert_feedback_payload(
            positive_feedback,
            turn_id=follow_up_turn_id,
            aggregate={"positive": 1, "negative": 0},
            mine={
                "rating": 1,
                "reason_code": None,
                "comment": None,
            },
            label="positive feedback response",
        )

        negative_feedback_payload = {
            "rating": -1,
            "reason_code": "wrong_number",
            "comment": "Smoke-test update should overwrite earlier feedback.",
        }
        negative_feedback = assert_json_response(
            client.post(
                f"{api_base}/api/turns/{follow_up_turn_id}/feedback",
                json=negative_feedback_payload,
            ),
            expected_status=200,
            label="post negative feedback",
        )
        assert_feedback_payload(
            negative_feedback,
            turn_id=follow_up_turn_id,
            aggregate={"positive": 0, "negative": 1},
            mine=negative_feedback_payload,
            label="negative feedback response",
        )

        feedback_lookup = assert_json_response(
            client.get(f"{api_base}/api/turns/{follow_up_turn_id}/feedback"),
            expected_status=200,
            label="get feedback aggregate",
        )
        assert_feedback_payload(
            feedback_lookup,
            turn_id=follow_up_turn_id,
            aggregate={"positive": 0, "negative": 1},
            mine=negative_feedback_payload,
            label="feedback aggregate lookup",
        )

        delete_response = client.delete(
            f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
            f"/conversations/{conversation_id}"
        )
        if delete_response.status_code != 204:
            raise AssertionError(
                "delete conversation returned "
                f"{delete_response.status_code}: {delete_response.text or '<empty>'}"
            )
        if delete_response.text.strip():
            raise AssertionError("delete conversation returned an unexpected body")

        deleted_conversations = assert_json_response(
            client.get(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                f"/datasets/{dataset_id}/conversations"
            ),
            expected_status=200,
            label="list conversations after delete",
        )
        assert_conversation_absent(
            deleted_conversations,
            conversation_id=conversation_id,
            label="deleted conversation listing",
        )

        restored_conversation = assert_json_response(
            client.post(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                f"/conversations/{conversation_id}/restore"
            ),
            expected_status=200,
            label="restore conversation",
        )
        if restored_conversation.get("id") != conversation_id:
            raise AssertionError("restore conversation did not return the restored row")
        if restored_conversation.get("soft_deleted_at") is not None:
            raise AssertionError(
                "restore conversation response still marked the row as deleted"
            )

        restored_conversations = assert_json_response(
            client.get(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                f"/datasets/{dataset_id}/conversations"
            ),
            expected_status=200,
            label="list conversations after restore",
        )
        assert_conversation_present(
            restored_conversations,
            conversation_id=conversation_id,
            label="restored conversation listing",
        )

        updated_trace_payload = assert_json_response(
            client.get(
                f"{api_base}/api/conversations/{conversation_id}"
                f"/turns/{follow_up_turn_id}/trace"
            ),
            expected_status=200,
            label="get updated trace",
        )
        if updated_trace_payload.get("turn_id") != follow_up_turn_id:
            raise AssertionError(
                "updated trace payload did not match the follow-up assistant turn"
            )
        feedback = updated_trace_payload.get("feedback")
        if not isinstance(feedback, dict):
            raise AssertionError("updated trace payload did not include feedback")
        if feedback.get("aggregate") != {"positive": 0, "negative": 1}:
            raise AssertionError(
                "updated trace payload did not include the expected feedback aggregate"
            )

        # ── Phase 3: Kept Answers ────────────────────────────────────────────────
        # A Kept Answer is made by Keep on an answered turn: it freezes the query
        # the model designated, so the smoke keeps the follow-up answer.
        kept = assert_json_response(
            client.post(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                f"/conversations/{conversation_id}/turns/{follow_up_turn_id}/keep"
            ),
            expected_status=201,
            label="keep answer",
        )
        pin_id = kept["pin_id"]
        if kept.get("report_id") is not None:
            raise AssertionError("keep answer: Keep placed the answer on a report")

        refresh_trigger = assert_json_response(
            client.post(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                f"/pins/{pin_id}/refresh"
            ),
            expected_status=202,
            label="trigger pin refresh",
        )
        if not refresh_trigger.get("job_id"):
            raise AssertionError("trigger pin refresh: no job_id in response")

        poll_deadline = time.monotonic() + 30.0
        pin_after_refresh: dict[str, Any] = {}
        while time.monotonic() < poll_deadline:
            poll_resp = client.get(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}/pins/{pin_id}"
            )
            if poll_resp.status_code != 200:
                raise AssertionError(
                    f"poll pin refresh: unexpected status {poll_resp.status_code}: {poll_resp.text}"
                )
            pin_after_refresh = poll_resp.json()
            if pin_after_refresh.get("last_refreshed_at") is not None:
                break
            time.sleep(1.0)
        else:
            raise AssertionError(
                "pin refresh did not complete within 30 s; last_refreshed_at is still null"
            )

        if pin_after_refresh.get("last_result_rows") is None:
            raise AssertionError("pin refresh: last_result_rows is null after refresh")

        listed_pins = assert_json_response(
            client.get(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                f"/datasets/{dataset_id}/pins"
            ),
            expected_status=200,
            label="list pins",
        )
        if not any(isinstance(p, dict) and p.get("id") == pin_id for p in listed_pins):
            raise AssertionError(f"list pins: pin {pin_id} not found")

        delete_pin_resp = client.delete(
            f"{api_base}/api/workspaces/{headers['x-workspace-id']}/pins/{pin_id}"
        )
        if delete_pin_resp.status_code != 204:
            raise AssertionError(
                f"delete pin returned {delete_pin_resp.status_code}: {delete_pin_resp.text or '<empty>'}"
            )

        listed_after_delete = assert_json_response(
            client.get(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                f"/datasets/{dataset_id}/pins"
            ),
            expected_status=200,
            label="list pins after delete",
        )
        if any(isinstance(p, dict) and p.get("id") == pin_id for p in listed_after_delete):
            raise AssertionError(f"list pins after delete: deleted pin {pin_id} still appears")

        restored_pin = assert_json_response(
            client.post(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}/pins/{pin_id}/restore"
            ),
            expected_status=200,
            label="restore pin",
        )
        if restored_pin.get("id") != pin_id:
            raise AssertionError("restore pin: id mismatch")
        if restored_pin.get("soft_deleted_at") is not None:
            raise AssertionError("restore pin: soft_deleted_at still set")

        listed_after_restore = assert_json_response(
            client.get(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                f"/datasets/{dataset_id}/pins"
            ),
            expected_status=200,
            label="list pins after restore",
        )
        if not any(isinstance(p, dict) and p.get("id") == pin_id for p in listed_after_restore):
            raise AssertionError(f"list pins after restore: pin {pin_id} not found")

        # ── Phase 4: Dashboards ───────────────────────────────────────────────
        created_dashboard = assert_json_response(
            client.post(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                f"/datasets/{dataset_id}/dashboards",
                json={"title": "Smoke Test Dashboard"},
            ),
            expected_status=201,
            label="create dashboard",
        )
        dashboard_id = created_dashboard["id"]

        pinned_dashboard = assert_json_response(
            client.put(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                f"/dashboards/{dashboard_id}",
                json={"layout": [{"i": str(pin_id), "x": 0, "y": 0, "w": 4, "h": 8}]},
            ),
            expected_status=200,
            label="add pin tile to dashboard",
        )
        if not any(
            isinstance(tile, dict) and tile.get("i") == str(pin_id)
            for tile in pinned_dashboard.get("layout", [])
        ):
            raise AssertionError("add pin tile to dashboard: pin tile not found in layout")

        # ── Phase 5: canonical report conversation ────────────────────────
        report_conversation = assert_json_response(
            client.post(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                f"/dashboards/{dashboard_id}/conversation"
            ),
            expected_status=200,
            label="open report conversation",
        )
        authoring_conversation_id = report_conversation["conversation_id"]
        assert_json_response(
            client.get(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                f"/conversations/{authoring_conversation_id}"
            ),
            expected_status=200,
            label="read report conversation",
        )
        follow_up_frames = stream_sse(
            client=client,
            method="POST",
            url=(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                f"/conversations/{authoring_conversation_id}/messages"
            ),
            json_payload={"content": "How many orders are there?"},
            label="report conversation follow-up",
        )
        require_done_turn_id(follow_up_frames, label="report conversation follow-up")
        final_dashboard = assert_json_response(
            client.get(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                f"/dashboards/{dashboard_id}"
            ),
            expected_status=200,
            label="re-hydrate report",
        )
        if not any(
            isinstance(tile, dict) and tile.get("i") == str(pin_id)
            for tile in final_dashboard.get("layout", [])
        ):
            raise AssertionError("re-hydrated report lost its Kept Answer tile")
        if final_dashboard.get("can_manage_sharing") is not True:
            raise AssertionError("report did not report can_manage_sharing for the owner")

        # ── Phase 10: Dashboard sharing ──────────────────────────────────────
        visibility_workspace = assert_json_response(
            client.put(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                f"/dashboards/{dashboard_id}/visibility",
                json={"visibility": "workspace"},
            ),
            expected_status=200,
            label="set dashboard visibility to workspace",
        )
        if visibility_workspace.get("visibility") != "workspace":
            raise AssertionError("workspace visibility update did not persist")
        if visibility_workspace.get("can_manage_sharing") is not True:
            raise AssertionError(
                "workspace visibility response did not keep share-manage access"
            )

        visibility_private = assert_json_response(
            client.put(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                f"/dashboards/{dashboard_id}/visibility",
                json={"visibility": "private"},
            ),
            expected_status=200,
            label="set dashboard visibility to private",
        )
        if visibility_private.get("visibility") != "private":
            raise AssertionError("private visibility update did not persist")

        created_share_link = assert_json_response(
            client.post(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                f"/dashboards/{dashboard_id}/shares/links"
            ),
            expected_status=201,
            label="create dashboard share link",
        )
        share_url = created_share_link.get("share_url")
        if not isinstance(share_url, str) or not share_url:
            raise AssertionError("share link response did not include share_url")
        share_token = parse_qs(urlparse(share_url).query).get("share_token", [None])[0]
        if not isinstance(share_token, str) or not share_token:
            raise AssertionError("share link response did not include a share_token")

        shared_tile_id = next(
            (
                tile.get("i")
                for tile in final_dashboard.get("layout", [])
                if isinstance(tile, dict) and isinstance(tile.get("i"), str)
            ),
            None,
        )
        if shared_tile_id is None:
            raise AssertionError("final dashboard did not include a shareable tile")

        with httpx.Client(timeout=30.0) as public_client:
            public_dashboard = assert_json_response(
                public_client.get(
                    f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                    f"/dashboards/{dashboard_id}?share_token={share_token}"
                ),
                expected_status=200,
                label="read shared dashboard anonymously",
            )
            if public_dashboard.get("can_edit") is not False:
                raise AssertionError(
                    "shared dashboard anonymous response unexpectedly allowed editing"
                )
            if public_dashboard.get("can_manage_sharing") is not False:
                raise AssertionError(
                    "shared dashboard anonymous response unexpectedly allowed sharing"
                )

            public_tile = assert_json_response(
                public_client.get(
                    f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                    f"/dashboards/{dashboard_id}/tiles/{shared_tile_id}/data"
                    f"?share_token={share_token}"
                ),
                expected_status=200,
                label="read shared tile anonymously",
            )
            widget_spec = public_tile.get("widget_spec")
            if not isinstance(widget_spec, dict) or not widget_spec.get("widget"):
                raise AssertionError(
                    "shared tile response did not include a hydrated widget_spec"
                )

            public_edit = public_client.put(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                f"/dashboards/{dashboard_id}?share_token={share_token}",
                json={"title": "Nope"},
            )
            # Share tokens never grant writes: anonymous non-GET requests are
            # rejected by the auth middleware (401) before any access check.
            if public_edit.status_code != 401:
                raise AssertionError(
                    "shared dashboard write unexpectedly succeeded for anonymous access"
                )

            revoked_share_link = client.delete(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                f"/dashboards/{dashboard_id}/shares/links/{created_share_link['id']}"
            )
            if revoked_share_link.status_code != 204:
                raise AssertionError(
                    "revoke dashboard share link returned "
                    f"{revoked_share_link.status_code}: "
                    f"{revoked_share_link.text or '<empty>'}"
                )

            public_dashboard_denied = public_client.get(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
                f"/dashboards/{dashboard_id}?share_token={share_token}"
            )
            if public_dashboard_denied.status_code != 403:
                raise AssertionError(
                    "revoked dashboard share link still allowed anonymous access"
                )

        # ── Phase 3: Widget catalog ───────────────────────────────────────────
        widget_catalog_payload = assert_json_response(
            client.get(
                f"{api_base}/api/workspaces/{headers['x-workspace-id']}/widget-catalog"
            ),
            expected_status=200,
            label="widget catalog",
        )
        if not isinstance(widget_catalog_payload, list):
            raise AssertionError(
                f"widget catalog: expected list, got {type(widget_catalog_payload)!r}"
            )
        catalog_widget_types = {
            entry.get("widget")
            for entry in widget_catalog_payload
            if isinstance(entry, dict)
        }
        expected_widget_types = {
            "prose",
            "single_number",
            "time_trend",
            "ranked_breakdown",
            "tabular",
            "pivot_table",
        }
        if catalog_widget_types != expected_widget_types:
            raise AssertionError(
                f"widget catalog types mismatch: expected {expected_widget_types!r}, got {catalog_widget_types!r}"
            )

        delete_connection_response = client.delete(
            f"{api_base}/api/workspaces/{headers['x-workspace-id']}"
            f"/connections/{connection_id}"
        )
        if delete_connection_response.status_code != 204:
            raise AssertionError(
                "delete connection returned "
                f"{delete_connection_response.status_code}: "
                f"{delete_connection_response.text or '<empty>'}"
            )
        if delete_connection_response.text.strip():
            raise AssertionError("delete connection returned an unexpected body")


def run_operations_smoke_sequence(
    *,
    api_base: str,
    headers: dict[str, str],
    env: dict[str, str],
) -> None:
    """Operations leg: admin sees ops datasets + dashboard; member does not."""
    workspace_id = headers["x-workspace-id"]

    with httpx.Client(timeout=60.0, headers=headers) as client:
        # ── Admin: list datasets, find all 6 ops datasets ──────────────────────
        all_datasets = assert_json_response(
            client.get(f"{api_base}/api/workspaces/{workspace_id}/datasets"),
            expected_status=200,
            label="ops: admin list datasets",
        )
        ops_datasets = [
            d for d in all_datasets
            if isinstance(d, dict) and d.get("schema_name") == _OPS_DATASET_SCHEMA_NAME
        ]
        if len(ops_datasets) != _EXPECTED_OPS_DATASET_COUNT:
            raise AssertionError(
                f"ops: expected {_EXPECTED_OPS_DATASET_COUNT} ops datasets, "
                f"got {len(ops_datasets)}"
            )

        # ── Admin: chat with ops anchor dataset ────────────────────────────────
        anchor_dataset = next(
            (d for d in ops_datasets if d.get("table_name") == _OPS_ANCHOR_TABLE_NAME),
            None,
        )
        if anchor_dataset is None:
            raise AssertionError(
                f"ops: anchor dataset {_OPS_ANCHOR_TABLE_NAME!r} not found in list"
            )
        anchor_dataset_id = anchor_dataset["id"]

        ops_conv = assert_json_response(
            client.post(
                f"{api_base}/api/workspaces/{workspace_id}"
                f"/datasets/{anchor_dataset_id}/conversations"
            ),
            expected_status=201,
            label="ops: create ops conversation",
        )
        ops_conv_id = ops_conv["id"]

        ops_msg_frames = stream_sse(
            client=client,
            method="POST",
            url=(
                f"{api_base}/api/workspaces/{workspace_id}"
                f"/conversations/{ops_conv_id}/messages"
            ),
            json_payload={"content": "How many LLM calls were made?"},
            label="ops: chat with ops dataset",
        )
        require_done_turn_id(ops_msg_frames, label="ops: chat stream")

        # ── Admin: GET ops dashboard, assert 8 tiles ───────────────────────────
        ops_dashboard = assert_json_response(
            client.get(
                f"{api_base}/api/workspaces/{workspace_id}"
                f"/dashboards/{_OPS_DASHBOARD_ID}"
            ),
            expected_status=200,
            label="ops: get ops dashboard",
        )
        ops_tile_count = len(ops_dashboard.get("layout", []))
        if ops_tile_count != _EXPECTED_OPS_TILE_COUNT:
            raise AssertionError(
                f"ops: expected {_EXPECTED_OPS_TILE_COUNT} dashboard tiles, "
                f"got {ops_tile_count}"
            )

        # ── Create member via invitation ───────────────────────────────────────
        invited_email = f"ops-smoke-{uuid.uuid4().hex[:8]}@example.com"
        invitation = assert_json_response(
            client.post(
                f"{api_base}/api/workspaces/{workspace_id}/invitations",
                json={
                    "email": invited_email,
                    "role": "member",
                    "expires_in_days": 7,
                },
            ),
            expected_status=201,
            label="ops: create member invitation",
        )
        invite_url = invitation.get("invite_url", "")
        invite_token = parse_qs(urlparse(invite_url).query).get("token", [None])[0]
        if not isinstance(invite_token, str) or not invite_token:
            raise AssertionError("ops: invite_url did not include a token param")

        accepted = assert_json_response(
            client.post(
                f"{api_base}/api/auth/invitations/accept",
                json={
                    "token": invite_token,
                    "display_name": "Ops Smoke Member",
                    "password": "ops-smoke-pw-1234",
                    "existing_account": False,
                },
            ),
            expected_status=200,
            label="ops: accept invitation",
        )
        member_user_id = str(accepted["user_id"])

    member_headers = {
        "x-workspace-id": workspace_id,
        "x-user-id": member_user_id,
    }

    with httpx.Client(timeout=30.0, headers=member_headers) as member_client:
        # ── Member: cannot see ops datasets ────────────────────────────────────
        member_datasets = assert_json_response(
            member_client.get(f"{api_base}/api/workspaces/{workspace_id}/datasets"),
            expected_status=200,
            label="ops: member list datasets",
        )
        member_ops = [
            d for d in member_datasets
            if isinstance(d, dict) and d.get("schema_name") == _OPS_DATASET_SCHEMA_NAME
        ]
        if member_ops:
            raise AssertionError(
                f"ops: member should not see admin-only ops datasets, "
                f"but found {len(member_ops)}"
            )

        # ── Member: denied access to ops dataset dashboards ───────────────────
        denied = member_client.get(
            f"{api_base}/api/workspaces/{workspace_id}"
            f"/datasets/{anchor_dataset_id}/dashboards"
        )
        if denied.status_code not in (403, 404):
            raise AssertionError(
                f"ops: member should be denied ops dataset dashboard listing, "
                f"got {denied.status_code}"
            )

        # ── Member: cannot directly open ops dashboard by ID ──────────────────
        denied_direct = member_client.get(
            f"{api_base}/api/workspaces/{workspace_id}"
            f"/dashboards/{_OPS_DASHBOARD_ID}"
        )
        if denied_direct.status_code != 403:
            raise AssertionError(
                f"ops: member should be denied direct ops dashboard access (403), "
                f"got {denied_direct.status_code}"
            )

    # ── Admin: workspace tagging PATCH works in live stack ────────────────────
    with httpx.Client(timeout=30.0, headers=headers) as client:
        tagging_response = assert_json_response(
            client.patch(
                f"{api_base}/api/workspaces/{workspace_id}",
                json={"tagging": "external"},
            ),
            expected_status=200,
            label="ops: patch workspace tagging",
        )
        if tagging_response.get("tagging") != "external":
            raise AssertionError(
                "ops: workspace tagging PATCH did not persist; "
                f"got {tagging_response.get('tagging')!r}"
            )
        assert_json_response(
            client.patch(
                f"{api_base}/api/workspaces/{workspace_id}",
                json={"tagging": "internal"},
            ),
            expected_status=200,
            label="ops: revert workspace tagging",
        )


def stream_sse(
    *,
    client: httpx.Client,
    method: str,
    url: str,
    json_payload: dict[str, object],
    label: str,
) -> list[tuple[str, dict[str, Any]]]:
    frames: list[tuple[str, dict[str, Any]]] = []
    with client.stream(method, url, json=json_payload) as response:
        if response.status_code != 200:
            body = response.read().decode("utf-8", errors="replace")
            raise AssertionError(
                f"{label} returned {response.status_code}: {body}"
            )
        for event, payload in parse_sse(response.iter_text()):
            frames.append((event, payload))

    if not frames:
        raise AssertionError(f"{label} returned an empty SSE stream")
    return frames


def parse_sse(chunks: Iterator[str]) -> Iterator[tuple[str, dict[str, Any]]]:
    buffer = ""
    for chunk in chunks:
        buffer += chunk
        while "\n\n" in buffer:
            raw_frame, buffer = buffer.split("\n\n", 1)
            event_name = ""
            data_lines: list[str] = []
            for line in raw_frame.splitlines():
                if line.startswith("event: "):
                    event_name = line.removeprefix("event: ").strip()
                elif line.startswith("data: "):
                    data_lines.append(line.removeprefix("data: ").strip())
            if event_name:
                payload = (
                    json.loads("\n".join(data_lines)) if data_lines else {}
                )
                yield event_name, payload


def assert_json_response(
    response: httpx.Response,
    *,
    expected_status: int,
    label: str,
) -> Any:
    body = response.text
    if response.status_code != expected_status:
        raise AssertionError(
            f"{label} returned {response.status_code}: {body or '<empty>'}"
        )
    if not body.strip():
        raise AssertionError(f"{label} returned an empty body")
    return response.json()


def require_done_turn_id(
    frames: list[tuple[str, dict[str, Any]]],
    *,
    label: str,
) -> str:
    done_payload = next(
        (
            payload
            for event, payload in reversed(frames)
            if event == "done" and payload.get("turn_id")
        ),
        None,
    )
    if done_payload is None:
        raise AssertionError(
            f"{label} completed without a persisted assistant turn: {frames!r}"
        )
    turn_id = done_payload["turn_id"]
    if not isinstance(turn_id, str) or not turn_id:
        raise AssertionError(f"{label} returned an invalid turn_id: {done_payload!r}")
    return turn_id


def assert_conversation_present(
    payload: Any,
    *,
    conversation_id: str,
    label: str,
) -> None:
    if not isinstance(payload, list):
        raise AssertionError(f"{label} was not a list: {payload!r}")
    if not any(
        isinstance(row, dict) and row.get("id") == conversation_id for row in payload
    ):
        raise AssertionError(f"{label} did not include conversation {conversation_id}")


def assert_conversation_absent(
    payload: Any,
    *,
    conversation_id: str,
    label: str,
) -> None:
    if not isinstance(payload, list):
        raise AssertionError(f"{label} was not a list: {payload!r}")
    if any(
        isinstance(row, dict) and row.get("id") == conversation_id for row in payload
    ):
        raise AssertionError(f"{label} still included conversation {conversation_id}")


def assert_feedback_payload(
    payload: Any,
    *,
    turn_id: str,
    aggregate: dict[str, int],
    mine: dict[str, object],
    label: str,
) -> None:
    if not isinstance(payload, dict):
        raise AssertionError(f"{label} was not an object: {payload!r}")
    if payload.get("turn_id") != turn_id:
        raise AssertionError(f"{label} did not match turn {turn_id}")
    if payload.get("aggregate") != aggregate:
        raise AssertionError(f"{label} aggregate mismatch: {payload!r}")
    if payload.get("mine") != mine:
        raise AssertionError(f"{label} mine mismatch: {payload!r}")


def assert_propose_frames(
    frames: list[tuple[str, dict[str, Any]]],
    *,
    label: str,
) -> tuple[int, dict[str, Any]]:
    """Assert authoring-propose SSE stream shape (no tiles built yet); return
    (proposed_count, finalized_plan)."""
    plan_proposed = [p for e, p in frames if e == "plan_tile_proposed"]
    plan_finalized = [p for e, p in frames if e == "plan_finalized"]
    tile_succeeded = [p for e, p in frames if e == "tile_succeeded"]

    if len(plan_proposed) < 3:
        raise AssertionError(
            f"{label}: expected ≥3 plan_tile_proposed events, got {len(plan_proposed)}"
        )
    if len(plan_finalized) != 1:
        raise AssertionError(
            f"{label}: expected exactly 1 plan_finalized event, got {len(plan_finalized)}"
        )
    if tile_succeeded:
        raise AssertionError(
            f"{label}: propose must not build tiles, got "
            f"{len(tile_succeeded)} tile_succeeded events"
        )
    return len(plan_proposed), plan_finalized[0]


def assert_build_frames(
    frames: list[tuple[str, dict[str, Any]]],
    *,
    expected_tile_count: int,
    label: str,
) -> int:
    """Assert authoring-build SSE stream shape; return succeeded_count."""
    tile_succeeded = [p for e, p in frames if e == "tile_succeeded"]
    done_frames = [p for e, p in frames if e == "done"]

    if len(tile_succeeded) != expected_tile_count:
        raise AssertionError(
            f"{label}: tile_succeeded count ({len(tile_succeeded)}) does not match "
            f"approved tile count ({expected_tile_count})"
        )
    if not done_frames:
        raise AssertionError(f"{label}: no done event in build stream")
    return len(tile_succeeded)


def run(command: list[str], *, env: dict[str, str]) -> None:
    subprocess.run(command, cwd=ROOT, env=env, check=True)


def wait_for_port(host: str, port: int, label: str, *, timeout_seconds: float = 30.0) -> None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(1.0)
            if sock.connect_ex((host, port)) == 0:
                return
        time.sleep(0.5)
    raise TimeoutError(f"Timed out waiting for {label} on {host}:{port}")


def wait_for_http(url: str, *, timeout_seconds: float = 30.0) -> None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        try:
            response = httpx.get(url, timeout=2.0)
        except httpx.HTTPError:
            time.sleep(0.5)
            continue
        if response.status_code == 200:
            return
        time.sleep(0.5)
    raise TimeoutError(f"Timed out waiting for HTTP 200 from {url}")


def _cleanup_smoke_connections(
    *,
    api_base: str,
    headers: dict[str, str],
    connection_ids: list[str],
) -> None:
    """Delete the connections this run created, so the run leaves no residue.

    ``datasets.connection_id`` is ``ON DELETE CASCADE``, and every dataset
    reference below it cascades too (``query_executions`` is ``SET NULL``, so
    cost history survives) — one delete per connection is enough to remove the
    Datasets, pins, dashboards and conversations the run produced.

    Best effort by design: a smoke run that already failed should surface its
    own assertion, not a cleanup error stacked on top of it. Failures are
    reported so the residue is at least visible rather than silent.
    """
    if not connection_ids:
        return

    workspace_id = headers["x-workspace-id"]
    with httpx.Client(timeout=30.0, headers=headers) as client:
        for connection_id in connection_ids:
            try:
                response = client.delete(
                    f"{api_base}/api/workspaces/{workspace_id}"
                    f"/connections/{connection_id}"
                )
            except httpx.HTTPError as exc:
                print(f"smoke cleanup: connection {connection_id} not deleted: {exc}")
                continue
            if response.status_code != 204:
                print(
                    f"smoke cleanup: connection {connection_id} not deleted: "
                    f"HTTP {response.status_code}"
                )


def _best_effort_compose_down(env: dict[str, str]) -> None:
    subprocess.run(
        ["docker", "compose", "down"],
        cwd=ROOT,
        env=env,
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _terminate_process(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait(timeout=10)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001
        print(f"E2E smoke failed: {exc}", file=sys.stderr)
        raise
