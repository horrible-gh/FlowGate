"""F172-38: a chat AI asks to delete test evidence files; a person deletes or rejects them in the chat."""
import pytest

from flowgate.infra import db  # noqa: F401  (loaded first: some flowgate modules imported first form a circular import)
from testkit import seed
from testkit.fakes.delivery_verify import report_lists, report_rebuilds  # noqa: F401 -- fixtures
from testkit.seed import delivery_verify

LATER = "9999-12-31T00:00:00+09:00"
EARLIER = "2000-01-01T00:00:00+09:00"


@pytest.fixture
def scenario(worktree_flow, admin_user):
    return delivery_verify.create_ts(worktree_flow, admin_user, delivery_verify.SPEC_BODY)


@pytest.fixture
def files(client, scenario):
    """``files(*names)`` uploads evidence files of TC-001 (before the chat run starts) and returns their keys."""
    def upload(*names):
        keys = []
        for name in names:
            response = client.post(f"/api/v1/documents/{scenario['doc_id']}/test-spec/cases/TC-001/evidence",
                                   files={"file": (name, f"{name}\n".encode(), "text/plain")},
                                   data={"kind": "output", "attempt": "1"})
            assert response.status_code == 201, response.text
            keys.append(response.json()["key"])
        return keys

    return upload


@pytest.fixture
def chat_run(live_chat, worktree_flow, worktree_chat):
    """``chat_run()`` starts a live chat run in reading mode."""
    return lambda: live_chat(worktree_flow, worktree_chat, mode="read_only")


def upload(client, ts, name, data):
    response = client.post(f"/api/v1/documents/{ts['doc_id']}/test-spec/cases/TC-001/evidence",
                           files={"file": (name, data, "text/plain")}, data={"kind": "output", "attempt": "1"})
    assert response.status_code == 201, response.text
    return response.json()["key"]


def items(ts, keys):
    return {"items": [{"ts_doc_id": ts["doc_id"], "key": key} for key in keys]}


def requested(api_client, run, ts, keys):
    response = api_client(token=run.token).post("/api/v1/evidence-delete-requests", json=items(ts, keys))
    assert response.status_code == 201, response.text
    return response.json()["requests"]


def bulk(client, decision, ids):
    """A bulk decision: taken in at once (202), then carried out by a thread this waits for."""
    response = post_bulk(client, decision, ids)
    assert response.status_code == 202, response.text
    join_bulk_threads()
    return response.json()["bulk"]


def block(client, chat):
    [group] = client.get("/api/v1/evidence-delete-requests", params={"chat_doc_id": chat["doc_id"]}).json()["groups"]
    return group


COUNTS = ("state", "total", "processed", "done", "skipped", "failed")


def evidence_keys(client, ts):
    response = client.get(f"/api/v1/documents/{ts['doc_id']}/test-spec/evidence")
    assert response.status_code == 200, response.text
    return [item["key"] for item in response.json()["attachments"]]


