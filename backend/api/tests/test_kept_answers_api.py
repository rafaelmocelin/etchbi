from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Awaitable
from datetime import datetime
from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy import event, text

from backend.api.app import create_app
from backend.shared.db import get_engine, metadata_session
from backend.storage.dashboards import DashboardDraft, create_dashboard, get_dashboard
from backend.storage.datasets import build_semantic_layer_etag
from backend.storage.datasets import get as get_dataset
from backend.storage.kept_answer_groups import (
    KeptAnswerGroupItemDraft,
    create_kept_answer_group,
)
from backend.storage.pins import PinDraft, create_pin

from .test_conversations_api import _cleanup as _cleanup_conversation_api
from .test_conversations_api import _seed as _seed_conversation_api
from .test_pins_api import _auth, _cleanup, _seed


def run_db[T](coro: Awaitable[T]) -> T:
    async def runner() -> T:
        get_engine.cache_clear()
        try:
            return await coro
        finally:
            await get_engine().dispose()
            get_engine.cache_clear()

    return asyncio.run(runner())


async def _create_verified_candidate(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    user_id: uuid.UUID,
):
    dataset = await get_dataset(workspace_id, dataset_id)
    assert dataset is not None
    semantic_version = build_semantic_layer_etag(
        schema_version=dataset.schema_version,
        semantic_layer=dataset.semantic_layer,
    )
    return await create_pin(
        workspace_id,
        PinDraft(
            dataset_id=dataset_id,
            conversation_id=None,
            turn_id=None,
            title="Order count",
            original_question="How many orders?",
            sql="SELECT COUNT(*) AS orders FROM orders",
            widget_spec={
                "widget": "single_number",
                "version": 1,
                "eyebrow": "Orders",
                "label": "Orders",
                "value": "42",
                "value_key": "orders",
            },
            prose="There were 42 orders.",
            widget_catalog_version="v1",
            skill_version="answer/v1",
            created_by=user_id,
            semantic_layer_version=semantic_version,
            context_policy_version="quality-v1",
        ),
    )


async def _cleanup_with_reports(workspace_id: uuid.UUID, user_id: uuid.UUID) -> None:
    async with metadata_session() as session:
        await session.execute(
            text("DELETE FROM dashboard_operations WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.execute(
            text("DELETE FROM dashboards WHERE workspace_id = :ws"),
            {"ws": workspace_id},
        )
        await session.commit()
    await _cleanup(workspace_id, user_id)


async def _report_with_pin(
    workspace_id: uuid.UUID,
    dataset_id: uuid.UUID,
    user_id: uuid.UUID,
    pin_id: uuid.UUID,
) -> uuid.UUID:
    report = await create_dashboard(
        workspace_id,
        DashboardDraft(
            dataset_id=dataset_id, title="Orders report", created_by=user_id
        ),
    )
    layout = [{"i": str(pin_id), "x": 0, "y": 0, "w": 6, "h": 6}]
    async with metadata_session() as session:
        await session.execute(
            text(
                "UPDATE dashboards SET layout = CAST(:layout AS jsonb)"
                " WHERE id = :id AND workspace_id = :ws"
            ),
            {"layout": json.dumps(layout), "id": report.id, "ws": workspace_id},
        )
        await session.commit()
    return report.id


def test_kept_answer_lifecycle_versions_dependencies_and_permanent_erase() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        pin = run_db(_create_verified_candidate(workspace_id, dataset_id, user_id))
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}/pins/{pin.id}"

        versions = client.get(f"{base}/versions", headers=headers)
        assert versions.status_code == 200, versions.text
        assert [item["version"] for item in versions.json()] == [1]

        # "Use in report" is gone (RB-5): a report gets a Kept Answer's view
        # through the model's `edit_report`, so the report is made directly here.
        report_id = run_db(_report_with_pin(workspace_id, dataset_id, user_id, pin.id))

        dependencies = client.get(f"{base}/dependencies", headers=headers)
        assert dependencies.status_code == 200, dependencies.text
        assert dependencies.json() == [
            {"report_id": str(report_id), "title": "Orders report"}
        ]

        refused = client.post(f"{base}/archive", headers=headers)
        assert refused.status_code == 409, refused.text
        assert "1 report" in refused.json()["detail"]

        trashed = client.delete(base, headers=headers)
        assert trashed.status_code == 204, trashed.text
        erased = client.delete(f"{base}/permanent", headers=headers)
        assert erased.status_code == 204, erased.text

        report = run_db(get_dashboard(workspace_id, report_id))
        assert report is not None
        assert all(str(item.get("i")) != str(pin.id) for item in report.layout)
    finally:
        run_db(_cleanup_with_reports(workspace_id, user_id))


