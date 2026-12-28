"""[Allow this time]: a press on a blocked answer lets the one call it starts do what the level high refused."""
import itertools
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException

from flowgate.interaction.chat.repository import chat_edge_allowances, chat_edge_calls
from testkit import wait
from testkit.seed import chat_edge, flow_workflow, workspace_conversation

WRITE = {"path": "made.txt", "content": "x\n"}
MARKER = "<!--fg-edge-allow: Fix the save button without investigation-->"
_requests = itertools.count(1)


@pytest.fixture
def talk(worktree_flow, worktree_chat, admin_user):
    """The chat of a Flow without investigation and design, whose first message asks for work; its user is at high."""
    flow_workflow.filed_document(worktree_flow, admin_user, type_code="R")
    workspace_conversation.add_user_turn(worktree_chat, admin_user, "Fix the save button.")
    chat_edge.pick(admin_user, "high")
    return worktree_chat


@pytest.fixture
def blocked(api_client, talk, admin_user):
    """The number of an answer whose edit-mode call was refused a source change."""
    issued = chat_edge.issue(talk, admin_user, "edit")
    worker = api_client(token=issued["raw_token"])
    assert worker.post("/api/v1/remote/write", json=WRITE).status_code == 409
    return chat_edge.answer(worker, talk, issued)


@pytest.fixture
def allowance(client, talk, blocked):
    return chat_edge.press(client, talk, blocked).json()["allowance"]["allowance_id"]


@pytest.fixture
def blocked_run(live_chat, api_client, client, worktree_flow, talk):
    """``blocked_run(mode, around=None, first=None)``: a finished run whose source change was refused and, with
    ``around``, whose AI wrote that file past the server; ``first(worker)`` comes before the refused request. The
    allowance of its answer."""
    def go(mode: str, around: str | None = None, first=None) -> str:
        run = live_chat(worktree_flow, talk, mode=mode)
        worker = api_client(token=run.token)
        if first:
            first(worker)
        assert worker.post("/api/v1/remote/write", json=WRITE).status_code == 409
        if around:
            (worktree_flow["path"] / around).write_text("x\n", encoding="utf-8")
        message = {"commit_message": "chore(chat): leave a file"} if around else {}
        seq = chat_edge.answer(worker, talk, run.record, **message)
        run.finish()
        run.ended()
        return chat_edge.press(client, talk, seq).json()["allowance"]["allowance_id"]

    return go


@pytest.fixture
def start(client, ai_executor, worktree_flow, talk):
    """``start(allowance_id)``: the start request the button sends."""
    def go(allowance_id: str):
        _, module, number = worktree_flow["group_id"].split(".")
        return client.post("/api/v1/ai-invoke/start", json={
            "project": worktree_flow["project_id"], "module": module, "group": number, "doc_ref": talk["doc_id"],
            "action_scope": "chat", "mode": "single", "client_request_id": f"allow-request-{next(_requests):06d}",
            "edge_allowance_id": allowance_id})

    return go


def state(allowance_id: str) -> str:
    return chat_edge_allowances.get(allowance_id)["state"]


def access_of(token_id: str) -> str:
    from flowgate.account.identity.repository import tokens

    return tokens.get_by_id(token_id)["source_access"]


def run_id_of(response) -> str:
    assert response.status_code == 200, response.text
    return (response.json().get("run") or response.json())["run_id"]


def test_only_the_person_who_called_the_ai_presses_and_a_second_press_is_the_same_one(
        client, api_client, member_client, talk, blocked, admin_user):
    worker = api_client(token=chat_edge.issue(talk, admin_user, "edit")["raw_token"])

    first = client.post(f"/api/v1/documents/{talk['doc_id']}/conversation/turns/{blocked}/edge-allowance", json={})
    second = chat_edge.press(client, talk, blocked)
    by_ai, by_other = chat_edge.press(worker, talk, blocked), chat_edge.press(member_client, talk, blocked)
    on_message, on_nothing = chat_edge.press(client, talk, 1), chat_edge.press(client, talk, 99)

    assert (first.status_code, first.json()) == (200, second.json()), first.text
    allowed = first.json()["allowance"]
    assert allowed == {"allowance_id": allowed["allowance_id"], "state": "ready", "doc_id": talk["doc_id"],
                       "turn_seq": blocked}
    assert by_ai.status_code == 401, by_ai.text
    assert [(answer.status_code, answer.json()["detail"]["code"]) for answer in (by_other, on_message, on_nothing)] == [
        (403, "chat_edge_allowance_forbidden"), (409, "chat_edge_not_blocked"), (404, "chat_edge_allowance_not_found")]
    assert chat_edge.shown(client, talk)[blocked]["allow"] == {
        "text": None, "action": "source_change", "missing_steps": ["investigation", "design"],
        "participant_key": f"user:{admin_user['user_id']}", "allowed": False}


