"""Test card scenario API (F198-4 design 5.1): the API alone secures, registers, runs, reviews and runs again;
who may call it; and every route answering."""
import pytest

from flowgate.delivery.verify.repository import scenario_store, ts_runs
from flowgate.flow.card.scenario import service
from flowgate.workspace.document.repository import documents
from flowgate.workspace.project.repository import groups
from testkit import seed
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401 -- fixtures
from testkit.seed import flow_card, tokens

CODE = {"check_method": "code", "run_command": "pytest -q tests/test_a.py", "expected": "exit 0"}
MANUAL = {"check_method": "manual", "checker": "ai", "procedure": "open the page", "expected": "a list"}


def _case(label, definition, **more):
    return {"case_label": label, "title": label, **definition, **more}


@pytest.fixture
def flow(card_flow):
    return card_flow


@pytest.fixture
def card(flow, admin_user):
    return flow_card.test_card(flow, admin_user)


@pytest.fixture
def scenario(flow, card, admin_user):
    row, made = service.ensure_scenario(flow["group_id"], card["node_key"], by=admin_user["user_id"])
    assert made
    return row


@pytest.fixture
def outsider_client(api_client, store):
    return api_client(seed.users.create_user())


def test_the_api_alone_secures_registers_runs_reviews_and_runs_again(flow, card, admin_user, api_client):
    client = api_client(admin_user)
    made = client.post(f"/api/v1/flows/{flow['group_id']}/nodes/{card['node_key']}/test-scenario", json={})
    assert made.status_code == 201, made.text
    scenario_id = made.json()["scenario"]["scenario_id"]
    again = client.post(f"/api/v1/flows/{flow['group_id']}/nodes/{card['node_key']}/test-scenario", json={})
    assert again.status_code == 200 and again.json()["scenario"]["scenario_id"] == scenario_id

    added = client.post(f"/api/v1/test-scenarios/{scenario_id}/cases",
                        json={"cases": [_case("TC-001", MANUAL), _case("TC-002", CODE)]})
    assert added.status_code == 201, added.text
    manual_id, code_id = (case["case_id"] for case in added.json()["cases"])

    started = client.post(f"/api/v1/test-cases/{manual_id}/runs", json={}, headers={"Idempotency-Key": "k-1"})
    assert started.status_code == 202, started.text
    first = started.json()["runs"][0]["exec_id"]
    replay = client.post(f"/api/v1/test-cases/{manual_id}/runs", json={}, headers={"Idempotency-Key": "k-1"})
    assert replay.json()["runs"][0]["exec_id"] == first
    recorded = client.post(f"/api/v1/test-case-runs/{first}/result",
                           json={"state": "done", "outcome": "pass", "actual": "a list"})
    assert recorded.status_code == 200, recorded.text

    code_run = client.post(f"/api/v1/test-cases/{code_id}/runs", json={}).json()["runs"][0]["exec_id"]
    refused = client.post(f"/api/v1/test-case-runs/{code_run}/result", json={"state": "done", "outcome": "pass"})
    assert refused.status_code == 409 and refused.json()["error"] == service.CODE_CASE_SERVER_ONLY
    assert client.post(f"/api/v1/test-case-runs/{code_run}/cancel").json()["run"]["state"] == "cancelled"

    reviewed = client.post(f"/api/v1/test-scenarios/{scenario_id}/reviews", json={"results": [
        {"case_id": manual_id, "exec_id": first, "verdict": "pass"},
        {"case_id": code_id, "exec_id": None, "verdict": "fail"}]})
    assert reviewed.status_code == 200, reviewed.text
    view = {case["case_id"]: case["current"] for case in
            client.get(f"/api/v1/test-scenarios/{scenario_id}").json()["cases"]}
    assert view[manual_id]["review_result"] == "pass" and view[code_id]["review_result"] == "fail_no_run"

    rerun = client.post(f"/api/v1/test-cases/{manual_id}/runs", json={})
    assert rerun.status_code == 202, rerun.text
    second = rerun.json()["runs"][0]["exec_id"]
    view = {case["case_id"]: case["current"] for case in
            client.get(f"/api/v1/test-scenarios/{scenario_id}").json()["cases"]}
    assert second != first and view[manual_id]["exec_id"] == second
    assert view[manual_id]["review_result"] == "waiting"
    history = client.get(f"/api/v1/test-cases/{manual_id}/reviews").json()["reviews"]
    assert [(row["exec_id"], row["verdict"]) for row in history] == [(first, "pass")]
    assert [run["exec_id"] for run in client.get(f"/api/v1/test-cases/{manual_id}/runs").json()["runs"]] == [
        first, second]