def test_complete_keep_library_detail_reload_and_group_lifecycle(monkeypatch) -> None:
    from fastapi import HTTPException

    from backend.storage.conversations import (
        AssistantTurnDraft,
        UserTurnDraft,
        append_assistant_turn,
        append_user_turn,
        create_conversation,
    )

    workspace_id, user_id, connection_id, dataset_id = (uuid.uuid4() for _ in range(4))
    run_db(
        _seed_conversation_api(
            workspace_id, user_id, connection_id, dataset_id, role="admin"
        )
    )
    try:

        async def create_source():
            conversation = await create_conversation(workspace_id, dataset_id)
            await append_user_turn(
                workspace_id, conversation.id, UserTurnDraft(content="Compare orders.")
            )
            rows_a, rows_b = [{"value": 42}], [{"value": 7}]
            visuals = [
                {
                    "id": "first",
                    "title": "First metric",
                    "query_id": "q-first",
                    "widget_spec": {
                        "widget": "single_number",
                        "version": 1,
                        "eyebrow": "Metric",
                        "label": "First",
                        "value": "42",
                        "value_key": "value",
                    },
                },
                {
                    "id": "second",
                    "title": "Second metric",
                    "query_id": "q-second",
                    "widget_spec": {
                        "widget": "single_number",
                        "version": 1,
                        "eyebrow": "Metric",
                        "label": "Second",
                        "value": "7",
                        "value_key": "value",
                    },
                },
            ]
            turn = await append_assistant_turn(
                workspace_id,
                conversation.id,
                AssistantTurnDraft(
                    content=(
                        "First prose.\n\n[[visual:first]]\n\n"
                        "Second prose.\n\n[[visual:second]]"
                    ),
                    sql_runs=[
                        {
                            "query_id": "q-first",
                            "sql": "SELECT 42 AS value",
                            "designated": True,
                            "result_sample": rows_a,
                        },
                        {
                            "query_id": "q-second",
                            "sql": "SELECT 7 AS value",
                            "designated": True,
                            "result_sample": rows_b,
                        },
                    ],
                    widget_spec=visuals[0]["widget_spec"],
                    visuals=visuals,
                    thinking_trace=[],
                    state="complete",
                    semantic_layer_version="sl-v1",
                    context_policy_version="context-v1",
                ),
            )
            return conversation, turn

        conversation, turn = run_db(create_source())
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}"
        keep_path = f"{base}/conversations/{conversation.id}/turns/{turn.id}/keep"
        from backend.api.routes import dashboards as dashboard_routes

        create_pin_from_turn = dashboard_routes._create_pin_from_turn

        async def fail_second_child(**kwargs):
            if kwargs.get("visual_id") == "second":
                raise HTTPException(status_code=400, detail="second child failed")
            return await create_pin_from_turn(**kwargs)

        monkeypatch.setattr(
            dashboard_routes, "_create_pin_from_turn", fail_second_child
        )
        failed = client.post(
            keep_path,
            headers=headers,
            json={"scope": "answer"},
        )
        assert failed.status_code == 422

        async def saved_counts():
            async with metadata_session() as session:
                pin_count = await session.scalar(
                    text("SELECT count(*) FROM pins WHERE turn_id = :turn_id"),
                    {"turn_id": turn.id},
                )
                group_count = await session.scalar(
                    text(
                        "SELECT count(*) FROM kept_answer_groups "
                        "WHERE turn_id = :turn_id"
                    ),
                    {"turn_id": turn.id},
                )
                return pin_count, group_count

        assert run_db(saved_counts()) == (0, 0)
        monkeypatch.setattr(
            dashboard_routes, "_create_pin_from_turn", create_pin_from_turn
        )
        from backend.kept_answers.keep import keep_turn

        async def concurrent_keeps():
            return await asyncio.gather(
                keep_turn(
                    workspace_id,
                    user_id=user_id,
                    conversation_id=conversation.id,
                    turn_id=turn.id,
                    scope="answer",
                ),
                keep_turn(
                    workspace_id,
                    user_id=user_id,
                    conversation_id=conversation.id,
                    turn_id=turn.id,
                    scope="answer",
                ),
            )

        concurrent_results = run_db(concurrent_keeps())
        assert (
            concurrent_results[0].kept_answer_id == concurrent_results[1].kept_answer_id
        )
        keep = client.post(keep_path, headers=headers, json={"scope": "answer"})
        assert keep.status_code == 201, keep.text
        receipt = keep.json()
        assert receipt["kind"] == "answer"
        assert receipt["visual_count"] == 2
        assert [item["visual_id"] for item in receipt["items"]] == ["first", "second"]
        repeated = client.post(keep_path, headers=headers, json={"scope": "answer"})
        assert repeated.status_code == 201, repeated.text
        assert repeated.json()["kept_answer_id"] == receipt["kept_answer_id"]

        library = client.get(f"{base}/kept-answers", headers=headers)
        assert library.status_code == 200, library.text
        saved = library.json()["items"]
        assert [item["kind"] for item in saved] == ["answer"]
        detail = client.get(
            f"{base}/kept-answers/{receipt['kept_answer_id']}", headers=headers
        )
        assert detail.status_code == 200, detail.text
        answer = detail.json()
        assert answer["original_markdown"].startswith("First prose.")
        assert answer["source_provenance"]["semantic_layer_version"] == "sl-v1"
        assert answer["source_provenance"]["written_at"] == turn.created_at.isoformat()
        assert [
            item["sql"] for item in answer["source_provenance"]["source_queries"]
        ] == [item["pin"]["sql"] for item in answer["items"]]
        assert [item["visual_id"] for item in answer["items"]] == ["first", "second"]
        assert answer["items"][0]["pin"]["last_result_rows"] == [{"value": 42}]
        assert (
            answer["items"][0]["recipe_version"]["id"]
            == answer["items"][0]["saved_pin_version_id"]
        )

        from backend.api.routes import kept_answers as kept_answers_routes

        async def fake_refresh(_workspace_id, pin_id, *, pool):
            del pool
            succeeded = str(pin_id) == answer["items"][0]["pin_id"]
            return SimpleNamespace(
                status="refreshed" if succeeded else "failed",
                error=None if succeeded else "query failed",
            )

        monkeypatch.setattr(kept_answers_routes, "refresh_pin", fake_refresh)
        refreshed = client.post(
            f"{base}/kept-answers/{receipt['kept_answer_id']}/refresh",
            headers=headers,
        )
        assert refreshed.status_code == 200, refreshed.text
        refresh_body = refreshed.json()
        assert refresh_body["status"] == "partial_failure"
        assert [item["status"] for item in refresh_body["items"]] == [
            "refreshed",
            "failed",
        ]
        assert refresh_body["items"][1]["error"] == "query failed"

        conversation_detail = client.get(
            f"{base}/conversations/{conversation.id}", headers=headers
        )
        assistant = next(
            item
            for item in conversation_detail.json()["turns"]
            if item["id"] == str(turn.id)
        )
        assert assistant["kept_answer_id"] == receipt["kept_answer_id"]
        assert assistant["kept_visual_ids"] == []

        independent = client.post(
            keep_path,
            headers=headers,
            json={"scope": "visual", "visual_id": "first"},
        )
        assert independent.status_code == 201, independent.text
        assert independent.json()["kind"] == "visual"
        assert independent.json()["pin_id"] != answer["items"][0]["pin_id"]
        reloaded = client.get(
            f"{base}/conversations/{conversation.id}", headers=headers
        )
        reloaded_assistant = next(
            item for item in reloaded.json()["turns"] if item["id"] == str(turn.id)
        )
        assert reloaded_assistant["kept_answer_id"] == receipt["kept_answer_id"]
        assert reloaded_assistant["kept_visual_ids"] == ["first"]
        after_independent = client.get(f"{base}/kept-answers", headers=headers)
        assert [item["kind"] for item in after_independent.json()["items"]] == [
            "visual",
            "answer",
        ]

        child_pin_id = answer["items"][0]["pin_id"]
        child_dependencies = client.get(
            f"{base}/pins/{child_pin_id}/dependencies", headers=headers
        )
        assert child_dependencies.status_code == 200, child_dependencies.text
        assert child_dependencies.json() == [
            {
                "title": answer["title"],
                "kind": "answer",
                "kept_answer_id": receipt["kept_answer_id"],
            }
        ]
        child_edit = client.patch(
            f"{base}/pins/{child_pin_id}", headers=headers, json={"title": "Changed"}
        )
        assert child_edit.status_code == 409
        child_delete = client.delete(f"{base}/pins/{child_pin_id}", headers=headers)
        assert child_delete.status_code == 409

        archived = client.post(
            f"{base}/kept-answers/{receipt['kept_answer_id']}/archive", headers=headers
        )
        assert archived.status_code == 200, archived.text
        assert archived.json()["archived_at"] is not None
        unarchived = client.post(
            f"{base}/kept-answers/{receipt['kept_answer_id']}/unarchive",
            headers=headers,
        )
        assert unarchived.status_code == 200, unarchived.text
        assert unarchived.json()["archived_at"] is None
        trashed = client.delete(
            f"{base}/kept-answers/{receipt['kept_answer_id']}", headers=headers
        )
        assert trashed.status_code == 204
        restored = client.post(
            f"{base}/kept-answers/{receipt['kept_answer_id']}/restore", headers=headers
        )
        assert restored.status_code == 200, restored.text
    finally:
        run_db(_cleanup_conversation_api(workspace_id, user_id))