def test_a_reading_chat_asks_and_nothing_changes_until_a_person_decides(api_client, client, worktree_chat, scenario,
                                                                       files, chat_run):
    [key] = files("a.txt")
    run = chat_run()
    worker = api_client(token=run.token)

    response = worker.post("/api/v1/evidence-delete-requests", json={**items(scenario, [key]), "note": "old output"})
    again = worker.post("/api/v1/evidence-delete-requests", json=items(scenario, [key]))

    assert response.status_code == 201, response.text
    body = response.json()
    [row] = body["requests"]
    assert body["refused"] == [] and "Do not wait" in body["message"]
    assert (row["status"], row["key"], row["ts_doc_id"], row["note"]) == ("pending", key, scenario["doc_id"],
                                                                          "old output")
    assert (row["case_id"], row["kind"], row["attempt"], row["filename"]) == ("TC-001", "output", 1, "a.txt")
    assert (row["ai_run_id"], row["preview"], row["in_report"]) == (run.run_id, "text", False)
    assert row["request_id"].startswith("edr_") and len(row["request_id"]) == 28
    assert again.status_code == 201 and [r["request_id"] for r in again.json()["requests"]] == [row["request_id"]]
    listed = client.get("/api/v1/evidence-delete-requests", params={"chat_doc_id": worktree_chat["doc_id"]})
    assert listed.status_code == 200, listed.text
    [group] = listed.json()["groups"]
    assert (group["run_id"], group["pending"], [r["request_id"] for r in group["requests"]]) == (
        run.run_id, 1, [row["request_id"]])
    activity = client.get(f"/api/v1/chat-activity/{worktree_chat['doc_id']}")
    assert activity.status_code == 200 and activity.json()["evidence_deletes"] == listed.json()["groups"]
    preview = client.get(f"/api/v1/evidence-delete-requests/{row['request_id']}/preview")
    assert preview.status_code == 200 and preview.json() == {"kind": "text", "text": "a.txt"}
    content = client.get(f"/api/v1/evidence-delete-requests/{row['request_id']}/content")
    assert content.status_code == 200 and content.content == b"a.txt\n"
    assert evidence_keys(client, scenario) == [key]


def test_an_approved_delete_removes_the_file_and_a_rejected_one_keeps_it(api_client, client, admin_user, scenario,
                                                                        files, chat_run):
    deleted_key, kept_key = files("a.txt", "b.txt")
    first, second = (row["request_id"] for row in requested(api_client, chat_run(), scenario, [deleted_key, kept_key]))

    deleted = client.post(f"/api/v1/evidence-delete-requests/{first}/decision", json={"decision": "delete"})
    rejected = client.post(f"/api/v1/evidence-delete-requests/{second}/decision", json={"decision": "reject"})
    again = client.post(f"/api/v1/evidence-delete-requests/{first}/decision", json={"decision": "reject"})

    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["request"]["status"] == "deleted"
    assert deleted.json()["request"]["decided_by"] == admin_user["user_id"]
    assert rejected.status_code == 200 and rejected.json()["request"]["status"] == "rejected"
    assert again.status_code == 409 and again.json()["error"]["code"] == "evidence_delete_request_already_decided"
    assert evidence_keys(client, scenario) == [kept_key]


def test_a_file_the_report_uses_and_a_file_already_gone_are_skipped(api_client, client, admin_user, scenario, files,
                                                                   chat_run, report_lists, worktree_chat):
    from flowgate.delivery.verify.runs import evidence

    used_key, gone_key = files("a.txt", "b.txt")
    rows = requested(api_client, chat_run(), scenario, [used_key, gone_key])
    person = {"user_id": admin_user["user_id"], "is_admin": True}
    evidence.remove(evidence.scenario(scenario["doc_id"]), gone_key, person)
    report_lists([used_key])

    started = bulk(client, "delete", [r["request_id"] for r in rows])
    group = block(client, worktree_chat)

    assert (started["decision"], started["total"]) == ("delete", 2)
    assert [group["bulk"][k] for k in COUNTS] == ["finished", 2, 2, 0, 2, 0]
    assert {r["request_id"]: (r["status"], r["result_code"], r["in_report"]) for r in group["requests"]} == {
        rows[0]["request_id"]: ("skipped", "evidence_in_report", True),
        rows[1]["request_id"]: ("skipped", "evidence_not_found", False)}
    assert evidence_keys(client, scenario) == [used_key]


def join_bulk_threads():
    import threading

    from flowgate.delivery.verify.runs import delete_requests

    for thread in threading.enumerate():
        if thread.name.startswith(delete_requests.BULK_THREAD):
            thread.join(60)


def post_bulk(client, decision, ids):
    return client.post("/api/v1/evidence-delete-requests/decisions",
                       json={"decision": decision, "items": [{"request_id": i} for i in ids]})