def test_a_review_token_reads_reviews_and_registers_cases_but_removes_none(scenario, admin_user, api_client,
                                                                           outsider_client):
    anchor = documents.get_by_id(scenario["anchor_doc_id"])
    review = api_client(token=tokens.issue_worker_token(anchor, admin_user, action_scope="review")["raw_token"])

    assert review.get(f"/api/v1/test-scenarios/{scenario['scenario_id']}").status_code == 200
    written = review.post(f"/api/v1/test-scenarios/{scenario['scenario_id']}/cases",
                          json={"cases": [_case("TC-001", MANUAL)]})
    assert written.status_code == 201, written.text
    case_id = written.json()["cases"][0]["case_id"]
    changed = review.patch(f"/api/v1/test-cases/{case_id}", json={"expected": "two rows",
                                                                    "expected_definition_version": 1})
    assert changed.status_code == 200 and changed.json()["case"]["definition_version"] == 2, changed.text
    removed = review.post(f"/api/v1/test-cases/{case_id}/remove")
    assert removed.status_code == 403 and removed.json()["error"] == "case_remove_card_forbidden", removed.text
    assert [case["case_id"] for case in scenario_store.list_cases(scenario["scenario_id"])] == [case_id]
    assert review.post(f"/api/v1/flows/{scenario['flow_id']}/nodes/{scenario['node_key']}/test-scenario",
                       json={}).status_code == 403
    assert outsider_client.get(f"/api/v1/test-scenarios/{scenario['scenario_id']}").status_code == 403
    assert review.get(f"/api/v1/test-scenarios/{scenario['scenario_id']}/removed-cases").status_code == 200
    assert outsider_client.get(f"/api/v1/test-scenarios/{scenario['scenario_id']}/removed-cases").status_code == 403

    # the case it registered because the scenario lacked it takes its remark (no verdict: it has no run yet), like a
    # case that is itself wrong; the remark is open until it is resolved once answered
    remark = review.post(f"/api/v1/test-cases/{case_id}/remarks", json={"text": "needed: the list must be sorted"})
    assert remark.status_code == 201, remark.text
    assert remark.json()["remark"]["author"]["kind"] == "ai"
    assert service.open_remark_case_ids(scenario) == {case_id}
    resolved = review.patch(f"/api/v1/test-case-remarks/{remark.json()['remark']['remark_id']}",
                            json={"state": "resolved"})
    assert resolved.status_code == 200 and resolved.json()["remark"]["state"] == "resolved"
    assert service.open_remark_case_ids(scenario) == set()
    assert outsider_client.post(f"/api/v1/test-cases/{case_id}/remarks", json={"text": "a"}).status_code == 403


