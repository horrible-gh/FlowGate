"""The start card after a kind change (R <-> B): the Canvas shows the kind of the new root document and draws the
references to the old one at the card, while the stored definition of the card keeps its kind."""
import json

import pytest

from flowgate.flow.graph.projection.graph_projector import GraphView, project_graph
from flowgate.flow.graph.projection.legacy_projector import project as project_documents
from flowgate.flow.graph.store import definition_store
from testkit import seed
from testkit.fakes.command_queue import command_controller  # noqa: F401 -- fixture of live_chat
from testkit.fakes.interaction_chat import live_chat  # noqa: F401 -- fixture
from testkit.seed import flow_graph, flow_workflow

FLOW = "proj.none.0048"
BOTH_WAYS = pytest.mark.parametrize("stored, shown", [("R", "B"), ("B", "R")])


def doc_id(seq, type_code):
    return f"{FLOW}.{seq:04d}-{type_code}"


def doc(seq, type_code, *, converted_to=None, **extra):
    row = {"doc_id": doc_id(seq, type_code), "type_code": type_code, "seq": seq, "title": f"{type_code} {seq}",
           "group_id": FLOW, "status": "open", "doc_review_status": "approved", **extra}
    if converted_to:
        row.update(superseded_by=converted_to,
                   meta=json.dumps({"converted_to": {"doc_id": converted_to, "mode": "succession"}}))
    return row


def start_row(doc_type):
    return {"node_key": "gn_r", "node_type": "document", "doc_type": doc_type, "label": "Start",
            "palette_item_id": "requirement" if doc_type == "R" else "bug"}


def drawn(docs, stored, bound):
    other = {"node_key": "gn_t", "node_type": "document", "doc_type": "T", "label": "Work", "palette_item_id": "task"}
    view = GraphView(mode="revision", nodes=[start_row(stored), other], bound_node_key="gn_r", bound_doc_id=bound)
    return project_graph(FLOW, "graph", docs, view)


def references(out):
    return [(e["source"], e["target"], e["relation"]) for e in out.edges if e["edge_class"] == "reference"]


@BOTH_WAYS
def test_the_start_card_shows_the_new_kind_and_keeps_the_stored_one(stored, shown):
    docs = [doc(1, stored, converted_to=doc_id(1, shown)), doc(1, shown)]

    start, other = drawn(docs, stored, doc_id(1, shown)).nodes

    assert (start["display_doc_type"], start["doc_type"], start["kind"]) == (shown, stored, "requirement")
    assert start["graph_node"]["palette_item_id"] == start_row(stored)["palette_item_id"]
    assert start["graph_node"]["label"] == "Start"
    assert start["document"]["doc_id"] == doc_id(1, shown)
    assert "display_doc_type" not in other and other["doc_type"] == "T"


@pytest.mark.parametrize("kind", ["R", "B"])
def test_a_start_card_never_converted_shows_its_stored_kind(kind):
    start = drawn([doc(1, kind)], kind, doc_id(1, kind)).nodes[0]

    assert start["display_doc_type"] == start["doc_type"] == kind


def test_a_start_card_without_its_document_has_no_shown_kind():
    start = drawn([], "R", None).nodes[0]

    assert "display_doc_type" not in start and (start["doc_type"], start["kind"]) == ("R", "requirement")


def test_references_to_a_converted_root_end_at_the_start_card():
    docs = [doc(1, "R", converted_to=doc_id(1, "B")), doc(1, "B", converted_to=doc_id(4, "R")), doc(4, "R"),
            doc(2, "N", triggered_by=doc_id(1, "R")), doc(3, "M", target_id=doc_id(1, "B"))]

    out = drawn(docs, "R", doc_id(4, "R"))

    assert references(out) == [("gn_r", f"doc:{doc_id(2, 'N')}", "triggered_by"),
                               ("gn_r", f"doc:{doc_id(3, 'M')}", "target")]
    assert out.external_relations == []


def test_references_to_a_converted_root_end_at_the_new_root_of_a_flow_without_a_graph():
    docs = [doc(1, "R", converted_to=doc_id(1, "B")), doc(1, "B"), doc(2, "N", triggered_by=doc_id(1, "R"))]

    out = project_documents(FLOW, "unassigned", docs, None, [], {}, set())

    assert references(out) == [(f"doc:{doc_id(1, 'B')}", f"doc:{doc_id(2, 'N')}", "triggered_by")]
    assert out.external_relations == []


@pytest.fixture
def converted(project, storage_root, admin_user):
    """``convert(stored, shown)``: a confirmed Flow ``start -> a`` whose root was handed over to a new document, with a
    memo that points at the old root."""
    def convert(stored, shown):
        flow = seed.flows.create_flow(project)
        old = flow_workflow.filed_document(flow, admin_user, type_code=stored)
        memo = flow_workflow.filed_document(flow, admin_user, type_code="M", target_id=old["doc_id"])
        keys = flow_graph.confirm(flow, admin_user, [flow_graph.root("r", doc_type=stored), flow_graph.card("a")],
                                  [("r", "a")])["keys"]
        live = flow_workflow.filed_document(flow, admin_user, type_code=shown)
        flow_workflow.succeed_root(old, live)
        return {"flow": flow, "keys": keys, "live": live, "memo": memo}

    return convert


@BOTH_WAYS
def test_the_canvas_of_a_confirmed_flow_follows_the_new_root_and_can_be_confirmed_again(client, admin_user, converted,
                                                                                       stored, shown):
    made = converted(stored, shown)
    flow, start = made["flow"], made["keys"]["r"]

    body = client.get(f"/api/v1/flows/{flow['group_id']}/canvas").json()

    node = next(n for n in body["nodes"] if n["node_key"] == start)
    assert (node["display_doc_type"], node["doc_type"]) == (shown, stored)
    assert node["document"]["doc_id"] == made["live"]["doc_id"]
    assert (start, f"doc:{made['memo']['doc_id']}") in {
        (e["source"], e["target"]) for e in body["edges"] if e["edge_class"] == "reference"}

    again = flow_graph.confirm(flow, admin_user, [
        flow_graph.kept(flow_graph.root("r", doc_type=node["doc_type"]), start),
        flow_graph.kept(flow_graph.card("a"), made["keys"]["a"]), flow_graph.card("b")],
        [(start, made["keys"]["a"]), (made["keys"]["a"], "b")])
    rows = definition_store.revision(flow["group_id"], again["revision_no"])["nodes"]
    assert next(row for row in rows if row["node_key"] == start)["doc_type"] == stored


def test_an_ai_reads_the_shown_kind_of_the_start_card(api_client, live_chat, admin_user, converted):  # noqa: F811
    made = converted("R", "B")
    chat = seed.conversations.create_conversation(made["flow"], admin_user)
    reader = api_client(token=live_chat(made["flow"], chat, mode="read_only").token)

    response = reader.get(f"/api/v2/ai/flows/{made['flow']['group_id']}/nodes/{made['keys']['r']}")

    assert response.status_code == 200, response.json()
    assert response.json()["card"]["doc_type"] == "B"
