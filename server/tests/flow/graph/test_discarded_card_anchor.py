"""A discarded next card closes no anchor: a person adds a card after the card before it, the revision is confirmed
and the run takes it, while the discard holds. Without the discard the started card closes its anchor again."""
import pytest

from flowgate.flow.card.settings import repository as card_settings
from flowgate.flow.graph.run import discard
from flowgate.flow.graph.store import definition_store, run_store
from testkit import seed
from testkit.seed import flow_graph
from testkit.seed import flow_graph_release as states


def person_card(alias, user):
    return {"alias": alias, "node_type": "document", "doc_type": "T", "label": f"T {alias}",
            "assignee": flow_graph.human(user)}


@pytest.fixture
def three(flow, admin_user):
    """1 -> 2 -> 3 confirmed and run: 1 and 2 done, 3 not started, the run idle. -> (run_id, {1, 2, 3: node key})"""
    seed.documents.create_document(flow, admin_user, type_code="R", title="Requirement")
    graph = flow_graph.confirm(flow, admin_user, [flow_graph.root("1"), person_card("2", admin_user),
                                                  person_card("3", admin_user)], [("1", "2"), ("2", "3")])
    keys = {int(alias): key for alias, key in graph["keys"].items()}
    run_id = flow_graph.start(flow, admin_user)["run_id"]
    states.ran(run_id, (keys[1], keys[2]))
    return run_id, keys


def wire(record):
    """A stored draft or revision as the draft save request carries it."""
    nodes = [{"node_key": n["node_key"], "client_key": None, "node_type": n["node_type"], "doc_type": n.get("doc_type"),
              "palette_item_id": n.get("palette_item_id"), "label": n.get("label"),
              "assignee": ({"kind": "human", "user_id": n.get("assignee_user_id")}
                           if n.get("assignee_kind") == "human" else None)} for n in record["nodes"]]
    edges = [{"edge_id": e["edge_id"], "client_key": None, "source": e["source"], "target": e["target"],
              "condition": e.get("condition")} for e in record["edges"]]
    return nodes, edges


def save_card_after(client, flow, source, client_key):
    """A person's Canvas save: the current draft (else the latest revision) plus a new card after ``source``."""
    flow_id = flow["group_id"]
    draft = definition_store.draft(flow_id)
    nodes, edges = wire(draft or definition_store.revision(flow_id, definition_store.latest_revision_no(flow_id)))
    body = {"draft_version": draft["draft_version"] if draft else 0,
            "nodes": nodes + [{"client_key": client_key, "node_type": "document", "doc_type": "T", "label": "T"}],
            "edges": edges + [{"client_key": client_key + "_e", "source": source, "target": client_key}]}
    return client.put(f"/api/v1/flows/{flow_id}/graph/draft", json=body)


@pytest.mark.parametrize("status", ["open", "review"])
def test_discarded_next_card_closes_no_anchor_until_the_discard_is_gone(client, flow, admin_user, three, status):
    run_id, k = three
    flow_id = flow["group_id"]
    states.started(run_id, k[3], status)
    card_settings.put(flow_id, k[3], discard.FIELD, True, admin_user["user_id"])

    saved = save_card_after(client, flow, k[2], "tmp_new")
    adoption = client.get(f"/api/v1/flows/{flow_id}/runs/revision-adoption")

    assert saved.status_code == 200, saved.text
    assert adoption.status_code == 200 and adoption.json()["adoptable"] is True, adoption.text
    assert flow_graph.node_states(run_id)[k[3]] == status
    card_settings.remove(flow_id, k[3], discard.FIELD)
    refused = save_card_after(client, flow, k[2], "tmp_new2")
    assert refused.status_code == 409, refused.text
    error = refused.json()["error"]
    assert error["code"] == "graph_anchor_closed" and error["params"]["node_keys"] == [k[2]]
    assert error["params"]["blocked"][0]["started_next_node_keys"] == [k[3]]
    # F187-2: the idle run took the first save at once, while the discard held: the draft became revision 2 and the
    # run adopted it, nothing left to confirm (the draft stays on revision 2 with the version that save wrote).
    assert definition_store.settled_draft(flow_id)
    assert definition_store.draft(flow_id)["draft_version"] == saved.json()["draft_version"]
    assert definition_store.latest_revision_no(flow_id) == 2
    assert int(run_store.current_run(flow_id)["revision_no"]) == 2