def test_an_execution_token_removes_no_case_a_person_does(scenario, admin_user, api_client):
    case, = service.register_cases(scenario, [_case("TC-001", MANUAL)], by="ai")
    anchor = documents.get_by_id(scenario["anchor_doc_id"])
    worker = api_client(token=tokens.issue_worker_token(anchor, admin_user, action_scope="test_run")["raw_token"])

    refused = worker.post(f"/api/v1/test-cases/{case['case_id']}/remove")

    assert refused.status_code == 403 and refused.json()["error"] == "case_remove_card_forbidden", refused.text
    assert scenario_store.get_case(case["case_id"])["state"] == "active"
    # a card token is refused before the case is looked up: 403, not a 404 about a case it may not remove
    for scope in ("test_run", "review"):
        card = api_client(token=tokens.issue_worker_token(anchor, admin_user, action_scope=scope)["raw_token"])
        missing = card.post("/api/v1/test-cases/tsc_missing/remove")
        assert missing.status_code == 403 and missing.json()["error"] == "case_remove_card_forbidden", missing.text
    assert api_client(admin_user).post("/api/v1/test-cases/tsc_missing/remove").status_code == 404
    removed = api_client(admin_user).post(f"/api/v1/test-cases/{case['case_id']}/remove")
    assert removed.status_code == 200 and removed.json()["case"]["state"] == "removed", removed.text


def test_an_execution_token_runs_no_judged_case_again_a_person_does(scenario, admin_user, api_client):
    judged, left = service.register_cases(scenario, [_case("TC-001", MANUAL), _case("TC-002", MANUAL)], by="ai")
    person = api_client(admin_user)
    run = person.post(f"/api/v1/test-cases/{judged['case_id']}/runs", json={}).json()["runs"][0]["exec_id"]
    done = person.post(f"/api/v1/test-case-runs/{run}/result", json={"state": "done", "outcome": "fail", "actual": "-"})
    assert done.status_code == 200, done.text
    reviewed = person.post(f"/api/v1/test-scenarios/{scenario['scenario_id']}/reviews", json={"results": [
        {"case_id": judged["case_id"], "exec_id": run, "verdict": "fail"}]})
    assert reviewed.status_code == 200, reviewed.text
    anchor = documents.get_by_id(scenario["anchor_doc_id"])
    worker = api_client(token=tokens.issue_worker_token(anchor, admin_user, action_scope="test_run")["raw_token"])
    several = f"/api/v1/test-scenarios/{scenario['scenario_id']}/runs"

    for refused in (worker.post(f"/api/v1/test-cases/{judged['case_id']}/runs", json={}),
                    worker.post(several, json={"case_ids": [judged["case_id"], left["case_id"]]})):
        assert refused.status_code == 409, refused.text
        assert refused.json() == {"error": service.CASE_ALREADY_JUDGED, "case_ids": [judged["case_id"]]}
    opened = worker.post(several, json={"open_cases": True})

    assert [row["case_id"] for row in opened.json()["runs"]] == [left["case_id"]], opened.text
    assert [row["exec_id"] for row in scenario_store.list_runs(judged["case_id"])] == [run]
    assert person.post(f"/api/v1/test-cases/{judged['case_id']}/runs", json={}).status_code == 202


def test_broken_text_from_a_card_token_is_refused_before_anything_is_stored(scenario, admin_user, api_client):
    anchor = documents.get_by_id(scenario["anchor_doc_id"])
    worker = api_client(token=tokens.issue_worker_token(anchor, admin_user, action_scope="test_run")["raw_token"])

    sent = worker.post(f"/api/v1/test-scenarios/{scenario['scenario_id']}/cases",
                       json={"cases": [_case("TC-001", MANUAL, title="???? ??? ????")]})

    assert sent.status_code == 422 and sent.json()["error"] == "encoding_corrupted", sent.text
    assert scenario_store.list_cases(scenario["scenario_id"]) == []


