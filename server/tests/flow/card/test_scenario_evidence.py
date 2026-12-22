"""Test card scenario evidence (F198-4 design 3.5): the preview of a file, and a delete through the evidence delete
request flow or the Flow's attachment delete."""
import pytest

from flowgate.delivery.gate import run_folders
from flowgate.delivery.verify.repository import scenario_store
from flowgate.delivery.verify.runs import delete_requests
from flowgate.flow.card.scenario import service
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401 -- fixtures
from testkit.fakes.temp_folders import made_run_folders, no_default_temp  # noqa: F401 -- fixtures
from testkit.seed import flow_card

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


def test_an_evidence_file_deleted_in_the_flow_is_deleted_evidence(scenario, actor, admin_user):
    from flowgate.workspace.document.attachments import flow
    evidence = _evidence(scenario, actor)
    seq = _change_seq(scenario)
    attachment = service._attachment(evidence)

    flow.remove(scenario["flow_id"], flow.key(attachment), admin_user, attachment["content_sha256"])

    assert scenario_store.get_evidence(evidence["evidence_id"])["state"] == "deleted"
    assert _change_seq(scenario) == seq + 1
