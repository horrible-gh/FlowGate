"""After a kind change (R <-> B) hands a Flow's root over to a new document, every lookup of the root takes the new one:
the attachment owner, the root of a rework, the document a final approval completes and whether the Flow is over.
Without a kind change the root stays the one it was, cancelled or replaced on its card line."""
import pytest

from flowgate.flow.workflow.decision import rework
from flowgate.workspace.document.attachments.requests import service as attachment_requests
from flowgate.workspace.document.core import service as document_service
from flowgate.workspace.document.repository import documents
from flowgate.workspace.document.workflow.process_group_tree import get_hidden_group_tree
from flowgate.workspace.question import q
from testkit.seed import flow_card, flow_graph, flow_workflow
from testkit.seed import flow_graph_release as states, question_attempts as attempts
from testkit.seed.graph_test_cards import GraphCards


@pytest.fixture(params=[("R", "B"), ("B", "R")], ids=["requirement-to-bug", "bug-to-requirement"])
def roots(request, client, flow, admin_user, storage_root):
    """``{"old", "live"}``: the converted root, kept as history, and the document that took over."""
    old_type, new_type = request.param
    old = flow_workflow.filed_document(flow, admin_user, type_code=old_type)
    live = flow_workflow.convert_root(client, flow, admin_user, old, new_type)
    return {"old": flow_workflow.stored_document(old["doc_id"]), "live": live}


@pytest.fixture
def step(flow, admin_user, roots):
    return flow_workflow.filed_document(flow, admin_user, type_code="N", doc_review_status="approved")


def review_status(document):
    return flow_workflow.stored_document(document["doc_id"])["doc_review_status"]


@pytest.fixture(params=["cancelled", "replaced"])
def unconverted_root(request, flow, admin_user, storage_root):
    """The only root of a Flow whose kind never changed: cancelled, or replaced on its card line."""
    root = flow_workflow.filed_document(flow, admin_user, type_code="B")
    if request.param == "cancelled":
        flow_workflow.set_document_status(root, "cancelled")
    else:
        after = flow_workflow.filed_document(flow, admin_user, type_code="M", doc_review_status="approved")
        documents.set_superseded_by(root["doc_id"], after["doc_id"])
    return flow_workflow.stored_document(root["doc_id"])


def upload(client, flow):
    return client.post(f"/api/v1/flows/{flow['group_id']}/attachments", files={"file": ("a.txt", b"x")})


def attachment_owner_types(client, flow):
    listed = client.get(f"/api/v1/flows/{flow['group_id']}/attachments")
    assert listed.status_code == 200, listed.text
    return [item["source_type"] for item in listed.json()["attachments"]]


def test_a_flow_attachment_belongs_to_the_new_root(client, flow, roots):
    uploaded = upload(client, flow)

    assert uploaded.status_code == 201, uploaded.text
    assert attachment_owner_types(client, flow) == [roots["live"]["type_code"]]


def test_an_attachment_request_to_the_flow_targets_the_new_root(flow, roots):
    assert attachment_requests.resolve_card(flow["group_id"], "__flow__").doc_id == roots["live"]["doc_id"]


def test_no_attachment_goes_to_the_old_root_after_the_new_one_is_deleted(client, flow, admin_user, storage_root):
    flow_id = flow["group_id"]
    old, memo, live = (flow_workflow.filed_document(flow, admin_user, type_code=code) for code in ("R", "M", "B"))
    flow_workflow.succeed_root(old, live)
    document_service.delete_document(live["doc_id"], admin_user["user_id"])

    assert attachment_requests.resolve_card(flow_id, "__flow__").doc_id == memo["doc_id"]
    assert upload(client, flow).status_code == 201
    assert attachment_owner_types(client, flow) == ["M"]

    document_service.delete_document(memo["doc_id"], admin_user["user_id"])

    refused = upload(client, flow)
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "FLOW_DOCUMENT_MISSING")
    with pytest.raises(attachment_requests.RequestError) as error:
        attachment_requests.resolve_card(flow_id, "__flow__")
    assert error.value.code == "attachment_target_document_missing"
    assert attachment_owner_types(client, flow) == []


def test_a_root_whose_kind_never_changed_stays_the_root(client, flow, admin_user, unconverted_root):
    flow_id, root_id = flow["group_id"], unconverted_root["doc_id"]
    step = flow_workflow.filed_document(flow, admin_user, type_code="N", doc_review_status="approved")

    assert attachment_requests.resolve_card(flow_id, "__flow__").doc_id == root_id
    assert upload(client, flow).status_code == 201
    assert attachment_owner_types(client, flow) == ["B"]
    assert rework.group_workflow_root_doc(step)["doc_id"] == root_id
    completed = client.post("/api/v1/documents/workflow/finalize", json={"doc_id": step["doc_id"]})
    assert completed.status_code == 200, completed.text
    assert completed.json()["document"]["doc_id"] == root_id
    assert documents.group_root_wf_done(flow_id) is True and documents.groups_root_wf_done([flow_id]) == {flow_id}