def test_a_chat_that_is_not_there_is_told_by_the_code_after_the_login_and_before_the_permission(
        client, api_client, member_client, outsider_client, talk, blocked, admin_user):
    missing = {"doc_id": f"{talk['group_id']}.9999-CH"}
    worker = api_client(token=chat_edge.issue(talk, admin_user, "edit")["raw_token"])

    told = [chat_edge.press(person, missing, 1) for person in (client, member_client, outsider_client)]
    not_signed_in = [chat_edge.press(caller, missing, 1).status_code for caller in (api_client(), worker)]
    not_permitted = chat_edge.press(outsider_client, talk, blocked)

    assert [(answer.status_code, answer.json()["detail"]["code"]) for answer in told] == [
        (404, "chat_edge_allowance_not_found")] * 3
    assert not_signed_in == [401, 401]
    assert (not_permitted.status_code, not_permitted.json()) == (403, {"detail": "Forbidden"})


def test_one_call_changes_the_source_and_the_next_is_refused_again(client, api_client, talk, blocked, allowance, admin_user):
    allowed = chat_edge.issue(talk, admin_user, "edit", edge_allowance_id=allowance)
    with pytest.raises(HTTPException) as second:
        chat_edge.issue(talk, admin_user, "edit", edge_allowance_id=allowance)
    assert (state(allowance), second.value.detail["code"]) == ("held", "chat_edge_allowance_in_use")
    worker = api_client(token=allowed["raw_token"])

    written = [worker.post("/api/v1/remote/write", json={**WRITE, "path": name}) for name in ("a.txt", "b.txt")]
    following = api_client(token=chat_edge.issue(talk, admin_user, "edit")["raw_token"])
    refused = following.post("/api/v1/remote/write", json=WRITE)
    pressed = chat_edge.press(client, talk, blocked)

    assert [answer.status_code for answer in written] == [200, 200]
    assert (state(allowance), refused.status_code) == ("used", 409)
    assert (pressed.status_code, pressed.json()["detail"]["code"]) == (409, "chat_edge_allowance_used")
    assert chat_edge.shown(client, talk)[blocked]["allow"]["allowed"] is True


def test_the_allowance_never_lifts_the_reading_mode(api_client, talk, worktree_flow, allowance, admin_user):
    worker = api_client(token=chat_edge.issue(talk, admin_user, "read_only", edge_allowance_id=allowance)["raw_token"])

    written = worker.post("/api/v1/remote/write", json=WRITE)
    uploaded = worker.post(f"/api/v1/projects/{worktree_flow['project_id']}/files/upload",
                           data={"target_path": "", "group_id": worktree_flow["group_id"]},
                           files=[("files[]", ("up.txt", b"x"))])

    assert (written.status_code, uploaded.status_code) == (403, 403), uploaded.text
    assert uploaded.json()["detail"]["code"] == "chat_edit_mode_required"
    assert state(allowance) == "held"


def test_two_starts_make_one_call_and_a_call_that_never_started_gives_the_allowance_back(
        client, ai_executor, blocked_run, start, talk):
    allowance = blocked_run("edit")
    calls = len(ai_executor.calls)
    ai_executor.hold()
    with ThreadPoolExecutor(2) as pool:
        answers = list(pool.map(start, [allowance, allowance]))
    assert sorted(answer.status_code for answer in answers) == [200, 409], [answer.text for answer in answers]
    [first] = [answer for answer in answers if answer.status_code == 200]
    wait.until(lambda: len(ai_executor.calls) > calls, timeout=10, message="no provider call")
    assert state(allowance) == "held"

    ai_executor.answer("spawn_failed", "no command")
    ai_executor.release()
    wait.until(lambda: client.get(f"/api/v1/ai-invoke/{run_id_of(first)}").json()["status"] == "finished", timeout=10,
               message="the failed call did not end")
    assert state(allowance) == "ready"

    ai_executor.hold()
    run_id = run_id_of(start(allowance))
    wait.until(lambda: len(ai_executor.calls) > calls + 1, timeout=10, message="no second provider call")
    assert client.post(f"/api/v1/ai-invoke/{run_id}/cancel").status_code == 200
    ai_executor.release()
    wait.until(lambda: state(allowance) == "used", timeout=10, message="a call stopped at work kept its allowance")
    assert len(ai_executor.calls) == calls + 2


@pytest.mark.parametrize("around, picked, access", [
    (None, None, "read_write"), ("around.txt", None, "read"), (None, "read_only", "read")])
def test_an_edit_once_that_changed_nothing_goes_on_in_the_allowed_call(
        client, ai_executor, blocked_run, start, worktree_flow, around, picked, access):
    allowance = blocked_run("edit_once", around)
    if picked:
        scope = {"project_id": worktree_flow["project_id"], "group_id": worktree_flow["group_id"]}
        assert client.patch("/api/v1/me/chat-settings", params=scope, json={"source_access_mode": picked}).status_code == 200
    calls = len(ai_executor.calls)

    run_id_of(start(allowance))

    wait.until(lambda: len(ai_executor.calls) > calls, timeout=10, message="no provider call")
    assert access_of(ai_executor.calls[-1]["run"]["token_id"]) == access
    wait.until(lambda: state(allowance) == "used", timeout=10, message="the allowed call did not end")


