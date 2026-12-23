"""Test card scenario evidence (F198-4 design 3.5): the preview of a file, and a delete through the evidence delete
request flow or the Flow's attachment delete."""
import pytest

from flowgate.delivery.gate import run_folders
from flowgate.delivery.verify.repository import scenario_store
from flowgate.delivery.verify.runs import delete_requests
from flowgate.flow.card.scenario import service
from testkit import seed
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401 -- fixtures
from testkit.fakes.flow_card_scenario import failing_attachment_rows, scenario_evidence_limit  # noqa: F401 -- fixtures
from testkit.fakes.temp_folders import made_run_folders, no_default_temp  # noqa: F401 -- fixtures
from testkit.seed import flow_card, images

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
def actor(admin_user):
    return {"kind": "human", "user_id": admin_user["user_id"], "name": "tester", "is_admin": True}


def _refused(call, *args, **kwargs):
    with pytest.raises(service.HTTPException) as refused:
        call(*args, **kwargs)
    return refused.value.status_code, refused.value.detail["error"]


def _change_seq(scenario):
    return scenario_store.get_scenario(scenario["scenario_id"])["change_seq"]


# ── 3.5 evidence ───────────────────────────────────────────────────────────────────────────────────────────────────

PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")


def test_an_evidence_preview_shows_text_an_image_or_a_file(scenario, actor):
    manual, = service.register_cases(scenario, [_case("TC-001", MANUAL)], by="ai")
    run, = service.start_runs(scenario, [manual["case_id"]], actor)

    def preview(filename, data):
        row = service.upload_evidence(run, filename=filename, data=data, kind="screenshot", actor=actor)
        return service.preview_evidence(scenario_store.get_evidence(row["evidence_id"]))

    assert preview("rows.txt", b"one\ntwo\n") == {"kind": "text", "text": "one\ntwo"}
    image = preview("page.png", PNG)
    assert image["kind"] == "image" and image["src"].startswith("data:image/png;base64,")
    assert preview("dump.bin", b"\x00\x01") == {"kind": "file"}


def _evidence(scenario, actor, data=b"two rows\n"):
    manual, = service.register_cases(scenario, [_case("TC-001", MANUAL)], by="ai")
    run, = service.start_runs(scenario, [manual["case_id"]], actor)
    row = service.upload_evidence(run, filename="page.txt", data=data, kind="screenshot", actor=actor)
    return scenario_store.get_evidence(row["evidence_id"])


def test_a_large_evidence_file_is_kept_in_the_work_folder_of_the_flow(client, flow, scenario, actor, no_default_temp,
                                                                      made_run_folders):
    manual, = service.register_cases(scenario, [_case("TC-001", MANUAL)], by="ai")
    run, = service.start_runs(scenario, [manual["case_id"]], actor)
    root = run_folders.tmp_root(flow["project_id"], flow["group_id"])

    response = client.post(f"/api/v1/test-case-runs/{run['exec_id']}/evidence", data={"kind": "screenshot"},
                           files={"file": ("page.bin", b"x" * (1024 * 1024 + 1))})

    assert response.status_code == 201, response.text
    assert [(folder.parent, folder.name.split("-")[0]) for folder in made_run_folders] == [(root, "upload")]
    assert list(root.iterdir()) == []


def test_an_evidence_delete_request_is_decided_in_the_delete_request_flow(scenario, actor, admin_user):
    evidence = _evidence(scenario, actor)

    asked = service.request_evidence_delete(evidence, admin_user)
    assert asked["evidence"]["state"] == "delete_requested" and asked["request"]["status"] == "pending"
    assert asked["request"]["ts_doc_id"] == scenario["anchor_doc_id"]
    delete_requests.decide(asked["request"]["request_id"], admin_user, {"decision": "reject"})
    assert scenario_store.get_evidence(evidence["evidence_id"])["state"] == "active"

    asked = service.request_evidence_delete(scenario_store.get_evidence(evidence["evidence_id"]), admin_user)
    decided = delete_requests.decide(asked["request"]["request_id"], admin_user, {"decision": "delete"})

    assert decided["status"] == "deleted", decided
    gone = scenario_store.get_evidence(evidence["evidence_id"])
    assert gone["state"] == "deleted"
    assert _refused(service.evidence_file, gone) == (404, "evidence_file_missing")