def test_a_review_token_judges_with_no_note_and_a_note_sent_is_dropped_unread(scenario, admin_user, api_client):
    """A verdict keeps no note (a fail's reason is a remark): the review AI's verdict needs none, and a note it still
    sends (broken text, or not text at all) is dropped before the encoding gate: neither refused nor stored. The rest
    of the body is still gated."""
    bare, broken, odd = service.register_cases(
        scenario, [_case("TC-001", MANUAL), _case("TC-002", MANUAL), _case("TC-003", MANUAL)], by="ai")
    anchor = documents.get_by_id(scenario["anchor_doc_id"])
    review = api_client(token=tokens.issue_worker_token(anchor, admin_user, action_scope="review")["raw_token"])
    path = f"/api/v1/test-scenarios/{scenario['scenario_id']}/reviews"

    without = review.post(path, json={"results": [{"case_id": bare["case_id"], "exec_id": None, "verdict": "fail"}]})
    noted = review.post(path, json={"results": [
        {"case_id": broken["case_id"], "exec_id": None, "verdict": "fail", "note": "???? ??? ????"},
        {"case_id": odd["case_id"], "exec_id": None, "verdict": "fail", "note": {"why": ["not", "text"]}}]})
    gated = review.post(path, json={"results": [{"case_id": bare["case_id"], "exec_id": None, "verdict": "fail"}],
                                    "review_round_ref": "???? ??? ????"})

    assert without.status_code == 200, without.text
    assert noted.status_code == 200, noted.text
    assert [row["note"] for row in without.json()["reviews"] + noted.json()["reviews"]] == [None, None, None]
    for case in (bare, broken, odd):
        assert [(row["verdict"], row["note"]) for row in scenario_store.list_reviews(case["case_id"])] == [
            ("fail", None)]
    assert gated.status_code == 422 and gated.json()["error"] == "encoding_corrupted", gated.text


def test_cases_are_read_changed_ordered_removed_and_keep_evidence_through_the_api(scenario, admin_user, api_client):
    client = api_client(admin_user)
    scenario_id = scenario["scenario_id"]
    card = client.get(f"/api/v1/flows/{scenario['flow_id']}/nodes/{scenario['node_key']}/test-scenario")
    assert card.status_code == 200 and card.json()["scenario"]["scenario_id"] == scenario_id
    added = client.post(f"/api/v1/test-scenarios/{scenario_id}/cases",
                        json={"cases": [_case("TC-001", MANUAL), _case("TC-002", MANUAL)]})
    assert added.status_code == 201, added.text
    first, second = (case["case_id"] for case in added.json()["cases"])

    changed = client.patch(f"/api/v1/test-cases/{first}", json={"expected": "two rows",
                                                                 "expected_definition_version": 1})
    assert changed.status_code == 200 and changed.json()["case"]["definition_version"] == 2, changed.text
    versions = client.get(f"/api/v1/test-cases/{first}/versions")
    assert [row["definition_version"] for row in versions.json()["versions"]] == [1, 2]
    ordered = client.post(f"/api/v1/test-scenarios/{scenario_id}/order", json={"case_ids": [second, first]})
    assert [case["case_id"] for case in ordered.json()["cases"]] == [second, first]
    opened = client.get(f"/api/v1/test-scenarios/{scenario_id}/open-cases")
    assert opened.status_code == 200 and {item["case_id"] for item in opened.json()["open_cases"]} == {first, second}

    started = client.post(f"/api/v1/test-scenarios/{scenario_id}/runs", json={"open_cases": True})
    assert started.status_code == 202 and len(started.json()["runs"]) == 2, started.text
    exec_id = next(run["exec_id"] for run in started.json()["runs"] if run["case_id"] == first)
    sent = client.post(f"/api/v1/test-case-runs/{exec_id}/evidence", data={"kind": "screenshot"},
                       files={"file": ("page.txt", b"two rows shown\n", "text/plain")})
    assert sent.status_code == 201, sent.text
    evidence_id = sent.json()["evidence"]["evidence_id"]
    listed = client.get(f"/api/v1/test-case-runs/{exec_id}/evidence")
    assert [row["evidence_id"] for row in listed.json()["evidence"]] == [evidence_id]
    by_case = client.get(f"/api/v1/test-cases/{first}/evidence")
    assert by_case.json()["runs"][0]["evidence"][0]["evidence_id"] == evidence_id
    downloaded = client.get(f"/api/v1/test-case-evidence/{evidence_id}/download")
    assert downloaded.status_code == 200 and downloaded.content == b"two rows shown\n"
    preview = client.get(f"/api/v1/test-case-evidence/{evidence_id}/preview")
    assert preview.json()["text"] == "two rows shown"
    asked = client.post(f"/api/v1/test-case-evidence/{evidence_id}/delete-request")
    assert asked.status_code == 200 and asked.json()["evidence"]["state"] == "delete_requested"

    remark = client.post(f"/api/v1/test-cases/{first}/remarks", json={"text": "the list is unclear"})
    assert remark.status_code == 201, remark.text
    remark_id = remark.json()["remark"]["remark_id"]
    assert [row["remark_id"] for row in client.get(f"/api/v1/test-cases/{first}/remarks").json()["remarks"]] == [
        remark_id]
    resolved = client.patch(f"/api/v1/test-case-remarks/{remark_id}", json={"state": "resolved"})
    assert resolved.status_code == 200 and resolved.json()["remark"]["state"] == "resolved"

    shown = client.get(f"/api/v1/test-cases/{second}")
    assert shown.status_code == 200 and shown.json()["current"]["run_state"] == "running"
    busy = client.post(f"/api/v1/test-cases/{second}/remove")
    assert busy.status_code == 409 and busy.json()["error"] == service.RUN_IN_PROGRESS
    other = next(run["exec_id"] for run in started.json()["runs"] if run["case_id"] == second)
    assert client.post(f"/api/v1/test-case-runs/{other}/cancel").status_code == 200
    removed = client.post(f"/api/v1/test-cases/{second}/remove")
    assert removed.status_code == 200 and removed.json()["case"]["state"] == "removed"
    approvals = client.get(f"/api/v1/test-scenarios/{scenario_id}/approvals")
    assert approvals.status_code == 200 and approvals.json()["approvals"] == []
    assert [case["case_id"] for case in scenario_store.list_cases(scenario_id)] == [first]
    listed = client.get(f"/api/v1/test-scenarios/{scenario_id}/removed-cases")     # in no approval snapshot
    assert listed.status_code == 200, listed.text
    assert [(case["case_id"], case["state"]) for case in listed.json()["cases"]] == [(second, "removed")]
    assert client.get(f"/api/v1/test-scenarios/{scenario_id}").json()["removed_case_count"] == 1


