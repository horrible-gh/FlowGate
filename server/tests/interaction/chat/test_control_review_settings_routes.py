"""Chat card roles GET / PATCH (/api/v2/chat/flows/{flow_id}/nodes/{node_key}/roles): the review AI's two choices
(review_basis, after_review_exhausted) of a test card the chat placed, as a work card's — read with value, default and
choices, written as strings (one audit row each), null takes the default back, and a value that is not a string or not
one of the choices is refused with nothing written."""
import os

import pytest

REVIEW = ("review_basis", "after_review_exhausted")


@pytest.fixture(autouse=True)
def agent_pepper_restored(monkeypatch):
    """The agent pepper id a placement may set lazily is put back as it was after the test."""
    key = "FLOWGATE_AGENT_PEPPER_ID"
    monkeypatch.setenv(key, os.environ.get(key, ""))
    if not os.environ[key]:
        monkeypatch.delenv(key)


def place(worker_client, flow_id, doc_type):
    response = worker_client.post(f"/api/v2/chat/flows/{flow_id}/cards",
                                  json={"cards": [{"label": "Review card", "doc_type": doc_type}],
                                        "layout": {"direction": "horizontal"}})
    assert response.status_code == 201, response.text
    return response.json()["cards"][0]["node_key"]


def roles_url(flow_id, key):
    return f"/api/v2/chat/flows/{flow_id}/nodes/{key}/roles"


def test_the_roles_api_offers_the_review_ai_choices_on_a_work_a_test_and_a_plan_card():
    from flowgate.flow.card.settings import fields
    from flowgate.interaction.chat.control import run_settings

    for kind in (fields.RUN, fields.TEST, fields.PLAN):
        assert run_settings.applicable(kind)[-2:] == list(REVIEW), kind
    assert run_settings.parse({"review_basis": "last", "after_review_exhausted": None}, "settings") == {
        "review_basis": "last", "after_review_exhausted": None}


# a test card stops on an exhausted review count by default, a work card goes on (F198)
@pytest.mark.parametrize("doc_type, default, other", [("TS", "stop", "continue"), ("T", "continue", "stop")])
def test_the_review_ai_choices_are_read_and_saved_through_the_roles_api(worker_client, flow_id, root_doc, doc_type,
                                                                        default, other):
    from flowgate.interaction.chat.control import card_role_store

    key = place(worker_client, flow_id, doc_type)
    read = worker_client.get(roles_url(flow_id, key))
    assert read.status_code == 200, read.text
    body = read.json()
    assert set(REVIEW) <= set(body["applicable_settings"]), body["applicable_settings"]
    assert body["settings"]["review_basis"] == {"value": "type", "stored": False, "default": "type",
                                                "choices": ["type", "last"]}
    assert body["settings"]["after_review_exhausted"] == {"value": default, "stored": False, "default": default,
                                                          "choices": ["continue", "stop"]}

    changed = worker_client.patch(roles_url(flow_id, key), json={
        "settings": {"review_basis": "last", "after_review_exhausted": other},
        "expected_settings_version": body["settings_version"]})

    assert changed.status_code == 200, changed.text
    assert sorted(changed.json()["changed_settings"]) == sorted(REVIEW)
    again = worker_client.get(roles_url(flow_id, key)).json()["settings"]
    assert (again["review_basis"]["value"], again["review_basis"]["stored"]) == ("last", True)
    assert (again["after_review_exhausted"]["value"], again["after_review_exhausted"]["stored"]) == (other, True)
    assert sorted(row["field"] for row in card_role_store.setting_audit_rows(flow_id, key)) == sorted(REVIEW)

    back = worker_client.patch(roles_url(flow_id, key), json={
        "settings": {"review_basis": None, "after_review_exhausted": None},
        "expected_settings_version": changed.json()["settings_version"]})

    assert back.status_code == 200, back.text
    restored = worker_client.get(roles_url(flow_id, key)).json()["settings"]
    assert (restored["review_basis"]["value"], restored["review_basis"]["stored"]) == ("type", False)
    assert (restored["after_review_exhausted"]["value"], restored["after_review_exhausted"]["stored"]) == (default, False)


@pytest.mark.parametrize("settings, reason", [
    pytest.param({"review_basis": 1}, "not_a_string", id="basis-integer"),
    pytest.param({"after_review_exhausted": True}, "not_a_string", id="exhausted-boolean"),
    pytest.param({"review_basis": "never"}, "not_a_choice", id="basis-unknown"),
    pytest.param({"after_review_exhausted": "pause"}, "not_a_choice", id="exhausted-unknown"),
])
def test_a_review_ai_choice_that_is_not_a_string_or_not_a_choice_is_a_422_and_nothing_is_written(
        worker_client, flow_id, root_doc, settings, reason):
    key = place(worker_client, flow_id, "TS")
    version = worker_client.get(roles_url(flow_id, key)).json()["settings_version"]

    response = worker_client.patch(roles_url(flow_id, key), json={"settings": settings, "expected_settings_version": version})

    assert response.status_code == 422, response.text
    errors = response.json()["error"]["params"]["errors"]
    assert [(e["field"], e["reason"]) for e in errors if e["field"].startswith("settings.")] == [
        (f"settings.{name}", reason) for name in settings], response.text
    shown = worker_client.get(roles_url(flow_id, key)).json()
    assert shown["settings_version"] == version
    assert all(shown["settings"][name]["stored"] is False for name in REVIEW)
