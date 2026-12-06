"""Work plan save: ``PUT /api/v1/documents/{doc_id}/work-plan`` (user JWT, ``project.document.update``)."""
import copy

import pytest

from testkit.seed import documents, flow_workplan


def edited(plan, note="Use the staging data."):
    """The stored body of ``plan`` with ``note`` on its first T step."""
    body = copy.deepcopy(flow_workplan.read_body(plan))
    flow_workplan.step(body, "T#1")["note"] = note
    return body


def codes_of(response):
    return [e["code"] for e in response.json()["errors"]]


def test_save_stores_the_body_and_moves_the_revision(client, plan):
    response = client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan", json={"base_revision_no": 0, "body": edited(plan)})

    assert response.status_code == 200, response.text
    saved = response.json()
    assert saved["ok"] is True and saved["revision_no"] == 1 and saved["doc_id"] == plan["doc_id"]
    assert flow_workplan.step(saved["body"], "T#1")["note"] == "Use the staging data."
    assert flow_workplan.step(flow_workplan.read_body(plan), "T#1")["note"] == "Use the staging data."
    assert saved["totals"]["steps"] == 6 and saved["warnings"] == []
    assert client.get(f"/api/v1/documents/{plan['doc_id']}/work-plan").json()["revision_no"] == 1


def test_save_of_a_stale_revision_is_refused_without_the_other_body(client, plan):
    first = client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan", json={"base_revision_no": 0, "body": edited(plan, "first")})
    stale = client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan", json={"base_revision_no": 0, "body": edited(plan, "second")})

    assert first.status_code == 200 and stale.status_code == 409, stale.text
    assert stale.json()["code"] == "wp_revision_conflict"
    assert (stale.json()["base_revision_no"], stale.json()["current_revision_no"]) == (0, 1)
    assert "body" not in stale.json()
    assert flow_workplan.step(flow_workplan.read_body(plan), "T#1")["note"] == "first"


def test_save_of_a_body_with_an_unknown_field_is_422_before_the_revision_check(client, plan):
    body = edited(plan)
    body["provider"] = "aip_opus"

    response = client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan", json={"base_revision_no": 7, "body": body})

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "wp_validation_failed" and codes_of(response) == ["unknown_field"]


def test_save_of_a_note_over_the_limit_names_note_too_long(client, plan):
    from flowgate.flow.workplan.plan import service as wp

    response = client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan",
                          json={"base_revision_no": 0, "body": edited(plan, "x" * (wp.NOTE_MAX_CHARS + 1))})

    assert response.status_code == 422, response.text
    assert codes_of(response) == ["note_too_long"]
    assert response.json()["errors"][0]["key"] == "T#1"


def test_save_of_a_note_with_a_control_character_names_it(client, plan):
    response = client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan", json={"base_revision_no": 0, "body": edited(plan, "a\u0007b")})

    assert response.status_code == 422 and codes_of(response) == ["note_has_control_char"]


def test_save_of_a_step_with_a_provider_that_is_not_a_candidate_names_it(client, plan):
    body = edited(plan)
    flow_workplan.step(body, "T#1")["provider_id"] = "aip_missing"

    response = client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan", json={"base_revision_no": 0, "body": body})

    assert response.status_code == 422, response.text
    assert "provider_not_candidate" in codes_of(response)


def unavailable_provider_body(plan):
    """The stored body of ``plan`` with its first T step given to a provider no longer registered in the project."""
    body = edited(plan)
    body["provider_candidates"] = [{"provider_id": "aip_gone", "display_name": "Gone AI"}]
    flow_workplan.step(body, "T#1")["provider_id"] = "aip_gone"
    return body


def test_save_of_a_provider_that_cannot_change_source_asks_for_confirmation(client, plan):
    response = client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan",
                          json={"base_revision_no": 0, "body": unavailable_provider_body(plan)})

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "provider_capability_confirmation_required"
    findings = response.json()["findings"]
    assert [(f["step_key"], f["step_type"], f["missing_capabilities"]) for f in findings] == [
        ("T#1", "T", ["source_write", "test"])]
    assert flow_workplan.step(flow_workplan.read_body(plan), "T#1")["provider_id"] is None
    assert client.get(f"/api/v1/documents/{plan['doc_id']}/work-plan").json()["revision_no"] == 0


def test_save_with_the_acknowledgement_of_that_step_is_stored_with_the_warning(client, plan):
    response = client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan",
                          json={"base_revision_no": 0, "body": unavailable_provider_body(plan),
                                "capability_warning_acks": ["T#1"]})

    assert response.status_code == 200, response.text
    assert response.json()["revision_no"] == 1
    assert [w["step_key"] for w in response.json()["warnings"]] == ["T#1"]
    assert flow_workplan.step(flow_workplan.read_body(plan), "T#1")["provider_id"] == "aip_gone"


def test_save_with_an_acknowledgement_nothing_asks_for_is_refused(client, plan):
    response = client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan", json={"base_revision_no": 0, "body": edited(plan),
                                                      "capability_warning_acks": ["T#1"]})

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "validation_failed"
    assert response.json()["errors"][0]["loc"] == "capability_warning_acks"


def test_save_with_a_repeated_acknowledgement_is_refused(client, plan):
    response = client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan", json={"base_revision_no": 0, "body": edited(plan),
                                                      "capability_warning_acks": ["T#1", "T#1"]})

    assert response.status_code == 422 and response.json()["code"] == "validation_failed"