def test_a_patch_that_failed_before_the_refusal_keeps_the_edit_once(
        ai_executor, blocked_run, start, worktree_flow, admin_user):
    _, design = [flow_workflow.filed_document(worktree_flow, admin_user, type_code=kind, doc_review_status="approved")
                 for kind in ("NR", "D")]

    def first(worker):
        failed = worker.post("/api/v1/remote/patch", json={
            "path": "README.md", "old_string": "not in the file", "new_string": "x"})
        assert failed.status_code == 404, failed.text
        flow_workflow.set_review_status(design, "rejected")

    allowance = blocked_run("edit_once", first=first)
    calls = len(ai_executor.calls)

    run_id_of(start(allowance))

    wait.until(lambda: len(ai_executor.calls) > calls, timeout=10, message="no provider call")
    assert access_of(ai_executor.calls[-1]["run"]["token_id"]) == "read_write"
    wait.until(lambda: state(allowance) == "used", timeout=10, message="the allowed call did not end")


@pytest.mark.parametrize("ending", ["spawn_failed", "cancelled"])
def test_an_edit_once_whose_allowed_call_never_started_edits_in_the_next_one(
        client, api_client, ai_executor, blocked_run, start, stop_when_held, ending):
    allowance = blocked_run("edit_once")
    if ending == "cancelled":
        calls = len(ai_executor.calls)
        stop_when_held()
        stopped = start(allowance)
        assert (stopped.status_code, stopped.json()["code"], len(ai_executor.calls)) == (409, "start_cancelled", calls)
    else:
        ai_executor.answer("spawn_failed", "no command")
        run_id = run_id_of(start(allowance))
        wait.until(lambda: client.get(f"/api/v1/ai-invoke/{run_id}").json()["status"] == "finished", timeout=10,
                   message="the failed call did not end")
    assert state(allowance) == "ready"
    calls = len(ai_executor.calls)

    ai_executor.hold()
    run_id_of(start(allowance))
    wait.until(lambda: len(ai_executor.calls) > calls, timeout=10, message="no provider call")
    written = api_client(token=ai_executor.calls[-1]["run"]["raw_token"]).post("/api/v1/remote/write", json=WRITE)
    ai_executor.release()

    assert (written.status_code, state(allowance)) == (200, "used"), written.text


def test_an_answer_that_stopped_by_itself_has_the_button_and_no_ai_reads_its_marker(client, api_client, talk, admin_user):
    def answered(body: str) -> int:
        issued = chat_edge.issue(talk, admin_user, "edit")
        return chat_edge.answer(api_client(token=issued["raw_token"]), talk, issued, body)

    seq, plain = answered(f"No investigation yet.\n{MARKER}"), answered(f"```\n{MARKER}\n```")
    chat_edge.pick(admin_user, "base")
    reader = api_client(token=chat_edge.issue(talk, admin_user, "edit")["raw_token"])

    read = reader.get(f"/api/v1/conversation/{talk['doc_id']}/turns").json()["turns"]
    whole = reader.get(f"/api/v1/document/{talk['doc_id']}")
    screen = chat_edge.shown(client, talk)

    assert screen[seq]["allow"]["text"] == "Fix the save button without investigation" and screen[plain] is None
    assert {turn["seq"]: turn["body"] for turn in read}[seq] == "No investigation yet."
    assert all("edge_context" not in turn for turn in read)
    assert whole.status_code == 200 and f"yet.\n{MARKER}" not in whole.json()["content"]
    assert chat_edge.press(client, talk, seq).status_code == 200


def test_the_allowed_call_is_told_which_work_by_the_numbers(talk, blocked, allowance, admin_user, client):
    issued = chat_edge.issue(talk, admin_user, "edit", edge_allowance_id=allowance)
    told = {locale: chat_edge.cli(talk, admin_user, "edit", locale, issued=issued)[0] for locale in chat_edge.LOCALES}
    deleted = client.patch(f"/api/v1/documents/{talk['doc_id']}/conversation/turns/1",
                           json={"expected_version": 1, "delete": True})
    later = chat_edge.cli(talk, admin_user, "edit", issued=issued)[0]

    assert f"1번 메시지에서 시킨 일 가운데 {blocked}번 답에서 하지 않은 일" in told["ko"].rsplit("\n\n", 1)[1]
    assert f"the work that message 1 asked for and answer {blocked} did not do" in told["en"].rsplit("\n\n", 1)[1]
    assert f"1番のメッセージで頼まれたことのうち{blocked}番の回答" in told["ja"].rsplit("\n\n", 1)[1]
    assert deleted.status_code == 200, deleted.text
    assert f"눌러 시작했다. {blocked}번 답에서 하지 않은 일을" in later.rsplit("\n\n", 1)[1]
    assert chat_edge_calls.get(issued["token_id"])["allowance_id"] == allowance
