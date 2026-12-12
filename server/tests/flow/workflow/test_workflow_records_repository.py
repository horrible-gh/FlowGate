"""Workflow record storage: ``commands`` (a name is unique per kind), the legacy ``events`` table, ``workflow_events`` and the
return points of the reverse time machine (one per Flow, extended but never moved back), called through the public functions
of ``flow/workflow/repository``.
"""
import pytest

from flowgate.flow.workflow.repository import commands, events, workflow_events, workflow_return_points
from testkit import seed
from testkit.seed import flow_workflow

LATER = "2099-01-01T00:00:0{}"


def new_document(flow, admin_user, seq, type_code="N"):
    return seed.documents.create_document(flow, admin_user, type_code=type_code, seq=seq)


def row_id(document):
    return flow_workflow.stored_document(document["doc_id"])["id"]


# ── commands ──

def test_a_command_name_is_unique_per_kind(store):
    commands.create({"kind": "user", "name": "build-it", "template": "make"})

    with pytest.raises(Exception):
        commands.create({"kind": "user", "name": "build-it", "template": "make again"})
    system = commands.create({"kind": "system", "name": "build-it", "template": "make system"})

    assert [row["template"] for row in commands.list_commands() if row["name"] == "build-it"] == ["make"]
    assert system["kind"] == "system"


def test_listing_commands_leaves_out_the_system_ones_unless_asked_and_sorts_by_name(store):
    commands.create({"kind": "user", "name": "zz-last", "template": "z"})
    commands.create({"kind": "user", "name": "aa-first", "template": "a"})
    commands.create({"kind": "system", "name": "mm-system", "template": "m"})

    user_names = [row["name"] for row in commands.list_commands() if row["name"].endswith(("-first", "-last", "-system"))]
    all_names = [row["name"] for row in commands.list_commands(include_system=True)
                 if row["name"].endswith(("-first", "-last", "-system"))]

    assert user_names == ["aa-first", "zz-last"]
    assert sorted(all_names) == ["aa-first", "mm-system", "zz-last"]


def test_updating_a_command_never_changes_its_id_kind_or_creation_time(store):
    created = commands.create({"kind": "user", "name": "tune", "template": "one"})

    updated = commands.update(created["command_id"], {"command_id": "cmd-other", "kind": "system",
                                                      "created_at": "1999-01-01T00:00:00", "template": "two"})

    assert (updated["command_id"], updated["kind"], updated["created_at"]) == (
        created["command_id"], "user", created["created_at"])
    assert updated["template"] == "two"
    assert commands.get_by_id("cmd-other") is None


# ── events (legacy table) ──

def test_events_of_a_document_come_back_newest_first_and_the_recent_ones_are_cut(flow, admin_user):
    document = new_document(flow, admin_user, 21)
    first = events.insert_event(document["doc_id"], "marker_one")
    second = events.insert_event(document["doc_id"], "marker_two")
    third = events.insert_event(document["doc_id"], "marker_three")

    listed = [row["event_id"] for row in events.get_events_by_doc_id(document["doc_id"])
              if row["event_type"].startswith("marker")]
    recent = [row["event_id"] for row in events.get_recent_events_by_doc_id(document["doc_id"], limit=2)]

    assert first < second < third
    assert listed == [third, second, first] and recent == [third, second]


def test_a_file_counts_as_processed_only_after_a_created_event_names_it(flow, admin_user):
    document = new_document(flow, admin_user, 22)
    events.insert_event(document["doc_id"], "edited", memo_file="seen-only-edited.md", file_hash="hash-edited")
    events.insert_event(document["doc_id"], "created", memo_file="seen-created.md", file_hash="hash-created")

    assert events.is_file_processed("seen-created.md") is True and events.is_hash_processed("hash-created") is True
    assert events.is_file_processed("seen-only-edited.md") is False and events.is_hash_processed("hash-edited") is False


