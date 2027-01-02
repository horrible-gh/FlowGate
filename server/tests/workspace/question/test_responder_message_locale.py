"""Why a question is a person's is shown in the viewer's language; the stored text never changes.

The notification stream, the group timeline, the question read and the run's waiting details each translate on the way
out. Only codes written with a fixed text are replaced.
"""
import json

import pytest

from flowgate.flow.card.settings.runtime import question_reads
from flowgate.flow.card.settings.wait import question_turn
from flowgate.flow.graph.engine.run import service_read
from flowgate.flow.workflow.repository import workflow_events
from flowgate.infra.events import publisher
from flowgate.shared import locale as request_locale
from flowgate.shared import stored_messages
from flowgate.workspace.question import q_responders
from flowgate.workspace.question.repository import question_items
from testkit import seed
from testkit.fakes.infra_events import sse_server  # noqa: F401 (fixture)

LOCALES = ("ko", "en", "ja")
FIXED_CODES = ("no_independent_responder", "asker_unknown", "card_settings_unreadable", "stopped_by_user",
               "interrupted")
PERSON_FIXED_CODES = tuple(code for code in FIXED_CODES if code != "interrupted")
STORED = "stored sentence"


@pytest.fixture(autouse=True)
def pepper_id(monkeypatch):
    monkeypatch.setenv("FLOWGATE_AGENT_PEPPER_ID", "primary")   # a route's imports may set it: put back after


@pytest.fixture
def flow(admin_user):
    return seed.flows.create_flow(seed.projects.create_project(admin_user))


@pytest.fixture
def document(flow, admin_user):
    return seed.documents.create_document(flow, admin_user, type_code="T", title="Billing instruction")


@pytest.fixture
def item_id(client, document):
    response = client.post(f"/api/v1/q/{document['doc_id']}/questions",
                           json={"questions": [{"body": "Should invoices round to whole cents?"}]})
    assert response.status_code == 200
    return response.json()["added_item_ids"][0]


def fail(item_id, code, admin_user, message=STORED):
    assert q_responders.mark_responder_failed(item_id, code, message, notify_audience=admin_user["user_id"])


def stored_event_metadata(document):
    return [row["metadata"] for row in workflow_events.list_by_document(document["id"])
            if row["event_type"].startswith("qna_")]


def responder_of(client, document, locale):
    response = client.get(f"/api/v1/q/{document['doc_id']}", headers={"X-Locale": locale})
    assert response.status_code == 200
    return response.json()["qa"]["items"][0]["responder"]


def shown_in(locale, call):
    token = request_locale.set_current_locale(locale)
    try:
        return call()
    finally:
        request_locale.reset_current_locale(token)


def waiting_detail(flow, document, item_id):
    row = {"node_key": "node", "run_id": "no-graph-run", "result_doc_id": document["doc_id"],
           "instruction_doc_id": None}
    [detail] = service_read.question_wait_details(flow["group_id"], row, {item_id: "waiting"})
    return detail


def test_fixed_korean_texts_are_the_ones_already_stored():
    for code in ("asker_unknown", "card_settings_unreadable"):
        assert question_reads.HANDOFF_REASONS[code] == stored_messages.RESPONDER_MESSAGES[code]["ko"]
    assert question_reads.HANDOFF_REASONS["no_independent_responder"].startswith(
        stored_messages.RESPONDER_MESSAGES["no_independent_responder"]["ko"])


@pytest.mark.parametrize("locale", LOCALES)
@pytest.mark.parametrize("code", FIXED_CODES)
def test_question_read_and_wait_details_translate_a_fixed_code(client, flow, document, item_id, admin_user, code,
                                                               locale):
    fail(item_id, code, admin_user)
    expected = stored_messages.RESPONDER_MESSAGES[code][locale]

    responder = responder_of(client, document, locale)
    detail = shown_in(locale, lambda: waiting_detail(flow, document, item_id))

    assert responder["error_message"] == expected and responder["error_code"] == code
    assert detail["message"] == expected and detail["code"] == code
    if code in PERSON_FIXED_CODES:
        assert detail["handoff_reason"] == expected
    assert question_items.get_by_pk(item_id)["responder_error_message"] == STORED
    [metadata] = stored_event_metadata(document)
    assert json.loads(metadata)["message"] == STORED


