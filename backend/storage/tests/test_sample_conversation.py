"""The starter Conversation is a regular, replayable Answer without a model call."""

import uuid
from collections.abc import Callable

import pytest
from sqlalchemy import text

from backend.evaluation.model_check.data import quoted_relation
from backend.evaluation.model_check.ids import MODEL_CHECK_SCHEMA
from backend.kept_answers.visual_view import select_answer_visuals
from backend.shared.db import metadata_session
from backend.shared.errors import SampleDataError
from backend.shared.jsonable import json_safe
from backend.storage import conversations, sample_conversation
from backend.storage.sample_conversation import provision_sample_conversation
from backend.storage.sample_daily_kpis import provision_sample_daily_kpis
from backend.storage.sample_ids import daily_kpis_dataset_id
from backend.storage.tests.test_sample_daily_kpis import run_db
from backend.storage.tests.test_sample_daily_kpis import workspaces as workspaces


def test_sample_answer_matches_installed_data(
    workspaces: Callable[[], tuple[uuid.UUID, uuid.UUID]],
) -> None:
    ws, admin = workspaces()
    ds = daily_kpis_dataset_id(ws)
    run_db(provision_sample_daily_kpis(ws))
    (conversation,) = run_db(conversations.list_for_dataset(ws, ds, user_id=admin))
    assert conversation.title and "(sample)" in conversation.title
    question, answer = run_db(conversations.list_turns(ws, conversation.id))
    assert (question.sequence, question.role, question.state) == (0, "user", "complete")
    assert question.content and "July" in question.content
    assert (answer.sequence, answer.role, answer.state) == (1, "assistant", "complete")
    assert answer.content and "synthetic" in answer.content
    assert answer.semantic_layer_version
    (selection,) = select_answer_visuals(answer)
    assert selection.visual_id == "answer" and selection.decision.eligible
    assert answer.visuals and answer.widget_spec
    (visual,) = answer.visuals
    (run,) = answer.sql_runs
    assert visual["widget_spec"] == answer.widget_spec
    assert answer.widget_spec["widget"] == "ranked_breakdown"
    assert visual["query_id"] == run["query_id"] == selection.query_id
    assert visual["sql"] == run["sql"]

    async def verify_results() -> None:
        async with metadata_session() as session:
            result = await session.execute(text(str(run["sql"])))
            rows = [dict(row) for row in result.mappings()]
            assert run["result_rows"] == json_safe(rows)
            assert run["row_count"] == len(rows)
            assert answer.content and rows[0]["operator"] in answer.content
            totals = await session.execute(
                text(
                    "SELECT SUM(cpa + rs + sls + adj) "
                    f"FROM {quoted_relation(MODEL_CHECK_SCHEMA)} "
                    "WHERE date >= '2026-07-01' AND date < '2026-09-01' "
                    "GROUP BY date_trunc('month', date)"
                )
            )
            july_and_august = totals.scalars().all()
            assert len(july_and_august) == 2
            for total in july_and_august:
                assert f"${total:,.2f}" in answer.content
            assert (
                await session.scalar(
                    text("SELECT count(*) FROM llm_calls WHERE workspace_id = :ws"),
                    {"ws": ws},
                )
                == 0
            )

    run_db(verify_results())


def test_reprovision_preserves_turns_archive_and_deletion(
    workspaces: Callable[[], tuple[uuid.UUID, uuid.UUID]],
) -> None:
    ws, _ = workspaces()
    ds = daily_kpis_dataset_id(ws)
    run_db(provision_sample_daily_kpis(ws))
    (original,) = run_db(conversations.list_for_dataset(ws, ds))
    turns = run_db(conversations.list_turns(ws, original.id))
    assert run_db(
        conversations.set_archived(ws, original.id, dataset_id=ds, archived=True)
    )
    run_db(provision_sample_daily_kpis(ws))
    (kept,) = run_db(conversations.list_for_dataset(ws, ds, include_archived=True))
    assert kept.id == original.id and kept.archived_at is not None
    assert run_db(conversations.list_turns(ws, kept.id)) == turns
    assert run_db(conversations.soft_delete(ws, kept.id, dataset_id=ds))
    assert run_db(provision_sample_conversation(ws, ds)) == kept.id
    assert not run_db(conversations.list_for_dataset(ws, ds))
    assert run_db(provision_sample_conversation(uuid.uuid4(), ds)) is None


def test_chart_failure_rolls_back_conversation(
    workspaces: Callable[[], tuple[uuid.UUID, uuid.UUID]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws, _ = workspaces()
    ds = daily_kpis_dataset_id(ws)
    with monkeypatch.context() as patch:
        patch.setattr(sample_conversation, "widget_from_result", lambda *_args: None)
        with pytest.raises(SampleDataError, match="chart"):
            run_db(provision_sample_daily_kpis(ws))
    assert not run_db(conversations.list_for_dataset(ws, ds))
    assert run_db(provision_sample_conversation(ws, ds)) is not None


def test_null_august_leader_raises_typed_error() -> None:
    with pytest.raises(SampleDataError, match="no data"):
        sample_conversation._answer(
            [{"operator": "Goldline", "august": None, "july": "100.00"}]
        )
