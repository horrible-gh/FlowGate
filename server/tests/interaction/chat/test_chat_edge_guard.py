"""The level high on the server: with a step missing, every path on which a chat AI changes the source is refused, and at
the other levels, for a person and with every step there, none is."""
import pytest

from flowgate.interaction.chat.repository import chat_edge_calls
from testkit import git, wait
from testkit.seed import chat_edge, flow_workflow

MISSING = ["investigation", "design"]
CODE = "chat_edge_step_missing"


@pytest.fixture
def requirement(worktree_flow, admin_user):
    return flow_workflow.filed_document(worktree_flow, admin_user, type_code="R")


@pytest.fixture
def steps_done(worktree_flow, requirement, admin_user):
    return {kind: flow_workflow.filed_document(worktree_flow, admin_user, type_code=kind, doc_review_status="approved")
            for kind in ("NR", "D")}


@pytest.fixture
def calling(api_client, worktree_chat, admin_user):
    """``calling(level, mode="edit")``: the AI of a new chat call at ``level``, and its token."""
    def go(level: str, mode: str = "edit"):
        chat_edge.pick(admin_user, level)
        issued = chat_edge.issue(worktree_chat, admin_user, mode)
        return api_client(token=issued["raw_token"]), issued["token_id"]

    return go


def status_of(flow) -> str:
    return git.run(["status", "--porcelain"], flow["path"])


def refusal_of(response) -> tuple:
    """``(status, code, missing steps)`` of the two shapes a refusal has on these paths."""
    body = response.json()
    told = body.get("detail") if isinstance(body.get("detail"), dict) else body.get("error")
    if not isinstance(told, dict):
        return response.status_code, None, None
    return response.status_code, told.get("code"), told.get("missing_steps", (told.get("details") or {}).get("missing_steps"))


def requests_on_every_path(worker, flow, chat, requirement, test_document) -> dict:
    """``{path: request to send}``, to be sent in this order: the one that ends the Flow is last."""
    project, group = flow["project_id"], flow["group_id"]

    def remote(op, **body):
        return lambda: worker.post(f"/api/v1/remote/{op}", json=body)

    def delete(path, kind):
        return lambda: worker.request("DELETE", f"/api/v1/projects/{project}/files",
                                      json={"path": path, "type": kind, "group_id": group})

    return {
        "write": remote("write", path="made.txt", content="x\n"),
        "patch": remote("patch", path="README.md", old_string="hello", new_string="bye"),
        "move": remote("move", source_path="shared.txt", target_path="moved.txt"),
        "remove": remote("remove", path="README.md"),
        "attachment": lambda: worker.post(f"/api/v1/document/{chat['doc_id']}/attachments/none.txt/copy", json={}),
        "upload": lambda: upload(worker, flow, "folder/up.txt", b"x"),
        "delete": delete("none.txt", "file"),
        "delete folder": delete("folder", "folder"),
        "test file": lambda: worker.put(f"/api/v1/documents/{test_document['doc_id']}/test-spec/assets/a.py",
                                        json={"expected_hash": "0" * 64, "content": "x"}),
        "advance": lambda: worker.post(f"/api/v1/workflow/{requirement['doc_id']}/advance", json={}),
        "advance rpc": lambda: worker.post("/api/v1/workflow/advance", json={"doc_id": requirement["doc_id"]}),
        "module": lambda: worker.patch(f"/api/v1/projects/{project}/modules/side", json={"name": "renamed"}),
        "dispose": lambda: worker.post(f"/api/v1/groups/{group}/dispose", json={"reason_option": "other"}),
    }


def upload(worker, flow, name: str, content: bytes):
    return worker.post(f"/api/v1/projects/{flow['project_id']}/files/upload",
                       data={"target_path": "", "group_id": flow["group_id"]}, files=[("files[]", (name, content))])


PASSING = ("write", "patch", "move", "remove", "upload", "delete folder", "module", "dispose")