@pytest.mark.xfail(strict=True, reason="server bug: _error() receives code twice (positional and keyword) for an "
                                       "unknown counted type, so the save answers 500 instead of 422")
def test_save_of_a_plan_counting_an_unknown_type_is_refused_as_invalid(client, plan):
    body = edited(plan)
    body["counted_types"].append("ZZ")

    response = client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan", json={"base_revision_no": 0, "body": body})

    assert response.status_code == 422, response.text
    assert "unknown_type_code" in codes_of(response)


@pytest.mark.xfail(strict=True, reason="server bug: _error() receives code twice (positional and keyword) for a "
                                       "repeated counted type, so the save answers 500 instead of 422")
def test_save_of_a_plan_counting_a_type_twice_is_refused_as_invalid(client, plan):
    body = edited(plan)
    body["counted_types"].append("T")

    response = client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan", json={"base_revision_no": 0, "body": body})

    assert response.status_code == 422, response.text
    assert "duplicate_type" in codes_of(response)


@pytest.mark.xfail(strict=True, reason="server bug: _error() receives code twice (positional and keyword) for a "
                                       "unit that does not fit its type, so the save answers 500 instead of 422")
def test_save_of_a_quantity_in_the_wrong_unit_is_refused_as_invalid(client, plan):
    body = edited(plan)
    body["quantities"]["T"]["unit"] = "sheets"

    response = client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan", json={"base_revision_no": 0, "body": body})

    assert response.status_code == 422, response.text
    assert "unit_mismatch" in codes_of(response)


def put_with_card_ids(client, plan):
    """Save ``plan`` once with a note on its first T step; its cards carry ids from then on. Returns the stored body (revision 1)."""
    response = client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan", json={"base_revision_no": 0, "body": edited(plan)})
    assert response.status_code == 200, response.text
    return response.json()["body"]


def test_save_changing_the_instruction_choice_of_a_card_that_already_ran_is_instruction_mode_started(client, plan, started_cards):
    stored = put_with_card_ids(client, plan)
    card = flow_workplan.step(stored, "T#1")["card_id"]
    started_cards.add(card)
    changed = copy.deepcopy(stored)
    flow_workplan.step(changed, "T#1")["instruction_mode"] = "omit"

    response = client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan", json={"base_revision_no": 1, "body": changed})

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "wp_validation_failed" and codes_of(response) == ["instruction_mode_started"]
    assert response.json()["errors"][0]["key"] == "T#1" and response.json()["errors"][0]["params"]["value"] == card
    assert flow_workplan.step(flow_workplan.read_body(plan), "T#1").get("instruction_mode") is None
    assert client.get(f"/api/v1/documents/{plan['doc_id']}/work-plan").json()["revision_no"] == 1


def test_save_changing_the_instruction_choice_of_a_card_that_never_ran_is_stored(client, plan, started_cards):
    stored = put_with_card_ids(client, plan)
    changed = copy.deepcopy(stored)
    flow_workplan.step(changed, "T#1")["instruction_mode"] = "omit"

    response = client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan", json={"base_revision_no": 1, "body": changed})

    assert response.status_code == 200, response.text
    assert flow_workplan.step(flow_workplan.read_body(plan), "T#1")["instruction_mode"] == "omit"


def test_save_without_a_base_revision_is_an_input_error(client, plan):
    assert client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan", json={"body": edited(plan)}).status_code == 422


def test_save_with_a_body_that_is_not_an_object_is_an_input_error(client, plan):
    assert client.put(f"/api/v1/documents/{plan['doc_id']}/work-plan", json={"base_revision_no": 0, "body": "plain text"}).status_code == 422


def test_save_of_a_plan_that_can_no_longer_be_edited_is_422(client, flow, admin_user):
    closed = flow_workplan.create_plan(flow, admin_user, status="cancelled")

    response = client.put(f"/api/v1/documents/{closed['doc_id']}/work-plan", json={"base_revision_no": 0, "body": edited(closed)})

    assert response.status_code == 422, response.text
    assert "status" in response.json()["detail"]
    assert flow_workplan.step(flow_workplan.read_body(closed), "T#1")["note"] is None


@pytest.mark.parametrize("who,status", [("anonymous", 401), ("outsider", 403), ("viewer", 403)])
def test_save_refuses_who_may_not_update(api_client, outsider, viewer, plan, who, status):
    caller = {"anonymous": api_client(), "outsider": api_client(outsider), "viewer": api_client(viewer)}[who]

    response = caller.put(f"/api/v1/documents/{plan['doc_id']}/work-plan", json={"base_revision_no": 0, "body": edited(plan)})

    assert response.status_code == status
    assert flow_workplan.step(flow_workplan.read_body(plan), "T#1")["note"] is None


def test_save_of_an_unknown_document_is_404(client, flow, plan):
    path = f"/api/v1/documents/{flow['group_id']}.9999-WP/work-plan"

    assert client.put(path, json={"base_revision_no": 0, "body": edited(plan)}).status_code == 404


def test_save_of_a_document_that_is_not_a_work_plan_is_422(client, flow, admin_user, plan):
    root = documents.create_document(flow, admin_user, type_code="R")

    response = client.put(f"/api/v1/documents/{root['doc_id']}/work-plan",
                          json={"base_revision_no": 0, "body": edited(plan)})

    assert response.status_code == 422