def test_an_open_cases_start_by_someone_without_permission_is_refused_before_anything_is_read(
        scenario, admin_user, outsider_client):
    code, = service.register_cases(scenario, [_case("TC-001", CODE)], by="ai")
    actor = {"kind": "human", "user_id": admin_user["user_id"], "name": "tester", "is_admin": True}
    run, = service.start_runs(scenario, [code["case_id"]], actor)
    ts_runs.mark_orphaned_running()                 # the engine job is over, its run not closed yet

    refused = outsider_client.post(f"/api/v1/test-scenarios/{scenario['scenario_id']}/runs",
                                   json={"open_cases": True})

    assert refused.status_code == 403, refused.text
    assert scenario_store.get_run(run["exec_id"])["state"] == "running"


def test_a_card_token_writes_no_remark_on_an_archived_flow(scenario, admin_user, api_client):
    case, = service.register_cases(scenario, [_case("TC-001", MANUAL)], by="ai")
    anchor = documents.get_by_id(scenario["anchor_doc_id"])
    worker = api_client(token=tokens.issue_worker_token(anchor, admin_user, action_scope="test_run")["raw_token"])
    groups.set_archive(scenario["flow_id"], True, admin_user["user_id"])

    sent = worker.post(f"/api/v1/test-cases/{case['case_id']}/remarks", json={"text": "the list is unclear"})

    assert sent.status_code == 409 and "flow_archived" in sent.text, sent.text
    assert worker.get(f"/api/v1/test-cases/{case['case_id']}/remarks").json()["remarks"] == []
