"""POST and GET /api/v1/case-self-checks, its decision, and the verdicts a chat AI may record with an approval."""
from concurrent.futures import ThreadPoolExecutor

import pytest

from testkit import wait
from testkit.seed import case_self_checks, tokens, users

ASK = "/api/v1/case-self-checks"
SETTINGS = "/api/v1/me/chat-settings"


@pytest.fixture
def cases(worktree_flow, admin_user):
    """A scenario with two cases that were carried out and wait for their verdict: ``(scenario, cases, exec ids)``."""
    scenario, rows = case_self_checks.scenario(worktree_flow, admin_user, "TC-105", "TC-106")
    return scenario, rows, [case_self_checks.carry_out(scenario, row, admin_user) for row in rows]


def reviews(scenario):
    return f"/api/v1/test-scenarios/{scenario['scenario_id']}/reviews"


def verdict(case, exec_id, result="pass"):
    return {"case_id": case["case_id"], "exec_id": exec_id, "verdict": result}


def ask(worker, scenario, *rows):
    return worker.post(ASK, json={"scenario_id": scenario["scenario_id"], "wait_seconds": 0,
                                  "case_ids": [row["case_id"] for row in rows]})


def requested(worker, scenario, *rows):
    response = ask(worker, scenario, *rows)
    assert response.status_code == 200, response.text
    return response.json()["request"]


def decide(caller, request, decision="approve"):
    return caller.post(f"{ASK}/{request['request_id']}/decision", json={"decision": decision})


def shown(client, chat):
    return client.get(f"/api/v1/chat-activity/{chat['doc_id']}").json()["case_self_checks"]


def test_a_chat_ai_judges_only_the_approved_cases_and_each_once(client, member_client, worker_client, cases,
                                                                worktree_chat):
    scenario, (first, second), (run1, run2) = cases
    for result in ("pass", "fail"):
        refused = worker_client.post(reviews(scenario), json={"results": [verdict(first, run1, result)]})
        assert refused.status_code == 403, refused.text
        assert refused.json()["error"] == "case_self_check_required"
        assert refused.json()["request"]["url"].endswith(ASK)
        assert refused.json()["request"]["body"] == {"scenario_id": scenario["scenario_id"],
                                                     "case_ids": [first["case_id"]]}

    request = requested(worker_client, scenario, first)
    waiting = worker_client.post(reviews(scenario), json={"results": [verdict(first, run1)]})
    other = decide(member_client, request)
    approved = decide(client, request)
    again = decide(client, request, "reject")
    read = worker_client.get(f"/api/v1/case-self-checks/{request['request_id']}", params={"wait": 0})
    unlisted = worker_client.post(reviews(scenario), json={"results": [verdict(first, run1), verdict(second, run2)]})
    judged = worker_client.post(reviews(scenario), json={"results": [verdict(first, run1, "fail")]})
    twice = worker_client.post(reviews(scenario), json={"results": [verdict(first, run1)]})

    assert request["status"] == "pending" and [case["case_label"] for case in request["cases"]] == ["TC-105"]
    assert waiting.status_code == 403 and waiting.json()["cases"][0]["reason"] == "waiting"
    assert other.status_code == 403, other.text
    assert approved.status_code == 200 and approved.json()["request"]["status"] == "approved", approved.text
    assert again.status_code == 409 and again.json()["error"]["code"] == "case_self_check_already_decided"
    assert read.json()["terminal"] is True and read.json()["request"]["auto_approved"] is False
    assert unlisted.status_code == 403, unlisted.text
    assert unlisted.json()["cases"] == [{"case_id": second["case_id"], "reason": "not_approved"}]
    assert judged.status_code == 200 and [row["verdict"] for row in judged.json()["reviews"]] == ["fail"], judged.text
    assert twice.status_code == 403 and twice.json()["cases"][0]["reason"] == "used"
    row, = shown(client, worktree_chat)
    assert row["request_id"] == request["request_id"] and row["cases"][0]["verdict"] == "fail"
    assert row["provider_name"] and row["anchor_seq"] is not None


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_another_administrator_does_not_decide_the_request(client, api_client, worker_client, cases, decision):
    scenario, (first, _second), (run1, _run2) = cases
    request = requested(worker_client, scenario, first)

    other = decide(api_client(users.create_admin()), request, decision)
    judged = worker_client.post(reviews(scenario), json={"results": [verdict(first, run1)]})
    own = client.post(f"/api/v1/case-self-checks/{request['request_id']}/decision", json={"decision": decision})

    assert other.status_code == 403, other.text
    assert other.json()["error"]["code"] == "case_self_check_decision_forbidden"
    assert judged.status_code == 403 and judged.json()["cases"][0]["reason"] == "waiting", judged.text
    assert own.status_code == 200, own.text