@pytest.fixture
def test_document(client, worktree_flow, admin_user):
    """A test document of the Flow, in a project with a second module ``side`` to rename."""
    module = client.post(f"/api/v1/projects/{worktree_flow['project_id']}/modules", json={"name": "side", "title": "Side"})
    assert module.status_code == 201, module.text
    return flow_workflow.filed_document(worktree_flow, admin_user, type_code="TS")


@pytest.mark.parametrize("level", ["high", "mid"])
def test_a_missing_step_closes_every_path_of_the_level_high_only(calling, worktree_flow, worktree_chat, requirement,
                                                                 test_document, level):
    worker, token_id = calling(level)

    requests = requests_on_every_path(worker, worktree_flow, worktree_chat, requirement, test_document)
    answers = {path: send() for path, send in requests.items()}

    if level == "high":
        assert {path: refusal_of(answer) for path, answer in answers.items()} == dict.fromkeys(answers, (409, CODE, MISSING))
        assert status_of(worktree_flow) == ""
        call = chat_edge_calls.get(token_id)
        assert (call["blocked_action"], call["missing_steps"], call["changed_source"]) == (
            "source_change", "investigation,design", 0)
    else:
        assert {path: answer.text for path, answer in answers.items() if "chat_ed" in answer.text} == {}
        assert {path: answers[path].status_code for path in PASSING} == dict.fromkeys(PASSING, 200)


def test_only_a_request_that_changed_the_source_counts_as_a_change(calling, worktree_flow, worktree_chat, requirement,
                                                                   steps_done, test_document):
    worker, token_id = calling("high")
    readme = (worktree_flow["path"] / "README.md").read_bytes()
    (worktree_flow["path"] / "alias.md").symlink_to("README.md")

    def remote(op, **body):
        answer = worker.post(f"/api/v1/remote/{op}", json=body)
        return answer.status_code if answer.json()["ok"] else answer.json()["error"]["code"]

    without_change = [
        remote("patch", path="README.md", old_string="not in the file", new_string="x"),
        remote("write", path="README.md", content="x", mode="create"),
        remote("write", path="alias.md", content="x"),      # refused by the file policy of the work folder
        remote("remove", path="none.txt"),
        remote("write", path="README.md", content=readme.decode("utf-8")),
        upload(worker, worktree_flow, "README.md", readme).status_code]
    before = chat_edge_calls.get(token_id)["changed_source"]
    counted = {}
    for path, send in requests_on_every_path(worker, worktree_flow, worktree_chat, requirement, test_document).items():
        chat_edge_calls.update(token_id, "2026-01-01T00:00:00Z", changed_source=0)
        succeeded = send().status_code in (200, 201)
        counted[path] = (succeeded, bool(chat_edge_calls.get(token_id)["changed_source"]))

    assert (without_change, before) == (
        ["not_found", "conflict", "SOURCE_PATH_ALIAS_NOT_ALLOWED", "not_found", 200, 200], 0)
    assert {path: counted[path] for path in PASSING} == dict.fromkeys(PASSING, (True, True))
    assert {path: told for path, told in counted.items() if told[0] != told[1]} == {}


def test_the_level_high_reads_and_writes_documents_and_changes_the_source_once_every_step_is_there(
        calling, client, worktree_flow, requirement, steps_done, admin_user):
    worker, token_id = calling("high")
    flow_workflow.set_review_status(steps_done["D"], "rejected")
    refused = worker.post("/api/v1/remote/write", json={"path": "made.txt", "content": "x\n"})
    read = worker.post("/api/v1/remote/read", json={"path": "README.md"})
    person = client.post(f"/api/v1/projects/{worktree_flow['project_id']}/files/upload",
                         data={"target_path": "", "group_id": worktree_flow["group_id"]},
                         files=[("files[]", ("up.txt", b"x"))])
    flow_workflow.set_review_status(steps_done["D"], "approved")
    written = worker.post("/api/v1/remote/write", json={"path": "made.txt", "content": "x\n"})

    assert refusal_of(refused) == (409, CODE, ["design"])
    assert (read.status_code, person.status_code, written.status_code) == (200, 200, 200), written.text
    assert chat_edge_calls.get(token_id)["changed_source"] == 1


