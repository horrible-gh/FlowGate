"""The testkit works: database, service call, HTTP route, builders and boundary stand-ins."""
import os
import re
import threading
import warnings
from types import SimpleNamespace

import pytest

from flowgate.account.identity.repository import users as users_repository
from flowgate.account.identity.users import admin as user_admin
from flowgate.infra.db.connection import FlowGateStore, get_store
from flowgate.infra.events import publisher
from testkit import ai_lifecycle, db, seed, wait


def test_store_fixture_binds_get_store_to_a_migrated_copy(store, db_path):
    assert get_store() is store
    assert isinstance(store, FlowGateStore)
    assert db_path.is_file()
    assert store.table_exists("users") and store.table_exists("documents")


def test_store_writes_do_not_reach_another_test(store):
    seed.users.create_user(username="left-by-one-test")
    assert users_repository.get_by_username("left-by-one-test") is not None


def test_store_starts_without_rows_of_another_test(store):
    assert users_repository.get_by_username("left-by-one-test") is None


def test_store_can_record_a_cancelled_run_gate(store):
    from flowgate.ai.invoke.repository import ai_run_identity
    from flowgate.flow.card.document_edit.chat import gate

    run_id = ai_run_identity.allocate()
    assert gate.close(run_id, gate.CANCELLED)
    assert gate.closed_reason(run_id) == gate.CANCELLED


def test_store_starts_without_closed_run_gates_of_another_test(store):
    from flowgate.ai.invoke.repository import ai_run_identity
    from flowgate.flow.card.document_edit.chat import gate

    run_id = ai_run_identity.allocate()
    assert gate.closed_reason(run_id) is None


def test_user_service_reads_and_writes_the_test_database(store):
    created = seed.users.create_user(role_id="role_manager")

    listed = user_admin.list_users_for_admin(search=created["username"])

    assert listed["total"] == 1
    assert listed["items"][0]["user_id"] == created["user_id"]


def test_me_route_returns_the_signed_in_user(client, admin_user):
    response = client.get("/auth/me")

    assert response.status_code == 200
    body = response.json()
    assert body["user_id"] == admin_user["user_id"]
    assert body["is_admin"] is True


def test_me_route_rejects_an_anonymous_request(api_client):
    response = api_client().get("/auth/me")

    assert response.status_code == 401


def test_login_with_a_wrong_password_is_refused(api_client, admin_user):
    with pytest.raises(AssertionError, match="login failed"):
        api_client().login(admin_user, password="not-the-password")


def test_project_builder_creates_an_active_project(store, admin_user):
    project = seed.projects.create_project(admin_user, name="Seeded")

    assert project["project_name"] == "Seeded"
    assert project["is_active"] == 1


def test_flow_builder_creates_a_flow_in_the_project(store, admin_user):
    project = seed.projects.create_project(admin_user)

    flow = seed.flows.create_flow(project, title="Seeded flow")

    assert flow["project_id"] == project["project_id"]
    assert flow["group_id"].startswith(project["project_id"] + ".")


def test_document_builder_creates_a_document_in_the_flow(store, admin_user):
    flow = seed.flows.create_flow(seed.projects.create_project(admin_user))

    document = seed.documents.create_document(flow, admin_user, title="Seeded document")

    assert document["group_id"] == flow["group_id"]
    assert document["title"] == "Seeded document"


def test_card_builder_places_cards_on_a_new_flow(store, admin_user):
    flow = seed.flows.create_flow(seed.projects.create_project(admin_user))

    cards = seed.cards.add_cards(flow, admin_user, ["First", "Second"])

    assert len(cards) == 2


def test_clock_drives_row_timestamps(store, clock, admin_user):
    first = seed.projects.create_project(admin_user)
    clock.advance(hours=1)
    second = seed.projects.create_project(admin_user)

    assert first["created_at"] == "2026-01-05T09:00:00+09:00"
    assert second["created_at"] == "2026-01-05T10:00:00+09:00"


@pytest.mark.parametrize("failing, sent", [("CREATE", ["CREATE"]), ("test body", ["CREATE", "DROP"])])
def test_mysql_table_is_dropped_only_after_it_was_created(failing, sent):
    from testkit.seed import infra_db_mysql

    seen = []

    def execute(sql, params=None):
        seen.append(sql.split()[0])
        if seen[-1] == failing:
            raise RuntimeError("the name is taken")

    with pytest.raises(RuntimeError):
        with infra_db_mysql.own_table(SimpleNamespace(execute=execute)):
            raise RuntimeError("the test failed")

    assert seen == sent


def test_storage_root_is_a_folder_of_this_test(storage_root, tmp_path):
    assert storage_root.is_dir()
    assert tmp_path in storage_root.parents
    assert os.environ["FLOWGATE_STORAGE_DIR"] == str(storage_root)