def test_saved_item_union_pagination_is_stable_and_batches_children() -> None:
    workspace_id, user_id, connection_id, dataset_id = (uuid.uuid4() for _ in range(4))
    page_size = 50
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))
    try:

        async def seed_library():
            dataset = await get_dataset(workspace_id, dataset_id)
            assert dataset is not None
            semantic_version = build_semantic_layer_etag(
                schema_version=dataset.schema_version,
                semantic_layer=dataset.semantic_layer,
            )
            child_pins = []
            for index in range(24):
                child_pins.append(
                    await create_pin(
                        workspace_id,
                        PinDraft(
                            dataset_id=dataset_id,
                            conversation_id=None,
                            turn_id=None,
                            title=f"Grouped visual {index}",
                            original_question="How did the metrics change?",
                            sql=f"SELECT {index} AS value",
                            widget_spec={
                                "widget": "single_number",
                                "version": 1,
                                "eyebrow": "Metric",
                                "label": str(index),
                                "value_key": "value",
                            },
                            prose=None,
                            widget_catalog_version="v1",
                            skill_version="answer/v1",
                            created_by=user_id,
                            origin="kept_answer_group",
                            visual_id=f"visual-{index}",
                            semantic_layer_version=semantic_version,
                            context_policy_version="quality-v1",
                        ),
                    )
                )
            standalone = [
                await _create_verified_candidate(workspace_id, dataset_id, user_id)
                for _ in range(53)
            ]
            # Put the tied visual last on page one and the Answer first on page two.
            standalone.sort(key=lambda pin: pin.id, reverse=True)
            group = await create_kept_answer_group(
                workspace_id=workspace_id,
                dataset_id=dataset_id,
                conversation_id=None,
                turn_id=None,
                title="A large saved answer",
                original_question="How did the metrics change?",
                original_markdown="The original answer has 24 visuals.",
                source_provenance={"visual_ids": [f"visual-{n}" for n in range(24)]},
                created_by=user_id,
                group_id=standalone[page_size - 1].id,
                items=[
                    KeptAnswerGroupItemDraft(
                        visual_id=f"visual-{index}",
                        ordinal=index,
                        pin_id=pin.id,
                        saved_pin_version_id=pin.current_version_id,
                    )
                    for index, pin in enumerate(child_pins)
                ],
            )
            tied_time = datetime.fromisoformat("2026-01-01T00:00:00+00:00")
            async with metadata_session() as session:
                await session.execute(
                    text(
                        "UPDATE pins SET created_at = :created_at "
                        "WHERE workspace_id = :ws"
                    ),
                    {"created_at": tied_time, "ws": workspace_id},
                )
                await session.execute(
                    text(
                        "UPDATE kept_answer_groups SET created_at = :created_at "
                        "WHERE workspace_id = :ws"
                    ),
                    {"created_at": tied_time, "ws": workspace_id},
                )
                await session.commit()
            return group

        group = run_db(seed_library())
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}/kept-answers"

        engine = get_engine()
        statements = 0

        def count_statement(*_args):
            nonlocal statements
            statements += 1

        event.listen(engine.sync_engine, "before_cursor_execute", count_statement)
        try:
            broad = client.get(
                f"{base}?dataset_id={dataset_id}&limit=100", headers=headers
            )
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", count_statement)
        assert broad.status_code == 200, broad.text
        broad_body = broad.json()
        assert broad_body["total_count"] == 54
        listing = client.get(
            f"/api/workspaces/{workspace_id}/datasets", headers=headers
        )
        assert listing.status_code == 200
        stats = next(row for row in listing.json() if row["id"] == str(dataset_id))
        assert stats["pin_count"] == broad_body["total_count"]
        assert statements <= 16, (
            f"listing issued {statements} SQL statements for 24 group children"
        )
        group_item = next(
            item for item in broad_body["items"] if item["kind"] == "answer"
        )
        assert len(group_item["items"]) == 24
        assert sum(item["kind"] == "visual" for item in broad_body["items"]) == 53
        assert not {child["pin_id"] for child in group_item["items"]} & {
            item["pin"]["id"]
            for item in broad_body["items"]
            if item["kind"] == "visual"
        }

        collected: list[tuple[str, str]] = []
        cursor = None
        while True:
            query = f"{base}?dataset_id={dataset_id}&limit=7"
            if cursor:
                query += f"&cursor={cursor}"
            page = client.get(query, headers=headers)
            assert page.status_code == 200, page.text
            payload = page.json()
            assert payload["total_count"] == 54
            collected.extend(
                (
                    item["kind"],
                    str(item["id"] if item["kind"] == "answer" else item["pin"]["id"]),
                )
                for item in payload["items"]
            )
            cursor = payload["next_cursor"]
            if cursor is None:
                break
        assert len(collected) == 54
        assert len(set(collected)) == 54
        assert collected[page_size - 1 : page_size + 1] == [
            ("visual", str(group.id)),
            ("answer", str(group.id)),
        ]

        denied = client.get(f"{base}?dataset_id={uuid.uuid4()}", headers=headers)
        assert denied.status_code == 404
        bad_cursor = client.get(f"{base}?cursor=invalid", headers=headers)
        assert bad_cursor.status_code == 400

        archived = client.post(f"{base}/{group.id}/archive", headers=headers)
        assert archived.status_code == 200, archived.text
        default_listing = client.get(
            f"{base}?dataset_id={dataset_id}", headers=headers
        ).json()
        archived_listing = client.get(
            f"{base}?dataset_id={dataset_id}&include_archived=true&limit=100",
            headers=headers,
        ).json()
        assert default_listing["total_count"] == 53
        assert archived_listing["total_count"] == 54
        assert any(item["kind"] == "answer" for item in archived_listing["items"])

        unarchived = client.post(f"{base}/{group.id}/unarchive", headers=headers)
        assert unarchived.status_code == 200, unarchived.text
        deleted = client.delete(f"{base}/{group.id}", headers=headers)
        assert deleted.status_code == 204, deleted.text
        live_listing = client.get(
            f"{base}?dataset_id={dataset_id}", headers=headers
        ).json()
        trash_params = {
            "dataset_id": str(dataset_id),
            "include_deleted": "true",
            "limit": str(page_size),
        }
        trash_listing = client.get(base, params=trash_params, headers=headers).json()
        assert live_listing["total_count"] == 53
        assert trash_listing["total_count"] == 54
        assert trash_listing["items"][-1]["pin"]["id"] == str(group.id)
        assert trash_listing["next_cursor"]
        trash_params["cursor"] = trash_listing["next_cursor"]
        second_page = client.get(base, params=trash_params, headers=headers).json()
        assert len(second_page["items"]) == 4
        assert second_page["next_cursor"] is None
        deleted_group = second_page["items"][0]
        assert deleted_group["kind"] == "answer"
        assert deleted_group["id"] == str(group.id)
        assert deleted_group["soft_deleted_at"] is not None

        foreign_workspace = uuid.uuid4()
        foreign = client.get(
            f"/api/workspaces/{foreign_workspace}/kept-answers", headers=headers
        )
        assert foreign.status_code in {403, 404}

        async def remove_saved_membership():
            async with metadata_session() as session:
                await session.execute(
                    text(
                        "DELETE FROM kept_answer_group_items "
                        "WHERE group_id = :group_id AND visual_id = 'visual-0'"
                    ),
                    {"group_id": group.id},
                )
                await session.commit()

        run_db(remove_saved_membership())
        integrity_client = TestClient(create_app(), raise_server_exceptions=False)
        incomplete = integrity_client.get(base, params=trash_params, headers=headers)
        assert incomplete.status_code == 500
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_archive_listing_refresh_and_unarchive() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        pin = run_db(_create_verified_candidate(workspace_id, dataset_id, user_id))
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}/pins/{pin.id}"
        listing = f"/api/workspaces/{workspace_id}/datasets/{dataset_id}/pins"

        archived = client.post(f"{base}/archive", headers=headers)
        assert archived.status_code == 200, archived.text
        assert archived.json()["archived_at"] is not None
        assert client.get(listing, headers=headers).json() == []
        assert [
            item["id"]
            for item in client.get(
                f"{listing}?include_archived=true", headers=headers
            ).json()
        ] == [str(pin.id)]

        refresh = client.post(f"{base}/refresh", headers=headers)
        assert refresh.status_code == 409, refresh.text

        unarchived = client.post(f"{base}/unarchive", headers=headers)
        assert unarchived.status_code == 200, unarchived.text
        assert unarchived.json()["archived_at"] is None
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_steward_can_review_verify_and_revoke() -> None:
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()
    connection_id = uuid.uuid4()
    dataset_id = uuid.uuid4()
    run_db(_seed(workspace_id, user_id, connection_id, dataset_id))

    try:
        pin = run_db(_create_verified_candidate(workspace_id, dataset_id, user_id))
        client = TestClient(create_app())
        headers = _auth(user_id, workspace_id)
        base = f"/api/workspaces/{workspace_id}/pins/{pin.id}"

        review = client.get(f"{base}/verification", headers=headers)
        assert review.status_code == 200, review.text
        assert review.json()["blocking_reasons"] == []

        verified = client.post(
            f"{base}/verify",
            json={"accepted_paraphrases": ["Total orders"]},
            headers=headers,
        )
        assert verified.status_code == 200, verified.text
        assert verified.json()["verification_status"] == "verified"
        assert verified.json()["accepted_paraphrases"] == ["Total orders"]

        revoked = client.delete(f"{base}/verify", headers=headers)
        assert revoked.status_code == 200, revoked.text
        assert revoked.json()["verification_status"] == "none"
    finally:
        run_db(_cleanup(workspace_id, user_id))


def test_library_cursor_requires_an_aware_timestamp():
    import base64
    import json

    from fastapi import HTTPException

    from backend.api.routes.kept_answers import _decode_cursor

    raw = {
        "created_at": "2026-01-01T00:00:00",
        "id": str(uuid.uuid4()),
        "kind": "answer",
    }
    cursor = base64.urlsafe_b64encode(json.dumps(raw).encode()).decode()
    try:
        _decode_cursor(cursor)
    except HTTPException as error:
        assert error.status_code == 400
    else:
        raise AssertionError("A naive cursor timestamp must be refused")
    raw["created_at"] += "Z"
    assert (
        _decode_cursor(base64.urlsafe_b64encode(json.dumps(raw).encode()).decode())
        is not None
    )