def test_a_bulk_delete_answers_before_any_file_goes_and_the_server_carries_it_out(api_client, client, scenario, files,
                                                                                  chat_run, worktree_chat,
                                                                                  monkeypatch):
    import threading

    from flowgate.delivery.verify.repository import evidence_delete_requests as db
    from flowgate.delivery.verify.runs import delete_requests, evidence

    keys = files("a.txt", "b.txt", "c.txt")
    rows = requested(api_client, chat_run(), scenario, keys)
    stored = db.get(rows[0]["request_id"])
    copied = ("project_id", "group_id", "source_doc_id", "ai_run_id", "run_start_seq", "ts_doc_id", "expires_at")
    extra = [db.create_pending(request_id=f"edr_{n:024x}", evidence_key=f"gone-{n}.txt", content_sha256=f"{n:064x}",
                               filename=f"gone-{n}.txt", **{c: stored[c] for c in copied})[0] for n in range(117)]
    ids = [r["request_id"] for r in rows + extra]  # 120 waiting requests of one block, more than the former 100
    gate = threading.Event()
    remove = evidence.remove_approved

    def held(*args, **kwargs):  # no file goes until the test opens the gate
        assert gate.wait(60)
        return remove(*args, **kwargs)

    monkeypatch.setattr(evidence, "remove_approved", held)
    try:
        response = post_bulk(client, "delete", ids)
        during = block(client, worktree_chat)
        again = post_bulk(client, "reject", ids[-1:])
        single = decide(client, ids[-1])
        recovered = delete_requests.recover_deleting(LATER)  # every row waits longer than RESUME_GRACE
    finally:
        gate.set()
    join_bulk_threads()
    after = block(client, worktree_chat)

    assert response.status_code == 202, response.text
    started = response.json()["bulk"]
    assert (started["state"], started["total"], started["processed"]) == ("running", 120, 0)
    assert response.json()["refused"] == []
    assert [during["bulk"][k] for k in COUNTS] == ["running", 120, 0, 0, 0, 0]
    assert {r["status"] for r in during["requests"]} == {"deleting"}
    assert again.status_code == 409 and again.json()["error"]["code"] == "evidence_delete_request_bulk_running"
    assert single.status_code == 409 and single.json()["error"]["code"] == "evidence_delete_request_busy"
    assert recovered == 0
    assert after["bulk"]["bulk_id"] == started["bulk_id"]
    assert [after["bulk"][k] for k in COUNTS] == ["finished", 120, 120, 3, 117, 0]
    statuses = {r["request_id"]: (r["status"], r["result_code"]) for r in after["requests"]}
    assert [statuses[r["request_id"]] for r in rows] == [("deleted", None)] * 3
    assert {statuses[r["request_id"]] for r in extra} == {("skipped", "evidence_not_found")}
    assert evidence_keys(client, scenario) == []


def test_a_bulk_reject_rejects_the_waiting_requests_of_each_block_on_its_own(api_client, client, scenario, files,
                                                                           chat_run, worktree_chat):
    from flowgate.delivery.verify.runs import delete_requests

    keys = files("a.txt", "b.txt", "c.txt")
    run = chat_run()
    [alone] = delete_requests.create(
        {"project_id": scenario["project_id"], "flow_id": scenario["group_id"],
         "source_doc_id": worktree_chat["doc_id"]}, items(scenario, keys[:1]), retention_days=1,
        card_name=lambda doc: None)["requests"]  # no run: a block of its own
    rows = requested(api_client, run, scenario, keys[1:])
    missing = "edr_" + "0" * 24

    started = bulk(client, "reject", [alone["request_id"], *(r["request_id"] for r in rows), missing])
    groups = {g["id"]: g for g in client.get("/api/v1/evidence-delete-requests",
                                             params={"chat_doc_id": worktree_chat["doc_id"]}).json()["groups"]}

    assert started["decision"] == "reject"
    assert [groups[alone["request_id"]]["bulk"][k] for k in COUNTS] == ["finished", 1, 1, 1, 0, 0]
    assert [groups[run.run_id]["bulk"][k] for k in COUNTS] == ["finished", 2, 2, 2, 0, 0]
    assert [r["status"] for g in groups.values() for r in g["requests"]] == ["rejected"] * 3
    assert sorted(evidence_keys(client, scenario)) == sorted(keys)