def test_the_latest_event_of_each_document_and_its_last_created_memo_file_are_the_newest_rows(flow, admin_user):
    one, two = new_document(flow, admin_user, 23), new_document(flow, admin_user, 24)
    events.insert_event(one["doc_id"], "created", memo_file="old-memo.md")
    events.insert_event(one["doc_id"], "created", memo_file="")
    events.insert_event(one["doc_id"], "created", memo_file="new-memo.md")
    events.insert_event(one["doc_id"], "marker_edit", note="edited")
    events.insert_event(two["doc_id"], "marker_only")

    latest = events.get_latest_events_map([one["doc_id"], two["doc_id"]])

    assert latest[one["doc_id"]]["event_type"] == "marker_edit" and latest[two["doc_id"]]["event_type"] == "marker_only"
    assert events.get_created_memo_file(one["doc_id"]) == "new-memo.md"
    assert events.get_created_memo_files_map_by_doc_ids([one["doc_id"], two["doc_id"]]) == {one["doc_id"]: "new-memo.md"}


# ── workflow_events ──

def test_a_created_workflow_event_is_returned_as_stored_and_can_be_deleted(flow, admin_user):
    document = new_document(flow, admin_user, 31)

    created = workflow_events.create({"event_type": "marker_create", "project_id": flow["project_id"],
                                      "group_id": flow["group_id"], "document_id": row_id(document),
                                      "actor_user_id": admin_user["user_id"], "from_state": "draft",
                                      "to_state": "open", "metadata": "{}", "created_at": LATER.format(1)})

    assert (created["event_type"], created["from_state"], created["to_state"]) == ("marker_create", "draft", "open")
    assert workflow_events.get_by_id(created["id"])["group_id"] == flow["group_id"]
    workflow_events.delete(created["id"])
    assert workflow_events.get_by_id(created["id"]) is None


def test_workflow_events_of_a_project_come_back_newest_first_in_pages(flow, admin_user):
    for number, name in ((1, "marker_a"), (3, "marker_c"), (2, "marker_b")):
        workflow_events.create({"event_type": name, "project_id": flow["project_id"], "actor_user_id": admin_user["user_id"],
                                "created_at": LATER.format(number)})

    page = lambda **paging: [row["event_type"] for row in workflow_events.list_by_project(flow["project_id"], **paging)]

    assert page(limit=3) == ["marker_c", "marker_b", "marker_a"]
    assert page(limit=2, offset=1) == ["marker_b", "marker_a"]


def test_workflow_events_of_a_document_leave_out_the_events_of_other_documents(flow, admin_user):
    one, two = new_document(flow, admin_user, 32), new_document(flow, admin_user, 33)
    for document, name in ((one, "marker_one"), (two, "marker_two")):
        workflow_events.create({"event_type": name, "project_id": flow["project_id"], "group_id": flow["group_id"],
                                "document_id": row_id(document), "actor_user_id": admin_user["user_id"]})

    names = [row["event_type"] for row in workflow_events.list_by_document(row_id(one))]

    assert "marker_one" in names and "marker_two" not in names


# ── return points ──

def test_a_flow_has_one_return_point(flow):
    workflow_return_points.create(flow["group_id"], 12, "wf_done")

    with pytest.raises(Exception):
        workflow_return_points.create(flow["group_id"], 13, "wf_in_progress")

    kept = workflow_return_points.get_by_group(flow["group_id"])
    assert (kept["front_seq"], kept["root_prev_status"]) == (12, "wf_done")


def test_ensuring_a_return_point_creates_it_once_and_only_moves_the_front_forward(flow):
    created = workflow_return_points.ensure(flow["group_id"], 3, "wf_done")
    earlier = workflow_return_points.ensure(flow["group_id"], 2, "wf_in_progress")
    later = workflow_return_points.ensure(flow["group_id"], 5, "wf_in_progress")

    assert created["id"] == earlier["id"] == later["id"]
    assert (earlier["front_seq"], earlier["root_prev_status"]) == (3, "wf_done")
    assert (later["front_seq"], later["root_prev_status"]) == (5, "wf_done")


def test_a_document_is_added_to_a_return_point_once_and_candidates_stop_at_the_destination(flow, admin_user):
    one, two = new_document(flow, admin_user, 11), new_document(flow, admin_user, 12)
    point = workflow_return_points.create(flow["group_id"], 12)
    for document, seq in ((one, 11), (two, 12)):
        workflow_return_points.add_doc_if_absent(return_point_id=point["id"], doc_id=document["doc_id"], seq=seq,
                                                 prev_status="approved", fingerprint=f"fp-{seq}")
    workflow_return_points.add_doc_if_absent(return_point_id=point["id"], doc_id=one["doc_id"], seq=11,
                                             prev_status="rejected", fingerprint="fp-changed")

    upto_first = workflow_return_points.list_candidates(point["id"], 11)
    upto_second = workflow_return_points.list_candidates(point["id"], 12)

    assert workflow_return_points.count_docs(point["id"]) == 2
    assert [(row["doc_id"], row["prev_status"], row["fingerprint"]) for row in upto_first] == [
        (one["doc_id"], "approved", "fp-11")]
    assert [row["seq"] for row in upto_second] == [11, 12]