def test_steps_that_cannot_be_judged_refuse_as_well(calling, worktree_flow, requirement, admin_user):
    flow_workflow.filed_document(worktree_flow, admin_user, type_code="R")
    worker, _token_id = calling("high")

    refused = worker.post("/api/v1/remote/write", json={"path": "made.txt", "content": "x\n"})

    assert refusal_of(refused) == (409, "chat_edge_check_failed", [])


def test_reading_mode_is_told_of_its_mode_first(calling, requirement):
    worker, token_id = calling("high", "read_only")

    refused = worker.post("/api/v1/remote/write", json={"path": "made.txt", "content": "x\n"})

    assert refusal_of(refused)[:2] == (403, "forbidden")
    assert chat_edge_calls.get(token_id)["blocked_action"] is None


def test_only_commands_that_read_run_and_an_approval_is_judged_again(
        live_chat, api_client, client, commands_of, worktree_flow, worktree_chat, script, steps_done, admin_user):
    from flowgate.interaction.chat.runtime import command as earlier_commands

    chat_edge.pick(admin_user, "high")
    run = live_chat(worktree_flow, worktree_chat, mode="edit")
    worker = api_client(token=run.token)
    write = {"program": "python", "args": [script("write.py")], "wait_seconds": 0}
    asked = worker.post("/api/v1/chat-commands", json=write)
    assert asked.json()["request"]["status"] == "pending_approval", asked.text
    flow_workflow.set_review_status(steps_done["NR"], "rejected")

    decided = client.post(f"/api/v1/chat-commands/{asked.json()['request']['request_id']}/decision",
                          json={"decision": "approve"})
    refused = worker.post("/api/v1/chat-commands", json=write)
    read = worker.post("/api/v1/chat-commands", json={"program": "git", "args": ["status"], "wait_seconds": 0})
    with pytest.raises(earlier_commands.ChatCommandError) as earlier:
        earlier_commands.create_request(run.record, {"program": "python", "args": ["write.py"]})

    assert (decided.status_code, decided.json()["error"]["code"]) == (409, CODE), decided.text
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, CODE), refused.text
    assert (earlier.value.status, earlier.value.code) == (409, CODE)
    assert read.json()["request"]["status"] == "pending_approval", read.text
    assert {row["request_id"]: row["status"] for row in commands_of(worktree_chat["doc_id"])} == {
        asked.json()["request"]["request_id"]: "cancelled", read.json()["request"]["request_id"]: "pending_approval"}


@pytest.mark.parametrize("tried", [False, True], ids=["no-request", "after-a-failed-patch"])
def test_a_change_made_around_the_server_is_told_and_not_committed(
        live_chat, api_client, client, worktree_flow, worktree_chat, steps_done, admin_user, tried):
    chat_edge.pick(admin_user, "high")
    run = live_chat(worktree_flow, worktree_chat, mode="edit")
    if tried:
        failed = api_client(token=run.token).post("/api/v1/remote/patch", json={
            "path": "README.md", "old_string": "not in the file", "new_string": "x"})
        assert failed.status_code == 404, failed.text
    flow_workflow.set_review_status(steps_done["D"], "rejected")
    before = git.run(["rev-parse", "HEAD"], worktree_flow["path"])
    (worktree_flow["path"] / "around.txt").write_text("x\n", encoding="utf-8")

    run.finish()

    turns = f"/api/v1/documents/{worktree_chat['doc_id']}/conversation/turns"
    wait.until(lambda: "around.txt" in client.get(turns).text, timeout=10, message="the leftover file was not told")
    assert git.run(["rev-parse", "HEAD"], worktree_flow["path"]) == before
    assert "around.txt" in status_of(worktree_flow)