def test_a_request_that_cannot_be_taken_in_fails_alone(api_client, client, scenario, files, chat_run, worktree_chat,
                                                      monkeypatch):
    from flowgate.delivery.verify.runs import delete_requests

    keys = files("a.txt", "b.txt")
    first, second = (r["request_id"] for r in requested(api_client, chat_run(), scenario, keys))
    take_in = delete_requests._take_in

    def broken(row, *args):
        if row["request_id"] == first:
            raise RuntimeError("database gone for a moment")
        return take_in(row, *args)

    monkeypatch.setattr(delete_requests, "_take_in", broken)
    bulk(client, "delete", [first, second])
    monkeypatch.setattr(delete_requests, "_take_in", take_in)
    failed = block(client, worktree_chat)
    bulk(client, "delete", [first])
    retried = block(client, worktree_chat)

    assert [failed["bulk"][k] for k in COUNTS] == ["finished", 2, 2, 1, 0, 1]
    assert [retried["bulk"][k] for k in COUNTS] == ["finished", 1, 1, 1, 0, 0]
    assert [r["status"] for r in retried["requests"]] == ["deleted", "deleted"]
    assert evidence_keys(client, scenario) == []


def test_a_request_being_carried_out_is_left_to_that_call(api_client, client, admin_user, scenario, files, chat_run):
    from flowgate.delivery.verify.repository import evidence_delete_requests as db
    from flowgate.delivery.verify.runs import delete_requests

    [key] = files("a.txt")
    [row] = requested(api_client, chat_run(), scenario, [key])
    request_id = row["request_id"]
    db.transition(request_id, ("pending",), "deleting", decided_by=admin_user["user_id"], decided_at=EARLIER)
    # Another server process holds it and still beats: a bulk call whose row waits longer than RESUME_GRACE.
    assert db.claim(request_id, "another-process", delete_requests.now_iso(), EARLIER)
    resumed = decide(client, request_id)
    left = delete_requests.recover_deleting(LATER)
    still = db.get(request_id)["status"]
    # That process stopped: its claim no longer beats and the sweep takes the request over.
    db.release(request_id, "another-process")
    assert db.claim(request_id, "another-process", EARLIER, EARLIER)
    taken_over = delete_requests.recover_deleting(LATER)

    assert resumed.status_code == 409 and resumed.json()["error"]["code"] == "evidence_delete_request_busy"
    assert (left, still) == (0, "deleting")
    assert taken_over == 1 and db.get(request_id)["status"] == "deleted"
    assert evidence_keys(client, scenario) == []


def test_a_request_past_its_retention_expires_and_can_no_longer_be_decided(api_client, client, worktree_chat,
                                                                          scenario, files, chat_run):
    from flowgate.delivery.verify.runs import delete_requests

    [key] = files("a.txt")
    [row] = requested(api_client, chat_run(), scenario, [key])

    expired = delete_requests.expire_due(LATER)
    bulk(client, "delete", [row["request_id"]])
    group = block(client, worktree_chat)

    assert expired == 1
    assert [group["bulk"][k] for k in COUNTS] == ["finished", 1, 1, 0, 1, 0]
    assert [(r["status"], r["result_code"]) for r in group["requests"]] == [
        ("expired", "evidence_delete_request_expired")]
    assert evidence_keys(client, scenario) == [key]