def test_a_persons_delete_request_is_decided_in_the_flows_chat(client, flow, scenario, actor, admin_user):
    from flowgate.workspace.conversation.repository import conversation_turns
    seed.conversations.create_conversation(flow, seed.users.create_admin())
    chat = seed.conversations.create_conversation(flow, admin_user)["doc_id"]
    evidence = _evidence(scenario, actor)

    asked = client.post(f"/api/v1/test-case-evidence/{evidence['evidence_id']}/delete-request")

    assert asked.status_code == 200, asked.text
    [group] = client.get(f"/api/v1/chat-activity/{chat}").json()["evidence_deletes"]
    assert [row["request_id"] for row in group["requests"]] == [asked.json()["request"]["request_id"]]
    assert (group["pending"], group["anchor_seq"], group["anchor_position"]) == (
        1, conversation_turns.current_head_seq(chat), "after")
    decided = client.post("/api/v1/evidence-delete-requests/" + group["requests"][0]["request_id"] + "/decision",
                          json={"decision": "delete"})
    assert decided.status_code == 200 and decided.json()["request"]["status"] == "deleted", decided.text
    assert scenario_store.get_evidence(evidence["evidence_id"])["state"] == "deleted"


def test_a_chat_ai_asks_to_delete_a_test_cards_evidence_by_its_id_or_its_attachment_key(flow, scenario, actor,
                                                                                       admin_user):
    from flowgate.workspace.document.attachments import flow as flow_files
    chat = seed.conversations.create_conversation(flow, admin_user)["doc_id"]
    evidence = _evidence(scenario, actor)
    key = flow_files.key(service._attachment(evidence))
    seq = _change_seq(scenario)
    requester = {"project_id": flow["project_id"], "flow_id": flow["group_id"], "source_doc_id": chat,
                 "ai_run_id": "run-1", "requested_by": admin_user["user_id"]}

    def ask(name):
        return delete_requests.create(requester, {"items": [{"ts_doc_id": scenario["anchor_doc_id"], "key": name}]},
                                      retention_days=7, card_name=lambda doc: "card")

    asked, again, unknown = ask(evidence["evidence_id"]), ask(key), ask("tce_missing")

    [row] = asked["requests"]
    assert asked["refused"] == [] and [r["request_id"] for r in again["requests"]] == [row["request_id"]]
    assert (row["status"], row["key"], row["case_id"], row["kind"]) == ("pending", key, "TC-001", "screenshot")
    assert unknown["requests"] == [] and unknown["refused"][0]["code"] == "evidence_not_found"
    assert scenario_store.get_evidence(evidence["evidence_id"])["state"] == "delete_requested"
    assert _change_seq(scenario) == seq + 1
    delete_requests.decide(row["request_id"], admin_user, {"decision": "reject"})
    assert scenario_store.get_evidence(evidence["evidence_id"])["state"] == "active"
    [row] = ask(key)["requests"]
    assert delete_requests.decide(row["request_id"], admin_user, {"decision": "delete"})["status"] == "deleted"
    assert scenario_store.get_evidence(evidence["evidence_id"])["state"] == "deleted"


def test_an_upload_past_the_evidence_limit_says_so_and_how_many_files_are_of_earlier_runs(
        client, scenario, actor, scenario_evidence_limit):
    manual, = service.register_cases(scenario, [_case("TC-001", MANUAL)], by="ai")
    earlier, = service.start_runs(scenario, [manual["case_id"]], actor)
    service.upload_evidence(earlier, filename="one.txt", data=b"one\n", kind="screenshot", actor=actor)
    service.record_result(earlier, {"state": "done", "outcome": "pass"}, actor)
    run, = service.start_runs(scenario, [manual["case_id"]], actor)
    service.upload_evidence(run, filename="two.txt", data=b"two\n", kind="screenshot", actor=actor)
    scenario_evidence_limit(2)

    refused = client.post(f"/api/v1/test-case-runs/{run['exec_id']}/evidence", data={"kind": "screenshot"},
                          files={"file": ("three.txt", b"three\n", "text/plain")})

    assert refused.status_code == 409, refused.text
    body = refused.json()
    assert "1 of them from earlier runs" in body.pop("message")
    assert body == {"error": "ATTACHMENT_LIMIT_REACHED", "reason": "evidence_limit", "limit": 2, "removable": 1,
                    "scenario_id": scenario["scenario_id"]}


# ── an image of a new run replaces those of the case's earlier runs ─────────────────────────────────────────────────

@pytest.fixture
def new_run(scenario, actor, clock):
    """``new_run(case)``: the case's next run, started a minute after the one before."""
    def start(case):
        clock.advance(minutes=1)
        run, = service.start_runs(scenario, [case["case_id"]], actor)
        return run

    return start


def _add(run, actor, filename, data):
    row = service.upload_evidence(run, filename=filename, data=data, kind="screenshot", actor=actor)
    return row["evidence_id"]


def _end(run, actor):
    service.record_result(run, {"state": "done", "outcome": "pass"}, actor)


def _state(evidence_id):
    return scenario_store.get_evidence(evidence_id)["state"]


def _path(evidence_id):
    return service.evidence_file(scenario_store.get_evidence(evidence_id))[0]


