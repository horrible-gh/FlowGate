"""F172-30: a chat takes the test card actions through the same routes and the same judgement as the person who
called it; reading-mode chats only view, and only an edit-mode chat edits a test asset."""
import hashlib

import pytest

from testkit import seed
from testkit.seed import delivery_verify
from testkit.seed import help as help_seed

MANUAL_PASS = [{"case_id": "TC-001", "status": "PASS"}]
ASSET = "tests/data/sample.json"
EMPTY_HASH = hashlib.sha256(b"{}\n").hexdigest()


@pytest.fixture
def chat(api_client, flow, admin_user):
    """``chat(mode, user)`` -> the AI of a new chat of the Flow called by ``user`` (the administrator by default)."""
    def make(mode="execute", user=None):
        return api_client(token=help_seed.chat_token(flow, user or admin_user, mode=mode))

    return make


def upload(client, doc):
    return client.post(f"/api/v1/documents/{doc['doc_id']}/test-spec/cases/TC-001/evidence",
                       files={"file": ("out.txt", b"hello\n", "text/plain")}, data={"kind": "output", "attempt": "1"})


def newest_run(doc_id):
    from flowgate.delivery.verify.repository import ts_runs
    return ts_runs.latest_spec_run(doc_id)


def shown_name(user):
    """The name a person is shown under (the user record, as a person's ``result_by``)."""
    from flowgate.delivery.verify.runs import spec
    return spec.human_result_by(user["user_id"])["name"] or user["user_id"]


def report_text(tsr_doc_id):
    from flowgate.delivery.verify.runs.run_state import _read_doc_content
    from flowgate.workspace.document.repository import documents as stored
    return _read_doc_content(stored.get_by_id(tsr_doc_id))


def test_an_execute_chat_records_a_result_as_the_person_who_called_it(chat, spec_ts, admin_user):
    client = chat()

    uploaded = upload(client, spec_ts)
    response = client.post("/api/v1/documents/test-results", json={"doc_id": spec_ts["doc_id"], "results": MANUAL_PASS})

    assert uploaded.status_code == 201, uploaded.text
    assert response.status_code == 201, response.json()
    assert response.json()["overall"] == "PASS"
    run = newest_run(spec_ts["doc_id"])
    assert run["triggered_via"] == "chat" and run["runner_id"] == admin_user["user_id"]


def test_a_result_for_an_automated_case_is_refused_to_a_chat_as_to_the_card_ai(chat, api_client, worker_token, auto_ts):
    body = {"doc_id": auto_ts["doc_id"], "results": [{"case_id": "TC-002", "status": "PASS"}]}

    responses = [chat().post("/api/v1/documents/test-results", json=body),
                 api_client(token=worker_token(auto_ts, "test_run")).post("/api/v1/documents/test-results", json=body)]

    assert [response.status_code for response in responses] == [422, 422], [r.json() for r in responses]
    assert responses[0].json() == responses[1].json() == {"case_id": "TC-002", "error": "exit_zero_required"}
    assert newest_run(auto_ts["doc_id"]) is None


@pytest.mark.parametrize("path", ["test-spec/runs", "test-spec/cases/TC-001/run"])
def test_a_run_by_an_execute_chat_answers_as_a_run_by_the_person(chat, client, spec_ts, path):
    url = f"/api/v1/documents/{spec_ts['doc_id']}/{path}"

    by_chat, by_person = chat().post(url), client.post(url)

    assert by_chat.status_code == by_person.status_code == 422
    assert by_chat.json() == by_person.json()


def test_an_execute_chat_cancels_a_run(chat, client, legacy_ts, source_mirror):
    started = client.post("/api/v1/documents/test-run", json={"doc_id": legacy_ts["doc_id"]})
    assert started.status_code == 202, started.json()

    response = chat().post(f"/api/v1/documents/test-run/{started.json()['run_id']}/cancel")

    assert response.status_code == 200, response.json()
    assert response.json()["status"] == "cancelled"