def test_only_a_live_chat_run_asks_and_only_for_evidence_of_its_flow(api_client, admin_user, project, scenario, files,
                                                                    chat_run):
    other = delivery_verify.create_ts(seed.flows.create_flow(project), admin_user, delivery_verify.SPEC_BODY)
    [key] = files("a.txt")
    card = api_client(token=seed.tokens.issue_worker_token(scenario, admin_user)["raw_token"])
    worker = api_client(token=chat_run().token)

    from_card = card.post("/api/v1/evidence-delete-requests", json=items(scenario, [key]))
    anonymous = api_client().post("/api/v1/evidence-delete-requests", json=items(scenario, [key]))
    refused = worker.post("/api/v1/evidence-delete-requests", json={"items": [
        {"ts_doc_id": other["doc_id"], "key": key}, {"ts_doc_id": scenario["doc_id"], "key": "missing"}]})
    empty = worker.post("/api/v1/evidence-delete-requests", json={"items": []})

    assert from_card.status_code == 403 and from_card.json()["error"]["code"] == "evidence_delete_request_chat_only"
    assert anonymous.status_code == 401
    assert refused.status_code == 201 and refused.json()["requests"] == []
    assert [(r["ts_doc_id"], r["code"]) for r in refused.json()["refused"]] == [
        (other["doc_id"], "evidence_scope_forbidden"), (scenario["doc_id"], "evidence_not_found")]
    assert empty.status_code == 422 and empty.json()["error"]["code"] == "evidence_delete_request_invalid"


def decide(client, request_id, decision="delete"):
    return client.post(f"/api/v1/evidence-delete-requests/{request_id}/decision", json={"decision": decision})


def test_an_approval_deletes_only_the_file_the_request_named(api_client, client, admin_user, scenario, files,
                                                             chat_run):
    from flowgate.delivery.verify.runs import evidence

    [key] = files("a.txt")
    run = chat_run()
    [old] = requested(api_client, run, scenario, [key])
    evidence.remove(evidence.scenario(scenario["doc_id"]), key, {"user_id": admin_user["user_id"], "is_admin": True})
    assert upload(client, scenario, "a.txt", b"a newer file\n") == key
    [new] = requested(api_client, run, scenario, [key])

    approved = decide(client, old["request_id"])

    assert new["request_id"] != old["request_id"] and new["status"] == "pending"
    assert approved.status_code == 200, approved.text
    assert (approved.json()["request"]["status"], approved.json()["request"]["result_code"]) == (
        "skipped", "evidence_not_found")
    assert evidence_keys(client, scenario) == [key]
    assert client.get(f"/api/v1/evidence-delete-requests/{new['request_id']}/content").content == b"a newer file\n"


def test_a_request_past_its_retention_ends_expired_when_decided_before_the_sweep(api_client, client, worktree_chat,
                                                                                 scenario, files, chat_run):
    from flowgate.delivery.verify.runs import delete_requests

    [key] = files("a.txt")
    run = chat_run()
    asked = delete_requests.create(
        {"project_id": scenario["project_id"], "flow_id": scenario["group_id"],
         "source_doc_id": worktree_chat["doc_id"], "ai_run_id": run.run_id}, items(scenario, [key]),
        retention_days=-1, card_name=lambda doc: None)
    [row] = asked["requests"]

    decided = decide(client, row["request_id"])
    bulk(client, "delete", [row["request_id"]])
    again = block(client, worktree_chat)["bulk"]
    [fresh] = requested(api_client, run, scenario, [key])

    assert decided.status_code == 409, decided.text
    assert (decided.json()["error"]["code"], decided.json()["error"]["details"]["current_status"]) == (
        "evidence_delete_request_expired", "expired")
    assert (again["processed"], again["skipped"]) == (1, 1)
    assert delete_requests.expire_due(LATER) == 1  # only the fresh request was still pending
    assert fresh["request_id"] != row["request_id"]
    assert evidence_keys(client, scenario) == [key]


def test_two_server_processes_asking_for_one_file_store_one_pending_request(api_client, worktree_chat, scenario,
                                                                           files, chat_run):
    from flowgate.delivery.verify.repository import evidence_delete_requests as db

    [key] = files("a.txt")
    [row] = requested(api_client, chat_run(), scenario, [key])
    stored = db.get(row["request_id"])
    columns = ("project_id", "group_id", "source_doc_id", "ts_doc_id", "evidence_key", "content_sha256", "expires_at")

    # The second process passed its own "no pending request yet" check before the first one stored its row.
    second, inserted = db.create_pending(request_id="edr_" + "f" * 24, **{c: stored[c] for c in columns})

    assert (second["request_id"], inserted) == (row["request_id"], False)
    assert [r["request_id"] for r in db.list_for_source_doc(worktree_chat["doc_id"])] == [row["request_id"]]


