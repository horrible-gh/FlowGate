"""Pre-instruction attachments of a work plan step: ``POST /api/v1/documents/{doc_id}/work-plan/pre-instruction-attachments``
(multipart ``file`` + ``step_key``; user JWT, ``project.document.update``)."""
import hashlib

import pytest

from testkit.seed import documents


def upload_path(plan):
    return f"/api/v1/documents/{plan['doc_id']}/work-plan/pre-instruction-attachments"


def upload(client, plan, step_key="T#1", content=b"hello", name="notes.txt"):
    return client.post(upload_path(plan), files={"file": (name, content, "text/plain")}, data={"step_key": step_key})


def test_upload_registers_a_server_named_file_and_returns_its_reference(client, plan):
    response = client.post(f"/api/v1/documents/{plan['doc_id']}/work-plan/pre-instruction-attachments",
                           files={"file": ("notes.txt", b"hello", "text/plain")}, data={"step_key": "T#1"})

    assert response.status_code == 201, response.text
    body = response.json()
    reference = body["reference"]
    assert body["ok"] is True and body["size"] == 5 and body["content_type"] == "text/plain"
    assert reference["doc_id"] == plan["doc_id"] and reference["original_filename"] == "notes.txt"
    assert reference["content_sha256"] == hashlib.sha256(b"hello").hexdigest()
    assert reference["filename"].startswith("__wp_pre_instruction__T-1__")


def test_the_reference_of_an_upload_is_saved_on_the_step_and_read_as_available(client, plan):
    from testkit.seed import flow_workplan

    reference = upload(client, plan).json()["reference"]
    body = flow_workplan.read_body(plan)
    flow_workplan.step(body, "T#1")["pre_instruction_attachment"] = reference

    saved = client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan", json={"base_revision_no": 0, "body": body})
    view = client.get(f"/api/v1/documents/{plan['doc_id']}/work-plan").json()

    assert saved.status_code == 200, saved.text
    status = {s["step_key"]: s for s in view["step_execution_status"]}["T#1"]
    assert status["pre_instruction_attachment"] == {"available": True, "digest_matches": True, "code": None}


def test_upload_without_a_file_is_422(client, plan):
    response = client.post(upload_path(plan), data={"step_key": "T#1"})

    assert response.status_code == 422 and response.json()["detail"] == "Exactly one file is required."


def test_upload_for_a_step_the_plan_does_not_have_is_422(client, plan):
    response = upload(client, plan, step_key="T#9")

    assert response.status_code == 422 and response.json()["detail"] == "Unknown WorkPlan step_key."


def test_upload_for_a_result_step_is_422(client, plan):
    response = upload(client, plan, step_key="TR#1")

    assert response.status_code == 422
    assert response.json()["detail"] == "Pre-instruction attachments are allowed only on editable instruction steps."


def test_upload_to_a_plan_that_can_no_longer_be_edited_is_422(client, flow, admin_user):
    from testkit.seed import flow_workplan

    closed = flow_workplan.create_plan(flow, admin_user, status="cancelled")

    response = upload(client, closed)

    assert response.status_code == 422 and response.json()["detail"] == "Work plan is not editable."


@pytest.mark.parametrize("who,status", [("anonymous", 401), ("outsider", 403), ("viewer", 403)])
def test_upload_refuses_who_may_not_update(api_client, outsider, viewer, plan, who, status):
    caller = {"anonymous": api_client(), "outsider": api_client(outsider), "viewer": api_client(viewer)}[who]

    assert upload(caller, plan).status_code == status


def test_upload_to_an_unknown_document_is_404(client, flow):
    response = client.post(f"/api/v1/documents/{flow['group_id']}.9999-WP/work-plan/pre-instruction-attachments",
                           files={"file": ("n.txt", b"x", "text/plain")}, data={"step_key": "T#1"})

    assert response.status_code == 404


def test_upload_to_a_document_that_is_not_a_work_plan_is_422(client, flow, admin_user):
    root = documents.create_document(flow, admin_user, type_code="R")

    response = client.post(f"/api/v1/documents/{root['doc_id']}/work-plan/pre-instruction-attachments",
                           files={"file": ("n.txt", b"x", "text/plain")}, data={"step_key": "T#1"})

    assert response.status_code == 422



def test_upload_to_a_plan_whose_file_is_not_json_is_a_409_wp_unreadable(client, unreadable):
    response = client.post(f"/api/v1/documents/{unreadable['doc_id']}/work-plan/pre-instruction-attachments",
                           files={"file": ("n.txt", b"x", "text/plain")}, data={"step_key": "T#1"})

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "wp_unreadable" and response.json()["reason"] == "not_json"


def test_upload_over_the_size_limit_is_413_attachment_too_large(client, plan):
    from flowgate.account.settings.repository import system_settings

    system_settings.set_value("attach_upload_max_mb", "1", "integer")

    response = upload(client, plan, content=b"x" * (1048576 + 1))

    assert response.status_code == 413, response.text
    error = response.json()["error"]
    assert error["code"] == "ATTACHMENT_TOO_LARGE" and error["details"]["limit_bytes"] == 1048576


def test_upload_under_a_raised_size_limit_passes(client, plan):
    from flowgate.account.settings.repository import system_settings

    system_settings.set_value("attach_upload_max_mb", "2", "integer")

    response = upload(client, plan, content=b"x" * (1048576 + 1))
    view = client.get(f"/api/v1/documents/{plan['doc_id']}/work-plan").json()

    assert response.status_code == 201, response.text
    assert view["limits"]["pre_instruction_attachment_max_bytes"] == 2 * 1048576


def test_limit_saved_through_settings_5mb_refuses_over_and_50mb_takes_21mb(client, plan):
    def save(value):
        response = client.patch("/api/v1/system/settings", json={"updates": {"attach_upload_max_mb": value}})
        assert response.status_code == 200 and response.json()["updated"][0]["setting_value"] == value

    save("5")
    refused = upload(client, plan, content=b"x" * (5 * 1048576 + 1))
    save("50")
    accepted = upload(client, plan, content=b"x" * (21 * 1048576))

    assert refused.status_code == 413, refused.text
    error = refused.json()["error"]
    assert error["code"] == "ATTACHMENT_TOO_LARGE" and error["details"]["limit_bytes"] == 5 * 1048576
    assert accepted.status_code == 201, accepted.text
    assert accepted.json()["size"] == 21 * 1048576


def test_upload_to_a_plan_that_holds_the_most_attachments_is_409_attachment_exists(client, plan):

    from flowgate.workspace.document.attachments.constants import ATTACH_MAX_COUNT_PER_DOC
    from testkit.seed import flow_workplan

    flow_workplan.fill_attachments(plan, ATTACH_MAX_COUNT_PER_DOC)

    response = upload(client, plan)

    assert response.status_code == 409, response.text
    error = response.json()["error"]
    assert error["code"] == "ATTACHMENT_EXISTS"
    assert (error["details"]["reason"], error["details"]["limit"]) == ("per_document_limit", ATTACH_MAX_COUNT_PER_DOC)


def test_upload_while_an_ai_run_holds_the_flow_is_423_and_the_same_upload_passes_once_it_is_released(client, flow, plan):
    from testkit.seed import flow_workflow_locks

    flow_workflow_locks.hold_flow(flow)

    refused = upload(client, plan)
    released = client.post(f"/api/v1/ai-invoke/leases/{flow['group_id']}/release")
    retried = upload(client, plan)

    assert refused.status_code == 423, refused.text
    assert "GROUP_AI_RUN_LOCKED" in refused.text
    assert (released.status_code, retried.status_code) == (200, 201)