def test_an_approval_used_while_the_verdict_of_another_is_being_stored_gives_none(client, worker_client, cases):
    from flowgate.flow.card.scenario import self_check_requests, service

    scenario, (first, _second), (run1, _run2) = cases
    request, _other = [requested(worker_client, scenario, first) for _ in range(2)]
    assert [decide(client, one).status_code for one in (request, _other)] == [200, 200]
    results, sent = [verdict(first, run1)], []

    with ThreadPoolExecutor(max_workers=1) as pool:
        def claim():                                    # the other verdict arrives after the claim, before the store
            self_check_requests.claim(scenario, results, request["ai_run_id"])
            sent.append(pool.submit(worker_client.post, reviews(scenario),
                                    json={"results": [verdict(first, run1, "fail")]}))
            wait.never(sent[0].done, duration=1.0)

        service.record_reviews(scenario, results, reviewer_kind="ai", reviewer_name="chat", claim=claim)
        late = sent[0].result()

    assert late.status_code == 403 and late.json()["cases"][0]["reason"] == "judged", late.text
    assert case_self_checks.verdicts(run1) == ["pass"]


def test_two_approvals_of_one_run_used_at_once_give_one_verdict(client, worker_client, cases, worktree_chat):
    scenario, (first, _second), (run1, _run2) = cases
    for request in [requested(worker_client, scenario, first) for _ in range(2)]:
        assert decide(client, request).status_code == 200

    with ThreadPoolExecutor(max_workers=2) as pool:
        with case_self_checks.held(run1):               # both pass every check made before the verdict is stored
            sent = [pool.submit(worker_client.post, reviews(scenario), json={"results": [verdict(first, run1, result)]})
                    for result in ("pass", "fail")]
            wait.never(lambda: any(one.done() for one in sent), duration=1.0)
        answers = [one.result() for one in sent]

    assert sorted(answer.status_code for answer in answers) == [200, 403], [answer.text for answer in answers]
    given, refused = sorted(answers, key=lambda answer: answer.status_code)
    assert refused.json()["error"] == "case_self_check_required"
    assert refused.json()["cases"] == [{"case_id": first["case_id"], "reason": "judged"}]
    stored = [row["verdict"] for row in given.json()["reviews"]]
    assert case_self_checks.verdicts(run1) == stored and len(stored) == 1
    used = [row["cases"][0]["verdict"] for row in shown(client, worktree_chat)]
    assert [one for one in used if one] == stored and len(used) == 2


def test_a_run_a_person_judged_first_takes_no_verdict_of_an_approval(client, worker_client, cases):
    scenario, (first, _second), (run1, _run2) = cases
    assert decide(client, requested(worker_client, scenario, first)).status_code == 200
    assert client.post(reviews(scenario), json={"results": [verdict(first, run1, "fail")]}).status_code == 200

    late = worker_client.post(reviews(scenario), json={"results": [verdict(first, run1)]})
    changed = client.post(reviews(scenario), json={"results": [verdict(first, run1)]})

    assert late.status_code == 403 and late.json()["cases"][0]["reason"] == "judged", late.text
    assert changed.status_code == 200, changed.text
    assert case_self_checks.verdicts(run1) == ["fail", "pass"]


def test_a_rejected_request_and_an_approval_of_an_older_run_give_no_verdict(client, worker_client, cases, admin_user):
    scenario, (first, second), (run1, run2) = cases
    assert decide(client, requested(worker_client, scenario, first), "reject").json()["request"]["status"] == "rejected"
    assert decide(client, requested(worker_client, scenario, second)).status_code == 200
    newer = case_self_checks.carry_out(scenario, second, admin_user)

    rejected = worker_client.post(reviews(scenario), json={"results": [verdict(first, run1)]})
    on_new = worker_client.post(reviews(scenario), json={"results": [verdict(second, newer)]})
    on_old = worker_client.post(reviews(scenario), json={"results": [verdict(second, run2)]})

    assert rejected.status_code == 403 and rejected.json()["cases"][0]["reason"] == "rejected"
    assert on_new.status_code == 403 and on_new.json()["cases"][0]["reason"] == "rerun"
    assert on_old.status_code == 409 and on_old.json()["error"] == "stale_run", on_old.text


def test_a_refused_verdict_does_not_use_up_the_approval(client, worker_client, cases, admin_user):
    scenario, (first, _second), (run1, _run2) = cases
    assert decide(client, requested(worker_client, scenario, first)).status_code == 200
    running = case_self_checks.start(scenario, first, admin_user)

    refused = worker_client.post(reviews(scenario), json={"results": [verdict(first, run1)]})
    cancelled = client.post(f"/api/v1/test-case-runs/{running}/cancel", json={})
    judged = worker_client.post(reviews(scenario), json={"results": [verdict(first, run1)]})

    assert refused.status_code == 409 and refused.json()["error"] == "run_in_progress", refused.text
    assert cancelled.status_code == 200, cancelled.text
    assert judged.status_code == 200, judged.text


