"""Disposing of a Flow: the discard record, the group event, the refresh broadcast, refusal and retry."""
from testkit import seed

REASON = {"reason_option": "other", "reason_detail": "Dropped plan"}


def dispose(client, flow):
    return client.post(f"/api/v1/groups/{flow['group_id']}/dispose", json=REASON)


def discard_records(flow):
    from flowgate.workspace.document.repository import documents

    rows = documents.list_documents(project_id=flow["project_id"], group_id=flow["group_id"], limit=200)
    return [row["doc_id"] for row in rows if row["type_code"] == "DC"]


def group_events(flow):
    from flowgate.workspace.project.repository import group_events as events

    return [(row["event_type"], row["reason"]) for row in events.get_group_events(flow["group_id"])]


def test_disposed_flow_gets_one_discard_record_and_one_group_event(client, flow):
    response = dispose(client, flow)

    body = response.json()
    assert response.status_code == 200 and body["status"] == "success" and body["group_id"] == flow["group_id"]
    assert discard_records(flow) == [body["doc_id"]]
    assert group_events(flow) == [("group_disposed", "other")]


def test_disposal_announces_the_refresh_of_the_flow_to_the_project(client, admin_user, project, flow, event_sink):
    from flowgate.infra.events.event_types import EventType

    event_sink.subscribe(admin_user["user_id"], project["project_id"])

    dispose(client, flow)

    assert event_sink.types().count(EventType.GROUP_VIEW_REFRESH) == 1
    refresh = next(event for event in event_sink.received if event.event_type == EventType.GROUP_VIEW_REFRESH)
    assert refresh.payload == {"group_id": flow["group_id"], "reason": "group_disposed"}


def test_disposing_an_already_disposed_flow_is_refused_and_adds_nothing(client, flow, admin_user, project, event_sink):
    from flowgate.infra.events.event_types import EventType

    first = dispose(client, flow)
    event_sink.subscribe(admin_user["user_id"], project["project_id"])

    again = dispose(client, flow)

    assert first.json()["status"] == "success"
    assert again.status_code == 409 and "flow_disposed" in again.text
    assert discard_records(flow) == [first.json()["doc_id"]]
    assert group_events(flow) == [("group_disposed", "other")]
    assert EventType.GROUP_VIEW_REFRESH not in event_sink.types()


def test_disposal_that_fails_while_recording_changes_nothing_and_can_be_retried(client, project, flow,
                                                                                failing_group_event):
    failed = dispose(client, flow)
    records_after_failure, events_after_failure = discard_records(flow), group_events(flow)
    failing_group_event.stop()

    retried = dispose(client, flow)

    assert failed.status_code == 500
    assert records_after_failure == [] and events_after_failure == []
    assert retried.status_code == 200 and retried.json()["status"] == "success"
    assert discard_records(flow) == [retried.json()["doc_id"]]
    assert group_events(flow) == [("group_disposed", "other")]
    pruned = client.get(f"/api/v1/projects/{project['project_id']}/groups/tree", params={"include_terminal": "false"})
    assert flow["group_id"] not in pruned.text


def test_archived_flow_cannot_be_disposed_until_it_is_restored(client, flow):
    from flowgate.workspace.project.repository import groups

    groups.set_archive(flow["group_id"], True, "tester")

    refused = dispose(client, flow)
    records_while_archived = discard_records(flow)
    groups.set_archive(flow["group_id"], False, "tester")
    restored = dispose(client, flow)

    assert refused.status_code == 409 and "flow_archived" in refused.text
    assert records_while_archived == [] and restored.json()["status"] == "success"


def test_disposal_of_one_flow_leaves_the_other_flows_of_the_project_alone(client, project, flow):
    other = seed.flows.create_flow(project)

    dispose(client, flow)

    assert discard_records(other) == [] and group_events(other) == []
