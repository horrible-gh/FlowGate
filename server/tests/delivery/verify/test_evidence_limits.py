"""Test evidence is counted apart from the Flow's attachments, under its own limit per scenario; a card AI
deletes its scenario's unused files, and the same file sent again for the same case is reused."""
import io
import json

from starlette.datastructures import UploadFile

from flowgate.infra import db  # noqa: F401  (loaded first: some flowgate modules imported first form a circular import)
from testkit.fakes.delivery_verify import evidence_with_room, report_lists  # noqa: F401 -- fixtures
from testkit.seed import delivery_verify, images
from testkit.seed import help as help_seed
from testkit.seed import workspace_document_requests as requests_seed


def upload(client, doc, name="out.txt", data=b"hello\n"):
    return client.post(f"/api/v1/documents/{doc['doc_id']}/test-spec/cases/TC-001/evidence",
                       files={"file": (name, data, "text/plain")}, data={"kind": "output", "attempt": "1"})


def limit_to(flow, count):
    from flowgate.workspace.document.attachments.requests import settings

    settings.save_project(flow["project_id"], {"max_test_evidence_per_card": count}, None)


def flow_rows(flow):
    from flowgate.workspace.document.attachments import flow as flow_files

    return flow_files.rows(flow["group_id"])


def owner_doc_id(flow, user):
    from flowgate.workspace.document.attachments import flow as flow_files

    return flow_files.context(flow["group_id"], user)["doc_id"]


def test_more_than_200_evidence_files_do_not_block_a_direct_upload_or_an_ai_approval(client, flow, admin_user, spec_ts):
    from flowgate.workspace.document.attachments.registry import registry_insert

    owner = owner_doc_id(flow, admin_user)
    for n in range(201):
        registry_insert(doc_id=owner, original_filename=f"e{n}.txt", filename=f"e{n}.txt", file_path=f"x/e{n}.txt",
                        size=1, content_type="text/plain", content_sha256="0" * 64, uploaded_by=None,
                        test_evidence=json.dumps({"ts_doc_id": spec_ts["doc_id"], "case_id": "TC-001",
                                                  "kind": "log", "attempt": 1}))

    direct = client.post(f"/api/v1/flows/{flow['group_id']}/attachments",
                         files={"file": ("notes.txt", b"notes\n", "text/plain")}, data={"conflict": "ask"})
    pending = requests_seed.create_request(flow)
    approved = client.post(f"/api/v1/attachment-requests/{pending['request_id']}/decision",
                           json={"decision": "approve", "expected_doc_id": owner})
    listed = client.get(f"/api/v1/flows/{flow['group_id']}/attachments")

    assert direct.status_code == 201, direct.text
    assert approved.status_code == 200, approved.text
    assert listed.json()["counts"] == {"attachments": 2, "attachments_limit": 200, "test_evidence": 201}