def test_an_execute_chat_adds_and_resolves_a_remark(chat, spec_ts):
    client = chat()

    added = client.post(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/cases/TC-001/remarks", json={"text": "unclear"})
    resolved = client.patch(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/remarks/{added.json()['remark']['remark_id']}",
                            json={"state": "resolved"})

    assert added.status_code == 201, added.json()
    assert added.json()["remark"]["author"]["kind"] == "ai"
    assert resolved.status_code == 200 and resolved.json()["remark"]["state"] == "resolved"


def test_a_reading_chat_views_and_does_not_write(chat, spec_ts, error_of):
    reader = chat("read")
    doc_id = spec_ts["doc_id"]

    writes = [
        reader.post("/api/v1/documents/test-results", json={"doc_id": doc_id, "results": MANUAL_PASS}),
        reader.post("/api/v1/documents/test-results", json={"doc_id": doc_id, "overall_comment": "all good"}),
        reader.post(f"/api/v1/documents/{doc_id}/test-spec/runs"),
        reader.post(f"/api/v1/documents/{doc_id}/test-spec/cases/TC-001/run"),
        reader.post(f"/api/v1/documents/{doc_id}/test-spec/cases/TC-001/remarks", json={"text": "a"}),
        upload(reader, spec_ts),
    ]

    for response in writes:
        assert response.status_code == 403 and error_of(response) == "chat_read_mode_forbidden", response.text
    assert reader.get(f"/api/v1/documents/{doc_id}/test-spec/remarks").status_code == 200
    assert reader.get(f"/api/v1/documents/{doc_id}/test-spec/evidence").status_code == 200
    assert newest_run(doc_id) is None


def test_a_reading_chat_cannot_cancel(chat, client, legacy_ts, source_mirror, error_of):
    started = client.post("/api/v1/documents/test-run", json={"doc_id": legacy_ts["doc_id"]})

    response = chat("read").post(f"/api/v1/documents/test-run/{started.json()['run_id']}/cancel")

    assert response.status_code == 403 and error_of(response) == "chat_read_mode_forbidden"


def test_assets_are_viewed_by_every_chat_and_edited_only_in_edit_mode(chat, asset_ts, source_mirror, error_of):
    url = f"/api/v1/documents/{asset_ts['doc_id']}/test-spec/assets"
    change = {"expected_hash": EMPTY_HASH, "content": '{"a": 1}\n'}

    for mode in ("read", "execute"):
        client = chat(mode)
        assert client.get(url).status_code == 200
        assert client.get(f"{url}/{ASSET}").status_code == 200
        refused = client.put(f"{url}/{ASSET}", json=change)
        assert refused.status_code == 403 and error_of(refused) == "chat_read_mode_forbidden"
    edited = chat("edit").put(f"{url}/{ASSET}", json=change)

    assert edited.status_code == 200, edited.json()
    assert (source_mirror / ASSET).read_text(encoding="utf-8") == '{"a": 1}\n'


def test_a_chat_is_refused_what_the_person_who_called_it_may_not_do(api_client, flow, project, admin_user, asset_ts, error_of):
    from flowgate.workspace.document.repository import documents as stored
    from testkit.seed import conversations

    viewer = seed.users.create_user(project_roles=[{"project_id": project["project_id"], "role_id": "role_viewer"}])
    chat_doc = stored.get_by_id(conversations.create_conversation(flow, admin_user)["doc_id"])
    url = f"/api/v1/documents/{asset_ts['doc_id']}/test-spec/assets"

    by_chat = api_client(token=help_seed.issue(chat_doc, viewer, scope="chat")).get(url)
    by_person = api_client(viewer).get(url)

    assert by_chat.status_code == by_person.status_code == 403
    assert error_of(by_chat) == error_of(by_person) == "permission_denied"


def test_a_chat_does_not_reach_a_scenario_of_another_project(chat, admin_user, storage_root, error_of):
    other_flow = seed.flows.create_flow(seed.projects.create_project(admin_user))
    other = delivery_verify.create_ts(other_flow, admin_user, delivery_verify.SPEC_BODY, title="Other")

    response = chat().get(f"/api/v1/documents/{other['doc_id']}/test-spec/remarks")

    assert response.status_code == 403 and error_of(response) == "permission_denied"


# --- F172-30 rework: the run actually admitted, the comment saved, evidence read, and the path shown -------------------

@pytest.mark.parametrize("path", ["test-spec/runs", "test-spec/cases/TC-002/run"])
def test_an_execute_chat_starts_a_run_recorded_as_the_person_who_called_it(chat, auto_ts, admin_user, path):
    from flowgate.delivery.verify.repository import ts_runs

    response = chat().post(f"/api/v1/documents/{auto_ts['doc_id']}/{path}")

    assert response.status_code == 202, response.json()
    body = response.json()
    assert body["ok"] is True and body["doc_id"] == auto_ts["doc_id"] and body["run_id"]
    assert body["status"] == "running" and body["selected_case_ids"] == ["TC-002"]
    run = ts_runs.get_run(body["run_id"])
    assert run["triggered_via"] == "chat" and run["runner_id"] == admin_user["user_id"]


def test_the_run_history_names_the_chat_and_the_person_who_called_it(chat, client, auto_ts, admin_user):
    started = chat().post(f"/api/v1/documents/{auto_ts['doc_id']}/test-spec/runs")
    assert started.status_code == 202, started.json()

    view = client.get(f"/api/v1/documents/{auto_ts['doc_id']}/test-document")

    assert view.status_code == 200, view.text
    [shown] = [run for run in view.json()["run_history"] if run["run_id"] == started.json()["run_id"]]
    assert shown["triggered_via"] == "chat"
    assert shown["chat_caller"] == {"id": admin_user["user_id"], "name": shown_name(admin_user)}


def test_a_run_by_the_person_names_no_chat(client, auto_ts):
    started = client.post(f"/api/v1/documents/{auto_ts['doc_id']}/test-spec/runs")
    assert started.status_code == 202, started.json()

    history = client.get(f"/api/v1/documents/{auto_ts['doc_id']}/test-document").json()["run_history"]

    assert history and all("chat_caller" not in run for run in history)


def test_an_execute_chat_saves_the_overall_comment_under_the_person_who_called_it(chat, client, spec_ts, admin_user):
    from flowgate.delivery.verify.runs import service
    recorded = client.post("/api/v1/documents/test-results", json={"doc_id": spec_ts["doc_id"], "results": MANUAL_PASS})
    assert recorded.status_code == 201, recorded.json()

    response = chat().post("/api/v1/documents/test-results",
                           json={"doc_id": spec_ts["doc_id"], "overall_comment": "seen from the chat"})

    assert response.status_code == 200, response.json()
    body = response.json()
    by = body["overall_comment_by"]
    assert body["overall_comment"] == "seen from the chat"
    assert by["kind"] == "ai" and by["via"] == "chat" and by["at"]
    assert by["id"] == admin_user["user_id"] and by["name"] == shown_name(admin_user)
    run = newest_run(spec_ts["doc_id"])
    # The record keeps where it came from (the person's own entry); the comment carries its own writer.
    assert run["run_id"] == recorded.json()["run_id"] and run["triggered_via"] == "ui"
    assert service.scenario_report(spec_ts["doc_id"], [], None)["overall_comment_by"] == by
    assert f"채팅에서 ({shown_name(admin_user)}) 저장" in report_text(body["tsr_doc_id"])


def test_a_result_recorded_by_a_chat_names_it_in_the_report(chat, spec_ts, admin_user):
    client = chat()
    assert upload(client, spec_ts).status_code == 201

    response = client.post("/api/v1/documents/test-results", json={"doc_id": spec_ts["doc_id"], "results": MANUAL_PASS})

    assert response.status_code == 201, response.json()
    assert f"> 경로: 채팅에서 ({shown_name(admin_user)})" in report_text(response.json()["tsr_doc_id"])


def test_a_result_recorded_by_the_person_names_no_chat_in_the_report(client, spec_ts):
    response = client.post("/api/v1/documents/test-results", json={"doc_id": spec_ts["doc_id"], "results": MANUAL_PASS})

    assert response.status_code == 201, response.json()
    assert "채팅에서" not in report_text(response.json()["tsr_doc_id"])


@pytest.mark.parametrize("mode", ["read", "execute"])
def test_a_chat_previews_and_downloads_evidence_as_the_person(chat, client, spec_ts, mode):
    assert upload(client, spec_ts).status_code == 201
    reader = chat(mode)
    base = f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/evidence"

    listed = reader.get(base)
    key = listed.json()["attachments"][0]["key"]
    preview, by_person = reader.get(f"{base}/{key}/preview"), client.get(f"{base}/{key}/preview")
    download = reader.get(f"{base}/{key}/download")

    assert listed.status_code == 200 and listed.json() == client.get(base).json()
    assert preview.status_code == by_person.status_code == 200
    assert preview.json() == by_person.json() == {"kind": "text", "text": "hello"}
    assert download.status_code == 200 and download.content == b"hello\n"


class _Gone:
    """The route's own reads of the target answer nothing: the target is gone after the access check passed it."""

    @staticmethod
    def get_by_id(_doc_id):
        return None

    @staticmethod
    def get_run(_run_id):
        return None


def test_a_card_token_out_of_scope_is_refused_before_the_route_reads_its_target(
        api_client, worker_token, chat, client, spec_ts, legacy_ts, source_mirror, monkeypatch, error_of):
    """Results, cancel and test assets refused a card token before reading the document or run; a target the route
    cannot read does not turn that refusal into a 404. (The access boundary answers a target missing before the route
    with 404 to every caller; this is the route's own order once the request reaches it.)"""
    from flowgate.delivery.verify.runs import routes
    started = client.post("/api/v1/documents/test-run", json={"doc_id": legacy_ts["doc_id"]})
    assert started.status_code == 202, started.json()
    run_id, doc_id = started.json()["run_id"], spec_ts["doc_id"]
    edit_token = api_client(token=worker_token(spec_ts, "edit"))
    run_token = api_client(token=worker_token(spec_ts, "test_run"))
    assets = f"/api/v1/documents/{doc_id}/test-spec/assets"
    monkeypatch.setattr(routes, "db_docs", _Gone)
    monkeypatch.setattr(routes, "db_test_runs", _Gone)

    responses = {
        "result_other_scope": edit_token.post("/api/v1/documents/test-results", json={"doc_id": doc_id, "results": MANUAL_PASS}),
        "result_other_doc": run_token.post("/api/v1/documents/test-results",
                                           json={"doc_id": legacy_ts["doc_id"], "overall_comment": "x"}),
        "cancel": run_token.post(f"/api/v1/documents/test-run/{run_id}/cancel"),
        "assets": run_token.get(assets),
        "asset": run_token.get(f"{assets}/{ASSET}"),
        "asset_edit": run_token.put(f"{assets}/{ASSET}", json={"expected_hash": EMPTY_HASH, "content": "{}\n"}),
    }
    by_chat = chat()

    assert {name: (r.status_code, error_of(r)) for name, r in responses.items()} == {
        "result_other_scope": (403, "test_run_scope_forbidden"),
        "result_other_doc": (403, "test_run_scope_forbidden"),
        "cancel": (403, "user_session_required"),
        "assets": (403, "user_session_required"),
        "asset": (403, "user_session_required"),
        "asset_edit": (403, "user_session_required"),
    }
    # A chat (as a person) is judged on the target, so the route answers that it is missing.
    assert error_of(by_chat.post("/api/v1/documents/test-results", json={"doc_id": doc_id, "results": MANUAL_PASS})) == "doc_not_found"
    assert error_of(by_chat.post(f"/api/v1/documents/test-run/{run_id}/cancel")) == "run_not_found"
    assert error_of(by_chat.get(assets)) == "doc_not_found"


def test_the_report_names_a_chat_record_and_a_chat_comment(admin_user):
    from flowgate.delivery.verify.runs import spec
    name = shown_name(admin_user)
    summary = {"overall": "PASS", "counts": {"total": 0}}
    common = {"doc": {"doc_id": "TS-1"}, "rows": [], "summary": summary, "unmapped": [], "conflicts": [], "title": "T"}
    by_chat = {"run_id": "r", "triggered_via": "chat", "runner_id": admin_user["user_id"]}

    chat_report = spec.render_report_markdown(run=by_chat, overall_comment="ok", locale="ko",
                                              overall_comment_by={"kind": "ai", "via": "chat", "id": admin_user["user_id"], "name": name},
                                              **common)
    person_report = spec.render_report_markdown(run={"run_id": "r", "triggered_via": "ui", "runner_id": admin_user["user_id"]},
                                                overall_comment="ok", overall_comment_by={"kind": "human", "name": name}, **common)
    pending = spec.render_pending_report_markdown(doc={"doc_id": "TS-1"}, run=by_chat, cases=[], selected_case_ids=[],
                                                  title="T", locale="en")

    assert f"> 경로: 채팅에서 ({name})" in chat_report and f"— 채팅에서 ({name}) 저장" in chat_report
    assert "채팅에서" not in person_report
    assert f"> Through: chat ({name})" in pending