def test_a_rework_from_a_step_or_from_the_old_root_finds_the_new_root(roots, step):
    for document in (step, roots["old"], roots["live"]):
        assert rework.group_workflow_root_doc(document)["doc_id"] == roots["live"]["doc_id"]


@pytest.mark.parametrize("asked_by", ["step", "old"])
def test_final_approval_completes_the_new_root(client, flow, roots, step, asked_by):
    before = review_status(roots["old"])
    document = {**roots, "step": step}[asked_by]

    response = client.post("/api/v1/documents/workflow/finalize", json={"doc_id": document["doc_id"]})

    assert response.status_code == 200, response.text
    assert response.json()["document"]["doc_id"] == roots["live"]["doc_id"]
    assert review_status(roots["live"]) == "wf_done" and review_status(roots["old"]) == before
    assert documents.group_root_wf_done(flow["group_id"]) is True


@pytest.mark.parametrize("roots", [("R", "B")], ids=["requirement-to-bug"], indirect=True)
def test_final_approval_finds_the_new_root_behind_200_later_documents(client, flow, admin_user, roots, step):
    flow_workflow.crowd(flow, admin_user)

    response = client.post("/api/v1/documents/workflow/finalize", json={"doc_id": step["doc_id"]})

    assert response.status_code == 200, response.text
    assert response.json()["document"]["doc_id"] == roots["live"]["doc_id"]
    assert review_status(roots["live"]) == "wf_done"


def test_approving_the_final_approval_document_completes_the_new_root(client, flow, admin_user, roots):
    live = roots["live"]
    decided = flow_workflow.decide(client, live, ("N",), doc_class=live["type_code"])
    assert decided.status_code == 201, decided.text
    for type_code in ("N", "NR"):
        filed = flow_workflow.filed_document(flow, admin_user, type_code=type_code, doc_review_status="pending_review")
        assert client.post(f"/api/v1/documents/{filed['doc_id']}/workflow/recover", json={}).status_code == 200
        approved = client.post(f"/api/v1/documents/{filed['doc_id']}/review_transitions/approve", json={})
        assert approved.status_code == 200, approved.text

    created = client.post("/api/v1/documents/workflow/final-approval", json={"doc_id": live["doc_id"]})
    assert created.status_code == 201, created.text
    assert created.json()["data"]["target_id"] == live["doc_id"]
    approved = client.post(f"/api/v1/documents/{created.json()['doc_id']}/review_transitions/approve", json={})

    assert approved.status_code == 200, approved.text
    assert review_status(live) == "wf_done" and review_status(roots["old"]) != "wf_done"


def test_a_completed_old_root_does_not_complete_the_flow(flow, roots):
    flow_id = flow["group_id"]
    flow_workflow.set_review_status(roots["old"], "wf_done")

    assert documents.group_root_wf_done(flow_id) is False and documents.groups_root_wf_done([flow_id]) == set()

    flow_workflow.set_review_status(roots["live"], "wf_done")

    assert documents.group_root_wf_done(flow_id) is True and documents.groups_root_wf_done([flow_id]) == {flow_id}


def test_a_flow_reopened_after_the_change_is_back_in_the_tree_and_the_open_questions(flow, admin_user, roots, step, store):
    flow_id, project_id = flow["group_id"], flow["project_id"]
    nodes = [flow_graph.root("root", doc_type=roots["live"]["type_code"]),
             flow_graph.card("work", assignee=flow_graph.human(admin_user))]
    keys = flow_graph.confirm(flow, admin_user, nodes, [("root", "work")])["keys"]
    run_id = flow_graph.start(flow, admin_user)["run_id"]
    states.ran(run_id, keys.values())
    cards = GraphCards(flow, run_id, keys, {keys[node["alias"]]: node for node in nodes}, admin_user, store)
    attempts.shown(cards, "work", result=step)
    flow_card.question(step["doc_id"], admin_user)

    def shown():
        return (flow_id not in documents.get_terminal_group_ids(project_id),
                flow_id in {node["id"] for node in get_hidden_group_tree(project_id)["nodes"]},
                [item["doc_id"] for item in q.list_open_items(project_id=project_id)] == [step["doc_id"]])

    assert shown() == (True, True, True)
    flow_workflow.set_review_status(roots["old"], "wf_done")
    flow_workflow.set_review_status(roots["live"], "wf_done")
    completed = shown()
    flow_workflow.set_review_status(roots["live"], "wf_in_progress")

    assert (completed, shown()) == ((False, False, False), (True, True, True))