def _history(path):
    folder = path.parent / ".history"
    return list(folder.iterdir()) if folder.exists() else []


def test_an_image_of_a_new_run_deletes_only_the_images_of_the_cases_earlier_runs(scenario, actor, new_run):
    case, other = service.register_cases(scenario, [_case("TC-001", MANUAL), _case("TC-002", MANUAL)], by="ai")
    first = new_run(case)
    old = [_add(first, actor, "page.png", images.flat("red")), _add(first, actor, "list.png", images.flat("blue"))]
    log = _add(first, actor, "page.txt", b"two rows\n")
    paths = [_path(evidence) for evidence in old]
    _end(first, actor)
    elsewhere = _add(new_run(other), actor, "page.png", images.flat("red"))
    seq = _change_seq(scenario)
    second = new_run(case)

    text = _add(second, actor, "again.txt", b"three rows\n")
    assert [_state(evidence) for evidence in old] == ["active", "active"]
    new = [_add(second, actor, "page.png", images.flat("green")), _add(second, actor, "detail.png", images.flat("white"))]

    assert [_state(evidence) for evidence in old] == ["deleted", "deleted"]
    assert [path.exists() for path in paths] == [False, False] and _history(paths[0]) == []
    assert [_state(evidence) for evidence in (log, elsewhere, text, *new)] == ["active"] * 5
    assert all(_path(evidence).is_file() for evidence in (log, elsewhere, text, *new))
    assert scenario_store.get_run(first["exec_id"])["outcome"] == "pass"
    assert _change_seq(scenario) > seq


def test_an_image_that_cannot_be_stored_leaves_the_earlier_image(scenario, actor, new_run, failing_attachment_rows):
    case, = service.register_cases(scenario, [_case("TC-001", MANUAL)], by="ai")
    first = new_run(case)
    old = _add(first, actor, "page.png", images.flat("red"))
    _end(first, actor)
    second = new_run(case)

    with failing_attachment_rows(), pytest.raises(RuntimeError):
        _add(second, actor, "page.png", images.flat("green"))

    assert _state(old) == "active" and _path(old).is_file()


def test_an_image_added_to_an_earlier_run_leaves_the_newer_runs_images(scenario, actor, new_run):
    case, = service.register_cases(scenario, [_case("TC-001", MANUAL)], by="ai")
    first = new_run(case)
    _end(first, actor)
    newer = _add(new_run(case), actor, "page.png", images.flat("green"))

    service.store_evidence(first, filename="late.png", data=images.flat("red"), kind="screenshot",
                           created_by_kind="human", user={"user_id": actor["user_id"], "is_admin": True})

    assert _state(newer) == "active" and _path(newer).is_file()


def test_the_images_a_new_one_replaces_take_no_place_under_the_evidence_limit(scenario, actor, new_run,
                                                                              scenario_evidence_limit):
    case, = service.register_cases(scenario, [_case("TC-001", MANUAL)], by="ai")
    first = new_run(case)
    old = _add(first, actor, "page.png", images.flat("red"))
    _end(first, actor)
    second = new_run(case)
    scenario_evidence_limit(1)

    new = _add(second, actor, "page.png", images.flat("green"))

    assert (_state(old), _state(new)) == ("deleted", "active")


def test_the_same_image_sent_again_in_a_run_is_the_evidence_already_there(scenario, actor, new_run):
    case, = service.register_cases(scenario, [_case("TC-001", MANUAL)], by="ai")
    run, sent = new_run(case), images.flat("red")

    first = _add(run, actor, "page.png", sent)

    assert _path(first).stat().st_size < len(sent)
    assert _add(run, actor, "page.png", sent) == first


def test_a_test_image_deleted_in_the_flow_leaves_no_copy(scenario, actor, admin_user, new_run):
    from flowgate.workspace.document.attachments import flow
    case, = service.register_cases(scenario, [_case("TC-001", MANUAL)], by="ai")
    evidence = _add(new_run(case), actor, "page.png", images.flat("red"))
    path, attachment = _path(evidence), service._attachment(scenario_store.get_evidence(evidence))

    flow.remove(scenario["flow_id"], flow.key(attachment), admin_user, attachment["content_sha256"])

    assert not path.exists() and _history(path) == []


def test_an_evidence_file_deleted_in_the_flow_is_deleted_evidence(scenario, actor, admin_user):
    from flowgate.workspace.document.attachments import flow
    evidence = _evidence(scenario, actor)
    seq = _change_seq(scenario)
    attachment = service._attachment(evidence)

    flow.remove(scenario["flow_id"], flow.key(attachment), admin_user, attachment["content_sha256"])

    assert scenario_store.get_evidence(evidence["evidence_id"])["state"] == "deleted"
    assert _change_seq(scenario) == seq + 1
