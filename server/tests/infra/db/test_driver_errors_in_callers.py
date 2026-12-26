"""Callers that look at the driver's error themselves: a lost race and an exhausted wait must reach them unchanged."""
import pytest

from flowgate.ai.invoke.repository import ai_invoke_paused_chains as paused_chains
from flowgate.delivery.report.repository.tr_self_check_runs import SelfCheckAlreadyRunningError
from flowgate.infra.db import connection
from flowgate.workspace.question import q
from testkit import db, seed
from testkit.fakes import infra_db
from testkit.seed import ai_invoke, delivery_report, workspace_conversation


@pytest.fixture
def flow(storage_root, admin_user):
    return seed.flows.create_flow(seed.projects.create_project(admin_user))


def test_question_container_another_request_made_first_is_used_on_sqlite(store, flow, admin_user):
    document = seed.documents.create_document(flow, admin_user)
    first = infra_db.overtake(store, "questions",
                              lambda: q.ensure_container(document["doc_id"], created_by=admin_user["user_id"]))

    if db.db_kind() == "sqlite":
        assert q.ensure_container(document["doc_id"]) == first[0]
    else:
        # The service names SQLite's error class only; the other drivers' own error comes out as it is.
        with pytest.raises(Exception) as refused:
            q.ensure_container(document["doc_id"])
        assert connection.is_unique_violation(refused.value)
        assert type(refused.value).__module__.split(".")[0] in ("psycopg2", "pymysql")
    assert first[0]["created_by"] == admin_user["user_id"]


def test_turn_another_request_stored_first_under_the_same_key_is_replayed(store, flow, admin_user):
    conversation = seed.conversations.create_conversation(flow, admin_user)

    def send():
        return workspace_conversation.add_user_turn(conversation, admin_user, "hello", key="same-key-000001")

    first = infra_db.overtake(store, "conversation_turns", send)
    second = send()

    assert (first[0]["replayed"], second["replayed"]) == (False, True)
    assert second["turn"]["seq"] == first[0]["turn"]["seq"]


def test_self_check_another_request_started_first_is_named_in_the_refusal(store, flow, admin_user):
    report = seed.documents.create_document(flow, admin_user, type_code="TR")
    first = infra_db.overtake(store, "tr_self_check_runs",
                              lambda: delivery_report.tr_run(flow, report, "pending"))

    with pytest.raises(SelfCheckAlreadyRunningError) as refused:
        delivery_report.tr_run(flow, report, "pending")

    assert refused.value.existing_run_id == first[0]["self_check_run_id"]


def release(row):
    return paused_chains.release_owned(row["group_id"], paused_by=row["paused_by"], paused_at=row["paused_at"],
                                       stop_kind=row["stop_kind"], stop_run_id=row["stop_run_id"])


def test_a_refusal_in_the_driver_ends_with_its_test(store_on):
    """On MySQL the next test gets the same engine: a refusal that stayed would answer that test too."""
    with store_on("sqlalchemy") as store:
        dialect = store._db._engine.dialect
        before = len(dialect.dispatch.do_execute)
        refused = infra_db.refuse_in_driver(store, "SELECT 'refused'", "told by the server")
        with pytest.raises(Exception, match="told by the server"):
            store._fetch_one("SELECT 'refused'")
        assert (len(refused), len(dialect.dispatch.do_execute)) == (1, before + 1)

    assert len(dialect.dispatch.do_execute) == before


@pytest.mark.parametrize("code, superseded", [(1020, True), (1205, False)])
def test_only_the_changed_row_error_code_means_a_lost_release(store, flow, admin_user, code, superseded):
    row = ai_invoke.pause_chain(seed.documents.create_document(flow, admin_user), admin_user)
    infra_db.refuse_in_driver(store, "DELETE FROM ai_invoke_paused_chains", code, "told by the server")

    if superseded:
        answer = release(row)
        assert isinstance(answer, paused_chains.ReleaseSuperseded) and answer.row == row
    else:
        with pytest.raises(Exception, match="told by the server") as refused:
            release(row)
        assert refused.value.args == (code, "told by the server")
    assert paused_chains.get_by_group(flow["group_id"]) == row