def test_at_the_limit_an_unused_file_is_deleted_and_the_upload_then_succeeds(client, flow, spec_ts):
    limit_to(flow, 1)
    first = upload(client, spec_ts, data=b"one\n")
    refused = upload(client, spec_ts, name="two.txt", data=b"two\n")

    deleted = client.delete(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/evidence/{first.json()['key']}")
    again = upload(client, spec_ts, name="two.txt", data=b"two\n")

    assert first.status_code == 201, first.text
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "ATTACHMENT_LIMIT_REACHED"
    assert refused.json()["error"]["details"] == {"reason": "evidence_limit", "limit": 1,
                                                  "ts_doc_id": spec_ts["doc_id"], "removable": 1}
    assert deleted.status_code == 200, deleted.text
    assert again.status_code == 201, again.text


def test_a_file_the_report_lists_is_kept_and_not_counted_removable(client, flow, spec_ts, report_lists, error_of):
    limit_to(flow, 1)
    key = upload(client, spec_ts).json()["key"]
    report_lists([key])

    refused = upload(client, spec_ts, name="two.txt", data=b"two\n")
    deleted = client.delete(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/evidence/{key}")

    assert refused.status_code == 409 and refused.json()["error"]["details"]["removable"] == 0
    assert deleted.status_code == 409 and error_of(deleted) == "evidence_in_report"


def test_an_unreadable_report_blocks_the_delete_and_gives_no_removable_count(client, flow, spec_ts, report_lists,
                                                                            error_of):
    limit_to(flow, 1)
    key = upload(client, spec_ts).json()["key"]
    report_lists(None)

    refused = upload(client, spec_ts, name="two.txt", data=b"two\n")
    deleted = client.delete(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/evidence/{key}")

    assert refused.status_code == 409 and "removable" not in refused.json()["error"]["details"]
    assert deleted.status_code == 409 and error_of(deleted) == "evidence_report_unreadable"


def test_a_card_token_deletes_only_its_own_scenario_files(api_client, client, flow, admin_user, spec_ts, worker_token,
                                                         error_of):
    other = delivery_verify.create_ts(flow, admin_user, delivery_verify.SPEC_BODY, title="Other")
    other_key = upload(client, other).json()["key"]
    plain = client.post(f"/api/v1/flows/{flow['group_id']}/attachments",
                        files={"file": ("notes.txt", b"notes\n", "text/plain")}, data={"conflict": "ask"}).json()
    own_key = upload(client, spec_ts).json()["key"]
    card = api_client(token=worker_token(spec_ts))

    foreign = card.delete(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/evidence/{other_key}")
    general = card.delete(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/evidence/{plain['key']}")
    elsewhere = card.delete(f"/api/v1/documents/{other['doc_id']}/test-spec/evidence/{other_key}")
    own = card.delete(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/evidence/{own_key}")

    assert foreign.status_code == 404 and error_of(foreign) == "evidence_not_found"
    assert general.status_code == 404 and error_of(general) == "evidence_not_found"
    assert elsewhere.status_code == 403
    assert own.status_code == 200, own.text


def test_a_chat_token_cannot_delete_evidence(api_client, client, flow, member, spec_ts, error_of):
    key = upload(client, spec_ts).json()["key"]
    chat = api_client(token=help_seed.chat_token(flow, member))

    response = chat.delete(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/evidence/{key}")

    assert response.status_code == 403 and error_of(response) == "chat_evidence_delete_forbidden"


def test_the_same_file_for_the_same_case_is_reused_as_this_run_file(client, flow, spec_ts):
    from flowgate.workspace.document.attachments.registry import registry_set_test_evidence

    first = upload(client, spec_ts).json()
    [row] = flow_rows(flow)
    registry_set_test_evidence(row["doc_id"], row["filename"], row["test_evidence"], "2000-01-01T00:00:00Z")

    again = upload(client, spec_ts)

    assert again.status_code == 201
    assert again.json()["reused"] is True and again.json()["key"] == first["key"]
    [row] = flow_rows(flow)
    assert row["filename"] == "out.txt" and row["uploaded_at"] > "2000-01-01T00:00:00Z"


def test_an_image_of_a_new_attempt_deletes_the_images_of_the_cases_earlier_attempt(flow, admin_user, spec_ts):
    def add(name, data, attempt):
        part = UploadFile(filename=name, file=io.BytesIO(data))
        return flow_files.upload(flow["group_id"], part, admin_user, "keep_both", test_evidence={
            "ts_doc_id": spec_ts["doc_id"], "case_id": "TC-001", "kind": "output", "attempt": attempt})["filename"]

    from flowgate.workspace.document.attachments import flow as flow_files

    limit_to(flow, 2)
    kept = [add("out.txt", b"one\n", 1)]
    add("page.png", images.flat("red"), 1)
    kept.append(add("page.png", images.flat("green"), 2))

    assert sorted(row["filename"] for row in flow_rows(flow)) == sorted(kept)


def test_a_server_run_with_one_place_left_keeps_the_output_a_pass_needs(evidence_with_room):
    kept, errors = evidence_with_room(1)

    assert kept == [("TC-001-attempt-1-output.txt", "output")]
    assert [item["case_id"] for item in errors] == ["TC-001"]