def test_the_summary_names_the_front_document_the_snapshot_size_and_the_lowest_pending_document(flow, admin_user):
    one, two = new_document(flow, admin_user, 11), new_document(flow, admin_user, 12)
    flow_workflow.set_review_status(one, "approved")
    flow_workflow.set_review_status(two, "pending_review")
    point = workflow_return_points.create(flow["group_id"], 12)
    for document, seq in ((one, 11), (two, 12)):
        workflow_return_points.add_doc_if_absent(return_point_id=point["id"], doc_id=document["doc_id"], seq=seq,
                                                 prev_status="approved", fingerprint=f"fp-{seq}")

    pending = workflow_return_points.summary(flow["group_id"])
    flow_workflow.set_review_status(two, "approved")
    settled = workflow_return_points.summary(flow["group_id"])

    assert (pending["front_seq"], pending["front_type_code"], pending["restorable_count"]) == (12, "N", 2)
    assert pending["front_title"] == two["title"] and pending["current_min_seq"] == 12
    assert workflow_return_points.current_pending_min_seq(point["id"]) is None
    assert settled["current_min_seq"] is None and settled["restorable_count"] == 2
    assert workflow_return_points.summary(f"{flow['group_id']}9") is None


def test_deleting_a_return_point_deletes_its_snapshot_rows_too(flow, admin_user):
    document = new_document(flow, admin_user, 11)
    point = workflow_return_points.create(flow["group_id"], 11)
    workflow_return_points.add_doc_if_absent(return_point_id=point["id"], doc_id=document["doc_id"], seq=11,
                                             prev_status="approved", fingerprint="fp-11")

    workflow_return_points.delete(point["id"])

    assert workflow_return_points.get_by_group(flow["group_id"]) is None
    assert workflow_return_points.count_docs(point["id"]) == 0
    assert flow_workflow.stored_document(document["doc_id"]) is not None


def test_a_return_point_without_snapshot_rows_counts_zero_and_keeps_its_front(flow, admin_user):
    front = new_document(flow, admin_user, 12)
    workflow_return_points.create(flow["group_id"], 12)

    summary = workflow_return_points.summary(flow["group_id"])

    assert (summary["restorable_count"], summary["current_min_seq"], summary["front_title"]) == (0, None, front["title"])


def test_a_return_point_whose_front_document_is_gone_is_still_summarised(flow, admin_user):
    other = new_document(flow, admin_user, 11)
    flow_workflow.set_review_status(other, "pending_review")
    point = workflow_return_points.create(flow["group_id"], 12)
    workflow_return_points.add_doc_if_absent(return_point_id=point["id"], doc_id=other["doc_id"], seq=11,
                                             prev_status="approved", fingerprint="fp-11")

    summary = workflow_return_points.summary(flow["group_id"])

    assert (summary["front_seq"], summary["front_title"], summary["front_type_code"]) == (12, None, None)
    assert summary["current_min_seq"] == 11


def test_a_pending_document_outside_the_snapshot_does_not_lower_the_lowest_pending_seq(flow, admin_user):
    outside, front, inside = (new_document(flow, admin_user, seq) for seq in (2, 12, 6))
    flow_workflow.set_review_status(outside, "pending_review")
    flow_workflow.set_review_status(front, "approved")
    flow_workflow.set_review_status(inside, "pending_review")
    point = workflow_return_points.create(flow["group_id"], 12)
    for document, seq in ((front, 12), (inside, 6)):
        workflow_return_points.add_doc_if_absent(return_point_id=point["id"], doc_id=document["doc_id"], seq=seq,
                                                 prev_status="approved", fingerprint=f"fp-{seq}")

    assert workflow_return_points.summary(flow["group_id"])["current_min_seq"] == 6
    assert workflow_return_points.current_pending_min_seq(point["id"]) == 6
