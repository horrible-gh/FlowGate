"""Bulk evidence decisions return before the server finishes processing the files."""
import threading

from flowgate.delivery.verify.runs import delete_requests
from testkit.fakes.delivery_verify import (  # noqa: F401 -- fixtures
    fail_evidence_claim_once, held_evidence_removal, report_lists)
from testkit.seed.evidence_requests import decide, evidence_keys, items, requested

COUNTS = ("state", "total", "processed", "done", "skipped", "failed")
LATER = "9999-12-31T00:00:00+09:00"


def decision_body(decision, ids):
    return {"decision": decision, "items": [{"request_id": key} for key in ids]}


def join_bulk_thread(bulk_id):
    name = f"{delete_requests.BULK_THREAD}{bulk_id}"
    for thread in threading.enumerate():
        if thread.name == name:
            thread.join(60)
            assert not thread.is_alive(), f"bulk worker {name} did not finish"


def bulk(client, decision, ids):
    response = client.post("/api/v1/evidence-delete-requests/decisions", json=decision_body(decision, ids))
    assert response.status_code == 202, response.text
    started = response.json()["bulk"]
    join_bulk_thread(started["bulk_id"])
    return started


def block(client, chat):
    [group] = client.get("/api/v1/evidence-delete-requests", params={"chat_doc_id": chat["doc_id"]}).json()["groups"]
    return group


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


def test_a_bulk_delete_answers_before_any_file_goes_and_the_server_carries_it_out(api_client, client, scenario, files,
                                                                                  chat_run, worktree_chat,
                                                                                  held_evidence_removal):
    from flowgate.delivery.verify.repository import evidence_delete_requests as db

    keys = files("a.txt", "b.txt", "c.txt")
    rows = requested(api_client, chat_run(), scenario, keys)
    stored = db.get(rows[0]["request_id"])
    copied = ("project_id", "group_id", "source_doc_id", "ai_run_id", "run_start_seq", "ts_doc_id", "expires_at")
    extra = [db.create_pending(request_id=f"edr_{n:024x}", evidence_key=f"gone-{n}.txt", content_sha256=f"{n:064x}",
                               filename=f"gone-{n}.txt", **{c: stored[c] for c in copied})[0] for n in range(117)]
    ids = [r["request_id"] for r in rows + extra]  # 120 waiting requests of one block, more than the former 100
    reached, release = held_evidence_removal
    response = client.post("/api/v1/evidence-delete-requests/decisions", json=decision_body("delete", ids))
    assert response.status_code == 202, response.text
    started = response.json()["bulk"]
    try:
        assert reached.wait(10), "the worker never reached the first deletion"
        during = block(client, worktree_chat)
        again = client.post("/api/v1/evidence-delete-requests/decisions", json=decision_body("reject", ids[-1:]))
        single = decide(client, ids[-1])
        recovered = delete_requests.recover_deleting(LATER)
    finally:
        release.set()
        join_bulk_thread(started["bulk_id"])
    after = block(client, worktree_chat)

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
    keys = files("a.txt", "b.txt", "c.txt")
    run = chat_run()
    [alone] = delete_requests.create(
        {"project_id": scenario["project_id"], "flow_id": scenario["group_id"],
         "source_doc_id": worktree_chat["doc_id"]}, items(scenario, keys[:1]), retention_days=1,
        card_name=lambda doc: None)["requests"]  # no run: a block of its own
    rows = requested(api_client, run, scenario, keys[1:])
    missing = "edr_" + "0" * 24

    ids = [alone["request_id"], *(r["request_id"] for r in rows), missing]
    response = client.post("/api/v1/evidence-delete-requests/decisions", json=decision_body("reject", ids))
    assert response.status_code == 202, response.text
    result = response.json()
    started = result["bulk"]
    join_bulk_thread(started["bulk_id"])
    groups = {g["id"]: g for g in client.get("/api/v1/evidence-delete-requests",
                                             params={"chat_doc_id": worktree_chat["doc_id"]}).json()["groups"]}

    assert started["decision"] == "reject"
    assert result["refused"] == [missing]
    assert sorted(b["total"] for b in result["bulks"]) == [1, 2]
    assert [groups[alone["request_id"]]["bulk"][k] for k in COUNTS] == ["finished", 1, 1, 1, 0, 0]
    assert [groups[run.run_id]["bulk"][k] for k in COUNTS] == ["finished", 2, 2, 2, 0, 0]
    assert [r["status"] for g in groups.values() for r in g["requests"]] == ["rejected"] * 3
    assert sorted(evidence_keys(client, scenario)) == sorted(keys)


def test_a_request_that_cannot_be_taken_in_fails_alone(api_client, client, scenario, files, chat_run, worktree_chat,
                                                      fail_evidence_claim_once):
    keys = files("a.txt", "b.txt")
    first, second = (r["request_id"] for r in requested(api_client, chat_run(), scenario, keys))
    fail_evidence_claim_once(first)
    bulk(client, "delete", [first, second])
    failed = block(client, worktree_chat)
    bulk(client, "delete", [first])
    retried = block(client, worktree_chat)

    assert [failed["bulk"][k] for k in COUNTS] == ["finished", 2, 2, 1, 0, 1]
    assert {r["request_id"]: r["status"] for r in failed["requests"]} == {first: "pending", second: "deleted"}
    assert [retried["bulk"][k] for k in COUNTS] == ["finished", 1, 1, 1, 0, 0]
    assert [r["status"] for r in retried["requests"]] == ["deleted", "deleted"]
    assert evidence_keys(client, scenario) == []


def test_a_request_past_its_retention_expires_and_can_no_longer_be_decided(api_client, client, worktree_chat,
                                                                          scenario, files, chat_run):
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


def test_a_request_past_its_retention_ends_expired_when_decided_before_the_sweep(api_client, client, worktree_chat,
                                                                                 scenario, files, chat_run):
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