def test_an_approved_delete_ends_after_the_report_is_rebuilt(api_client, client, scenario, files, chat_run,
                                                             report_rebuilds):
    first_key, second_key = files("a.txt", "b.txt")
    first, second = (r["request_id"] for r in requested(api_client, chat_run(), scenario, [first_key, second_key]))
    report_rebuilds.calls.clear()

    deleted = decide(client, first)
    rebuilt_after_first = list(report_rebuilds.calls)
    report_rebuilds.fail(True)
    unfinished = decide(client, second)
    rejected = decide(client, second, "reject")
    report_rebuilds.fail(False)
    finished = decide(client, second)

    assert deleted.status_code == 200 and deleted.json()["request"]["status"] == "deleted"
    assert rebuilt_after_first == [(scenario["doc_id"], [second_key])]
    assert unfinished.status_code == 200, unfinished.text
    assert (unfinished.json()["request"]["status"], unfinished.json()["request"]["result_code"]) == (
        "deleting", "evidence_report_rebuild_failed")
    assert rejected.status_code == 409 and rejected.json()["error"]["details"]["current_status"] == "deleting"
    assert finished.status_code == 200 and finished.json()["request"]["status"] == "deleted"
    assert report_rebuilds.calls[-1] == (scenario["doc_id"], [])
    assert evidence_keys(client, scenario) == []


def test_deletes_a_stopped_process_left_deleting_are_finished_by_the_sweep(api_client, client, admin_user, scenario,
                                                                           files, chat_run, monkeypatch):
    from flowgate.delivery.verify.repository import evidence_delete_requests as db
    from flowgate.delivery.verify.runs import delete_requests, evidence

    before_key, after_key = files("a.txt", "b.txt")
    rows = requested(api_client, chat_run(), scenario, [before_key, after_key])
    for row in rows:  # approved, then the process stopped: before the delete (a.txt) and after it (b.txt)
        db.transition(row["request_id"], ("pending",), "deleting", decided_by=admin_user["user_id"],
                      decided_at=EARLIER)
    evidence.remove(evidence.scenario(scenario["doc_id"]), after_key,
                    {"user_id": admin_user["user_id"], "is_admin": True})

    monkeypatch.setattr(delete_requests, "RECOVER_PAGE", 1)  # one request per page: the sweep reads every page
    untouched = delete_requests.recover_deleting(EARLIER)
    finished = delete_requests.recover_deleting(LATER)

    assert (untouched, finished) == (0, 2)
    assert [(db.get(r["request_id"])["status"], db.get(r["request_id"])["result_code"]) for r in rows] == [
        ("deleted", None), ("deleted", None)]
    assert evidence_keys(client, scenario) == []


def test_preview_and_download_of_a_file_missing_on_disk_answer_as_the_evidence_routes(api_client, client, scenario,
                                                                                    files, chat_run):
    from flowgate.delivery.verify.runs import evidence
    from flowgate.workspace.document.attachments import service

    [key] = files("a.txt")
    [row] = requested(api_client, chat_run(), scenario, [key])
    stored = evidence.file_row(evidence.scenario(scenario["doc_id"]), key)
    service.resolve_download(stored["doc_id"], stored["filename"])[0].unlink()
    base = f"/api/v1/documents/{scenario['doc_id']}/test-spec/evidence/{key}"

    for ours, theirs in ((f"/api/v1/evidence-delete-requests/{row['request_id']}/preview", base + "/preview"),
                         (f"/api/v1/evidence-delete-requests/{row['request_id']}/content", base + "/download")):
        answer, expected = client.get(ours), client.get(theirs)
        assert expected.status_code == 404, expected.text
        assert (answer.status_code, answer.json()["error"]["code"]) == (404, expected.json()["error"]["code"])