@pytest.mark.parametrize("code", ["timeout", "designated_is_asker"])
def test_free_text_and_other_codes_are_shown_as_stored(client, flow, document, item_id, admin_user, code):
    fail(item_id, code, admin_user)

    assert responder_of(client, document, "en")["error_message"] == STORED
    assert shown_in("ja", lambda: waiting_detail(flow, document, item_id))["message"] == STORED


@pytest.mark.parametrize("locale", LOCALES)
def test_policy_hand_off_swaps_only_the_prefix(api_client, client, flow, document, item_id, admin_user, locale):
    assert question_items.claim_responder_dispatch(item_id, "run-responder")
    responder = seed.tokens.issue_worker_token(document, admin_user, ai_run_id="run-responder")
    reason = "Rounding changes what customers pay.\n[방침 항목] quoted by the AI"
    response = api_client(token=responder["raw_token"]).post(
        f"/api/v1/q/{document['doc_id']}/items/{item_id}/escalate",
        json={"reason": reason, "policy_item": "money decisions"})
    assert response.status_code == 200
    stored = question_items.get_by_pk(item_id)["responder_error_message"]
    assert stored.startswith(stored_messages.POLICY_PREFIX + "money decisions\n")
    expected = stored_messages.POLICY_PREFIXES[locale] + stored[len(stored_messages.POLICY_PREFIX):]

    shown = responder_of(client, document, locale)
    detail = shown_in(locale, lambda: waiting_detail(flow, document, item_id))

    assert shown["error_message"] == expected and detail["message"] == expected
    assert detail["handoff_reason"] == expected
    assert detail["handoff_policy_item"] == "money decisions"
    after = question_items.get_by_pk(item_id)
    assert after["responder_error_message"] == stored
    assert question_turn.policy_item_of(after["responder_error_message"]) == "money decisions"


def test_timeline_translates_only_the_responder_rows(client, flow, document, item_id, admin_user):
    fail(item_id, "asker_unknown", admin_user)
    workflow_events.create({"event_type": "marker_create", "project_id": flow["project_id"],
                            "group_id": flow["group_id"], "actor_user_id": admin_user["user_id"],
                            "metadata": json.dumps({"error_code": "asker_unknown", "message": STORED})})
    before = stored_event_metadata(document)
    path = f"/api/v1/groups/{flow['group_id']}/timeline"

    korean = client.get(path, params={"limit": 200}).json()["events"]
    english = client.get(path, params={"limit": 200}, headers={"Accept-Language": "en"}).json()["events"]

    changed = [row for row, other in zip(english, korean) if row != other]
    assert [row["event_type"] for row in changed] == ["qna_responder_failed"]
    assert json.loads(changed[0]["metadata"])["message"] == stored_messages.RESPONDER_MESSAGES["asker_unknown"]["en"]
    assert stored_event_metadata(document) == before


def test_streams_of_one_user_get_the_same_event_each_in_its_language(client, admin_user, sse_server):
    payload = {"item_id": 1, "state": "failed", "error_code": "interrupted", "message": STORED}
    published = dict(payload)
    event = publisher.FlowEvent(event_type="qna_responder_state_changed", payload=payload,
                                audience=admin_user["user_id"])

    # one stream after the other: the fixture's shutdown signal serves one event loop at a time
    # a stream with no locale query takes Accept-Language; the query wins over it
    for request, locale in (({"params": {"locale": "en"}}, "en"),
                            ({"headers": {"Accept-Language": "ja"}}, "ja"),
                            ({"headers": {"Accept-Language": "en-US,en;q=0.9"}}, "en"),
                            ({"params": {"locale": "ja"}, "headers": {"Accept-Language": "en"}}, "ja")):
        connection = sse_server.connect(client, **request)
        sse_server.deliver(event)
        sse_server.stop()

        [frame] = connection.frames()
        shown = frame["data"]["payload"]
        assert shown == {**published, "message": stored_messages.RESPONDER_MESSAGES["interrupted"][locale]}
        assert payload == published


def test_notification_feed_carries_no_responder_message(client, flow, document, item_id, admin_user):
    fail(item_id, "asker_unknown", admin_user)

    response = client.get(f"/api/v1/projects/{flow['project_id']}/notifications", headers={"X-Locale": "en"})

    assert response.status_code == 200
    feed = response.json()["recent_activities"]["items"]
    rows = [row for row in feed if row["activity_type"] == "qna_responder_failed"]
    assert rows and all("message" not in row for row in rows)
    assert STORED not in response.text
