import json

from testkit import seed
from testkit.seed import help as help_seed


def help_events(document: dict, kind: str = "help_viewed") -> list:
    """The audit notes of this kind recorded for the document, oldest first."""
    from flowgate.flow.workflow.repository import events

    rows = [row for row in events.get_events_by_doc_id(document["doc_id"]) if row["event_type"] == kind]
    return [json.loads(row["note"]) for row in sorted(rows, key=lambda row: row["event_id"])]


def token_of(api_client, flow, admin_user, type_code: str = "TR", scope: str = "edit"):
    document = seed.documents.create_document(flow, admin_user, type_code=type_code, seq=700)
    return document, api_client(token=help_seed.issue(document, admin_user, scope=scope))


def test_every_authenticated_call_records_exactly_one_help_viewed(api_client, flow, admin_user):
    document, client = token_of(api_client, flow, admin_user)

    client.get("/api/v1/help")
    client.get("/api/v1/help/items/notices")
    client.get("/api/v1/help/items/source_tools/grep")
    client.get("/api/v1/help?items=notices,submit")
    client.get("/api/v1/help/items/design_template")

    notes = help_events(document)
    assert [note["view"] for note in notes] == ["index", "item", "child", "bulk", "item"]
    assert [note["http_status"] for note in notes] == [200, 200, 200, 200, 403]
    assert notes[3]["names"] == ["notices", "submit"] and notes[3]["count"] == 2
    assert (notes[0]["doc_type"], notes[0]["tool_kind"]) == ("TR", "read_write")


def test_a_call_without_a_token_records_nothing(api_client, flow, admin_user):
    document, _client = token_of(api_client, flow, admin_user)

    api_client().get("/api/v1/help")

    assert help_events(document) == []


def test_tool_views_are_recorded_with_their_status(api_client, flow, admin_user):
    document, client = token_of(api_client, flow, admin_user, type_code="D", scope="review")

    assert client.get("/api/v1/help/tools").status_code == 200
    assert client.get("/api/v1/help/tools/write").status_code == 403
    assert client.get("/api/v1/help/tools/foo").status_code == 404

    notes = help_events(document, "help_tools_viewed")
    assert [note["http_status"] for note in notes] == [200, 403, 404]
    assert [note["view"] for note in notes] == ["list", "detail", "detail"]
    assert [note["tool"] for note in notes] == [None, "write", "foo"]


def test_a_failed_audit_insert_never_breaks_the_help_answer(worker_client, break_event_log):
    break_event_log()

    assert worker_client.get("/api/v1/help").status_code == 200
    assert worker_client.get("/api/v1/help/items/notices").status_code == 200
    assert worker_client.get("/api/v1/help/tools").status_code == 200


def test_help_calls_do_not_consume_the_token(api_client, flow, admin_user):
    from flowgate.account.identity.tokens import service

    document = seed.documents.create_document(flow, admin_user, type_code="D", seq=701)
    raw = help_seed.issue(document, admin_user, scope="review")
    client = api_client(token=raw)

    for _ in range(3):
        assert client.get("/api/v1/help/tools").status_code == 200
        assert client.get("/api/v1/help").status_code == 200

    assert service.verify(raw).get("consumed_at") is None


def test_a_storage_failure_is_500_not_a_permission_error(api_client, project, flow, admin_user):
    document = seed.documents.create_document(flow, admin_user, type_code="N", seq=702)
    client = api_client(token=help_seed.token_without_group(project, document, admin_user))

    response = client.get("/api/v1/help/items/documents/group_list")

    assert response.status_code == 500, response.text
    assert response.json()["ok"] is False
    assert client.get("/api/v1/help/items/notices").status_code == 200