def test_cases_not_carried_out_or_judged_are_named_and_not_asked_for(client, worker_client, worktree_flow, admin_user,
                                                                     worktree_chat):
    scenario, rows = case_self_checks.scenario(worktree_flow, admin_user, "TC-1", "TC-2", "TC-3", "TC-4", "TC-5")
    fresh, running, broken, judged, ready = rows
    case_self_checks.start(scenario, running, admin_user)
    case_self_checks.carry_out(scenario, broken, admin_user, state="broken", broken_reason="no such page")
    done = case_self_checks.carry_out(scenario, judged, admin_user)
    assert client.post(reviews(scenario), json={"results": [verdict(judged, done)]}).status_code == 200
    case_self_checks.carry_out(scenario, ready, admin_user, state="skipped", skip_reason="gone")

    refused = ask(worker_client, scenario, *rows)
    nothing = worker_client.post("/api/v1/case-self-checks",
                                 json={"scenario_id": scenario["scenario_id"], "case_ids": []})

    assert refused.status_code == 409 and refused.json()["error"] == "case_self_check_not_requestable", refused.text
    assert [(row["case_label"], row["reason"]) for row in refused.json()["cases"]] == [
        ("TC-1", "not_run"), ("TC-2", "running"), ("TC-3", "broken"), ("TC-4", "judged")]
    assert nothing.status_code == 422, nothing.text
    assert shown(client, worktree_chat) == []
    assert ask(worker_client, scenario, ready).status_code == 200


def test_reading_mode_is_refused_with_automatic_approval_on(client, api_client, read_run, cases, worktree_chat):
    scenario, (first, _second), (run1, _run2) = cases
    assert client.patch(SETTINGS, json={"case_self_check_auto_approve": True}).status_code == 200
    worker = api_client(token=read_run.token)

    asked = ask(worker, scenario, first)
    judged = worker.post(reviews(scenario), json={"results": [verdict(first, run1)]})

    assert asked.status_code == 403 and asked.json()["error"] == "chat_read_mode_forbidden", asked.text
    assert judged.status_code == 403 and judged.json()["error"] == "chat_read_mode_forbidden", judged.text
    assert shown(client, worktree_chat) == []


def test_automatic_approval_replaces_only_the_approval(client, api_client, live_chat, worktree_flow, worktree_chat,
                                                       cases):
    scenario, (first, second), (run1, run2) = cases
    assert client.patch(SETTINGS, json={"case_self_check_auto_approve": True}).status_code == 200
    worker = api_client(token=live_chat(worktree_flow, worktree_chat, mode="execute").token)

    unasked = worker.post(reviews(scenario), json={"results": [verdict(first, run1)]})
    request = requested(worker, scenario, first)
    judged = worker.post(reviews(scenario), json={"results": [verdict(first, run1)]})
    unlisted = worker.post(reviews(scenario), json={"results": [verdict(second, run2)]})

    assert unasked.status_code == 403, unasked.text
    assert request["status"] == "approved" and request["auto_approved"] is True
    assert judged.status_code == 200, judged.text
    assert unlisted.status_code == 403, unlisted.text


def test_the_end_of_the_chat_call_ends_its_request(client, worker_client, edit_run, cases, worktree_chat):
    scenario, (first, _second), _runs = cases
    request = requested(worker_client, scenario, first)
    edit_run.finish()

    late = decide(client, request)

    assert late.status_code == 409 and late.json()["error"]["code"] == "case_self_check_run_ended", late.text
    row, = shown(client, worktree_chat)
    assert row["status"] == "cancelled" and row["ended_at"]


def test_a_person_and_the_cards_review_ai_judge_without_a_request(client, api_client, cases, admin_user):
    from flowgate.workspace.document.repository import documents

    scenario, (first, second), (run1, run2) = cases
    anchor = documents.get_by_id(scenario["anchor_doc_id"])
    review_ai = api_client(token=tokens.issue_worker_token(anchor, admin_user, action_scope="review")["raw_token"])

    person = client.post(reviews(scenario), json={"results": [verdict(first, run1)]})
    card = review_ai.post(reviews(scenario), json={"results": [verdict(second, run2, "fail")]})
    asked = ask(review_ai, scenario, first)

    assert person.status_code == 200, person.text
    assert card.status_code == 200, card.text
    assert asked.status_code == 403 and asked.json()["error"]["code"] == "case_self_check_forbidden", asked.text
