"""Only the server may insert a card before a started card."""
import pytest

from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.flow.graph.engine import graph_service
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.model import draft_request
from flowgate.flow.graph.projection.flow_snapshot import registered_doc_types
from flowgate.flow.graph.run import editing
from flowgate.flow.graph.run.source_card import placement
from testkit.seed import flow_graph, flow_graph_work, source_cards


def put_between(keys, record, *, condition=None, source="a", more=()):
    """The definition with ``n_new`` between ``a`` and the started card ``b``."""
    old = next(e for e in record["edges"] if e["target"] == keys["b"])
    new = {**next(n for n in record["nodes"] if n["node_key"] == keys["c"]), "node_key": "n_new"}
    edges = [e for e in record["edges"] if e is not old]
    edges += [{**old, "edge_id": "e_in", "source": keys[source], "target": "n_new"},
              {**old, "edge_id": "e_out", "source": "n_new", "condition": condition}]
    edges += [{"edge_id": f"e_more_{at}", "source": keys.get(start, start), "target": keys.get(end, end),
               "condition": None} for at, (start, end) in enumerate(more)]
    return [*record["nodes"], new], edges


@pytest.mark.parametrize("placed, change", [
    ((), {}), (("n_new",), {"condition": "approved"}), (("n_new",), {"source": "r"}),
    (("n_new",), {"more": [("r", "n_new")]}), (("n_new",), {"more": [("r", "b")]})],
    ids=["not-by-the-server", "condition", "other-source", "second-arrow-in", "second-arrow-into-the-card"])
def test_any_other_change_before_a_started_card_is_refused(flow, admin_user, placed, change):
    work = flow_graph_work.begin(flow, admin_user, ["r a b c"])
    work.finish("a")
    record = source_cards.revision(flow)
    editing.protect_definition(flow["group_id"], *put_between(work.keys, record), placed=frozenset({"n_new"}))

    with pytest.raises(GraphApiError) as refused:
        editing.protect_definition(flow["group_id"], *put_between(work.keys, record, **change),
                                   placed=frozenset(placed))

    assert (refused.value.code, refused.value.params["node_keys"]) == ("graph_node_protected", [work.keys["b"]])


def drawn_between(flow, user) -> tuple:
    """A run whose card ``b`` is started, and the save request with a new card between ``a`` and ``b``."""
    work = flow_graph_work.begin(flow, user, ["r a b c"])
    work.finish("a")
    body = flow_graph.canvas_request(flow)
    body["nodes"].append({"client_key": "tmp_new", "node_type": "custom", "label": "Between"})
    body["edges"] = [e for e in body["edges"] if e["target"] != work.keys["b"]] + [
        {"client_key": "tmp_in", "source": work.keys["a"], "target": "tmp_new"},
        {"client_key": "tmp_out", "source": "tmp_new", "target": work.keys["b"]}]
    return work, body


def test_a_person_who_draws_a_card_before_a_started_one_is_refused(client, flow, admin_user):
    _work, body = drawn_between(flow, admin_user)

    response = client.put(f"/api/v1/flows/{flow['group_id']}/graph/draft", json=body)

    assert (response.status_code, response.json()["error"]["code"]) == (409, "graph_node_protected")


def test_the_save_of_a_chat_ai_with_a_card_before_a_started_one_is_refused(flow, admin_user):
    """The save the chat's placement makes (``chat.control.service.place``), given the shape only the server may make."""
    work, body = drawn_between(flow, admin_user)
    stored = flow_graph.canvas_request(flow)

    with editing.acting_as(editing.AI), pytest.raises(GraphApiError) as refused:
        with_flow_guard(flow["group_id"], lambda: graph_service.write_draft(
            flow, admin_user["user_id"], draft_request.parse_draft(body), None,
            registered_doc_types(flow["project_id"]), join_rule=True))

    assert (refused.value.code, refused.value.params["node_keys"]) == ("graph_node_protected", [work.keys["b"]])
    assert flow_graph.canvas_request(flow) == stored


@pytest.mark.parametrize("head, arrows", [("h", [("new", "h"), ("h", "z")]), ("gone", [("h", "z")])])
def test_a_card_in_front_of_the_line_is_joined_to_the_first_card_the_draft_still_has(head, arrows):
    nodes, edges = [{"node_key": "h"}, {"node_key": "z"}], [
        {"edge_id": "e1", "source": "h", "target": "z", "condition": None}]

    made = placement.splice(nodes, edges, placement.Place(None, None, head), {"node_key": "new"}, "e_in", "e_out",
                            known=[])

    assert [(e["source"], e["target"]) for e in made.edges] == arrows and {"node_key": "new"} in made.nodes