def test_git_remote_is_a_real_bare_repository(git_remote):
    remote = git_remote()
    assert remote.branches() == ["main"]

    remote.git("checkout", "-b", "topic")
    (remote.seed / "topic.txt").write_text("topic\n", encoding="utf-8")
    remote.git("add", "-A")
    remote.git("commit", "-m", "topic")
    remote.git("push", "origin", "topic")

    assert remote.branches() == ["main", "topic"]


def test_event_sink_receives_events_for_its_user(event_sink):
    event_sink.subscribe("user-a")

    publisher.publish_event_threadsafe(publisher.FlowEvent(event_type="sample", payload={}, audience="user-a"))
    publisher.publish_event_threadsafe(publisher.FlowEvent(event_type="other", payload={}, audience="user-b"))

    assert event_sink.types() == ["sample"]


def test_ai_executor_returns_prepared_answers_and_records_requests(ai_executor):
    ai_executor.answer("spawn_failed", "no command")

    first = ai_executor.execute("cli", {"id": "provider"}, "first prompt", {})
    second = ai_executor.execute("api", {"id": "provider"}, "second prompt", {})

    assert ai_executor.installed()
    assert first == ("spawn_failed", "no command")
    assert second == ("started_ok", None)
    assert ai_executor.prompts == ["first prompt", "second prompt"]


def test_wait_until_returns_the_value_once_it_is_truthy():
    values = iter([None, 0, "ready"])

    assert wait.until(lambda: next(values), timeout=1) == "ready"


def test_wait_until_fails_at_the_deadline():
    with pytest.raises(AssertionError, match="not met"):
        wait.until(lambda: False, timeout=0.05)


def test_conversation_builder_creates_a_chat_document(store, admin_user):
    flow = seed.flows.create_flow(seed.projects.create_project(admin_user))

    chat = seed.conversations.create_conversation(flow, admin_user, title="Seeded chat")

    assert chat["type_code"] == "CH" and chat["group_id"] == flow["group_id"]
    assert chat["title"] == "Seeded chat"


def test_worker_token_builder_issues_a_token_bound_to_the_document(store, admin_user):
    from flowgate.account.identity.tokens import service as tokens

    flow = seed.flows.create_flow(seed.projects.create_project(admin_user))
    document = seed.documents.create_document(flow, admin_user)

    issued = seed.tokens.issue_worker_token(document, admin_user, ai_run_id="run-seeded")

    verified = tokens.verify(issued["raw_token"])
    assert verified["doc_ref"] == document["doc_id"] and verified["ai_run_id"] == "run-seeded"


def test_provider_builder_registers_an_enabled_provider_every_project_reaches(store, admin_user):
    from flowgate.account.settings.ai import service as ai_settings

    project = seed.projects.create_project(admin_user)

    provider = seed.providers.register_provider(name="Seeded AI")

    assert provider["enabled"] is True and provider["exec_type"] == "cli"
    assert [row["id"] for row in ai_settings.resolve_effective(project["project_id"])["providers"]] == [provider["id"]]


def test_ai_executor_hold_keeps_an_execution_running_until_release(ai_executor):
    results = []
    worker = threading.Thread(target=lambda: results.append(ai_executor.execute("cli", {"id": "p"}, "held", {})))
    ai_executor.hold()
    worker.start()

    wait.never(lambda: results, duration=0.1)
    ai_executor.release()
    worker.join(5)

    assert results == [("started_ok", None)]


def test_background_work_the_kit_waits_for_has_the_names_the_server_gives():
    for name, path in ai_lifecycle.WORK_THREADS.items():
        source = (db.SERVER_DIR / "flowgate" / path).read_text(encoding="utf-8")
        assert re.search(rf'name=f?"{re.escape(name)}', source), (name, path)


@pytest.mark.parametrize("name", ["token-scratch-sweep", "chat-command-req_1", None])
def test_drain_waits_for_background_work_of_the_server(name):
    entered, go, ended = threading.Event(), threading.Event(), []

    def ensure_worktree():
        entered.set()
        go.wait(10)
        ended.append(True)

    threading.Thread(target=ensure_worktree, name=name, daemon=True).start()
    assert entered.wait(5)
    threading.Timer(0.2, go.set).start()

    ai_lifecycle.drain()

    assert ended == [True]


def test_drain_names_the_work_that_did_not_end_and_does_not_wait_for_it_again():
    go = threading.Event()
    stuck = threading.Thread(target=go.wait, args=(10,), name="command-run-stuck", daemon=True)
    stuck.start()
    try:
        with pytest.warns(RuntimeWarning, match="command-run-stuck"):
            ai_lifecycle.drain(work_limit=0.05)
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            ai_lifecycle.drain(work_limit=0.05)
    finally:
        go.set()
        stuck.join(5)
