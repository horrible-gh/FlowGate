"""Saving a definition with subflow cards: ``PUT /flows/{flow_id}/graph/draft`` for one canvas or the whole
definition, what a new subflow card brings, the refusals, and the membership a confirmed revision keeps."""
import pytest

from flowgate.flow.graph.store import definition_store
from flowgate.flow.graph.run.recovery import draft_restore
from testkit.seed import flow_graph


def draft_path(flow):
    return f"/api/v1/flows/{flow['group_id']}/graph/draft"


def save(client, flow, body):
    return client.put(draft_path(flow), json=body)


def draft(flow):
    return definition_store.draft(flow["group_id"])


def cards(record):
    return {node["node_key"]: node for node in record["nodes"]}


def arrows(record):
    return {(edge["edge_id"], edge["source"], edge["target"]) for edge in record["edges"]}


def refusal(response, status=422):
    assert response.status_code == status, response.json()
    error = response.json()["error"]
    assert error["message"]
    return error["code"], error["params"]


@pytest.fixture
def keys(flow, admin_user):
    """``r -> s -> b`` with ``start -> x -> end`` and a loose ``y`` inside ``s``."""
    return flow_graph.with_subflow(flow, admin_user, loose=("y",))


def test_a_new_subflow_brings_its_start_its_end_and_the_arrow_between(client, flow):
    response = save(client, flow, {"draft_version": 0, "canvas": "main", "edges": [], "nodes": [
        {"client_key": "tmp_s", "node_type": "subflow", "label": "Checkout"}]})

    assert response.status_code == 200, response.json()
    body = response.json()
    [made] = body["subflows"]
    assert set(body["key_map"]) == {"tmp_s"} and made["node_key"] == body["key_map"]["tmp_s"]
    stored = cards(draft(flow))
    assert {key: (n["node_type"], n["label"], n.get("subflow_key")) for key, n in stored.items()} == {
        made["node_key"]: ("subflow", "Checkout", None),
        made["start_node_key"]: ("subflow_start", "Checkout", made["node_key"]),
        made["end_node_key"]: ("subflow_end", "Checkout", made["node_key"])}
    assert arrows(draft(flow)) == {(made["edge_id"], made["start_node_key"], made["end_node_key"])}


def new_subflow(*cards, arrows=()):
    """A whole definition with a new subflow card that brings its own start and end card, and ``cards`` inside."""
    inside = [("start", "subflow_start"), ("end", "subflow_end"), *((card, "custom") for card in cards)]
    return {"draft_version": 0, "nodes": [
        {"client_key": "tmp_s", "node_type": "subflow", "label": "Checkout"},
        *({"client_key": f"tmp_{name}", "node_type": node_type, "label": "Inside", "subflow_key": "tmp_s"}
          for name, node_type in inside)],
        "edges": [{"client_key": f"tmp_{source}_{target}", "source": f"tmp_{source}", "target": f"tmp_{target}"}
                  for source, target in arrows]}


@pytest.mark.parametrize("cards, sent", [((), ()), (("x",), (("start", "x"),))],
                         ids=["no arrow", "an arrow that ends inside"])
def test_a_new_subflow_sent_with_its_start_and_end_is_joined(client, flow, cards, sent):
    response = save(client, flow, new_subflow(*cards, arrows=sent))

    assert response.status_code == 200, response.json()
    key_map, [made] = response.json()["key_map"], response.json()["subflows"]
    assert [made[name] for name in ("node_key", "start_node_key", "end_node_key")] == [
        key_map[name] for name in ("tmp_s", "tmp_start", "tmp_end")]
    assert (made["edge_id"], key_map["tmp_start"], key_map["tmp_end"]) in arrows(draft(flow))
    assert len(draft(flow)["edges"]) == len(sent) + 1 and len(draft(flow)["nodes"]) == len(cards) + 3


@pytest.mark.parametrize("cards, sent, direct", [
    ((), (("start", "end"),), "tmp_start_end"), (("x",), (("start", "x"), ("x", "end")), None)],
    ids=["by an arrow", "through a card"])
def test_a_new_subflow_sent_already_joined_gets_no_second_arrow(client, flow, cards, sent, direct):
    response = save(client, flow, new_subflow(*cards, arrows=sent))

    assert response.status_code == 200, response.json()
    key_map, [made] = response.json()["key_map"], response.json()["subflows"]
    assert made["edge_id"] == key_map.get(direct)
    assert {(source, target) for _id, source, target in arrows(draft(flow))} == {
        (key_map[f"tmp_{source}"], key_map[f"tmp_{target}"]) for source, target in sent}


@pytest.mark.parametrize("missing", ["tmp_start", "tmp_end"])
def test_a_new_subflow_sent_with_only_one_of_the_two_is_refused(client, flow, missing):
    body = new_subflow()
    body["nodes"] = [node for node in body["nodes"] if node["client_key"] != missing]

    code, _params = refusal(save(client, flow, body))

    assert code == "subflow_incomplete" and draft(flow) is None


def test_a_stored_subflow_whose_arrow_was_cut_stays_cut(client, flow, keys):
    body = {**flow_graph.canvas_request(flow, keys["s"]), "edges": []}

    response = save(client, flow, body)

    assert response.status_code == 200, response.json()
    assert "subflows" not in response.json()
    assert not any(keys["start"] == source for _id, source, _target in arrows(draft(flow)))


def test_saving_the_main_canvas_keeps_the_cards_and_arrows_inside(client, flow, keys):
    before = draft(flow)
    body = flow_graph.canvas_request(flow, "main")
    body["nodes"] = [n for n in body["nodes"] if n["node_key"] != keys["b"]]
    body["edges"] = [e for e in body["edges"] if e["target"] != keys["b"]]

    response = save(client, flow, body)

    assert response.status_code == 200, response.json()
    assert response.json()["removed_node_keys"] == [keys["b"]] and "subflows" not in response.json()
    after = draft(flow)
    assert set(cards(before)) - set(cards(after)) == {keys["b"]}
    assert all(cards(after)[key] == card for key, card in cards(before).items() if key != keys["b"])
    assert {pair for pair in arrows(before) if keys["b"] not in pair} == arrows(after)


def test_saving_the_inside_keeps_the_main_canvas(client, flow, keys):
    before = draft(flow)
    body = flow_graph.canvas_request(flow, keys["s"])
    body["nodes"] = [n for n in body["nodes"] if n["node_key"] != keys["y"]]
    body["nodes"].append({"client_key": "tmp_z", "node_type": "gate", "label": "Check"})

    response = save(client, flow, body)

    assert response.status_code == 200, response.json()
    after, added = draft(flow), response.json()["key_map"]["tmp_z"]
    assert cards(after)[added]["subflow_key"] == keys["s"]
    assert response.json()["removed_node_keys"] == [keys["y"]]
    kept = {key: card for key, card in cards(before).items() if key != keys["y"]}
    assert kept == {key: card for key, card in cards(after).items() if key != added}
    assert arrows(before) == arrows(after)


def test_the_whole_definition_can_be_saved_without_naming_a_canvas(client, flow, keys):
    before = draft(flow)

    response = save(client, flow, flow_graph.canvas_request(flow))

    assert response.status_code == 200, response.json()
    assert (cards(draft(flow)), arrows(draft(flow))) == (cards(before), arrows(before))


def test_a_request_without_a_canvas_that_drops_inner_cards_is_refused(client, flow, keys):
    before = draft(flow)
    body = flow_graph.canvas_request(flow, "main")
    del body["canvas"]

    code, params = refusal(save(client, flow, body))

    assert code == "subflow_canvas_required"
    assert set(params["node_keys"]) == {keys[name] for name in ("start", "x", "y", "end")}
    assert draft(flow) == before


def test_a_card_or_arrow_of_another_canvas_is_refused(client, flow, keys):
    body = flow_graph.canvas_request(flow, "main")
    whole = flow_graph.canvas_request(flow)
    body["nodes"].append(next(n for n in whole["nodes"] if n["node_key"] == keys["x"]))
    body["edges"].append(next({**e, "source": keys["r"], "target": keys["b"]} for e in whole["edges"]
                              if e["target"] == keys["x"]))

    code, params = refusal(save(client, flow, body))

    assert code == "invalid_request"
    assert {(e["field"], e["reason"]) for e in params["errors"]} == {
        ("nodes[3].node_key", "not_on_this_canvas"), ("edges[2].edge_id", "not_on_this_canvas")}


@pytest.mark.parametrize("canvas, reason", [("gn_nowhere", "unknown_subflow"), ("", "not_a_string"),
                                            (7, "not_a_string"), ("g" * 121, "too_long")])
def test_a_canvas_that_is_none_is_refused(client, flow, keys, canvas, reason):
    code, params = refusal(save(client, flow, {**flow_graph.canvas_request(flow, "main"), "canvas": canvas}))

    assert code == "invalid_request"
    assert {"field": "canvas", "reason": reason} in params["errors"]


def test_a_subflow_inside_a_subflow_is_refused(client, flow, keys):
    body = flow_graph.canvas_request(flow, keys["s"])
    body["nodes"].append({"client_key": "tmp_t", "node_type": "subflow", "label": "Nested"})

    code, params = refusal(save(client, flow, body))

    assert code == "subflow_nested" and len(params["node_keys"]) == 1


@pytest.mark.parametrize("canvas, source, target", [
    ("main", "b", "x"), ("s", "x", "b"), (None, "r", "start"), (None, "end", "b")])
def test_an_arrow_between_two_canvases_is_refused(client, flow, keys, canvas, source, target):
    before = draft(flow)
    body = flow_graph.canvas_request(flow, keys.get(canvas, canvas))
    body["edges"].append({"client_key": "tmp_cross", "source": keys[source], "target": keys[target]})

    code, params = refusal(save(client, flow, body))

    assert code == "subflow_link_crosses"
    assert params["arrows"] == [{"source": keys[source], "target": keys[target]}]
    assert draft(flow) == before


@pytest.mark.parametrize("canvas, source, target", [("main", "start", "end"), ("main", "y", "x"), ("s", "r", "b")])
@pytest.mark.parametrize("stored", [False, True], ids=["new arrow", "stored arrow turned"])
def test_an_arrow_between_two_cards_of_another_canvas_is_refused(client, flow, keys, canvas, source, target, stored):
    before = draft(flow)
    body = flow_graph.canvas_request(flow, keys.get(canvas, canvas))
    ends = {"source": keys[source], "target": keys[target]}
    sent = [{**body["edges"][0], **ends}, *body["edges"][1:]] if stored else [
        *body["edges"], {"client_key": "tmp_away", **ends}]
    index = 0 if stored else len(body["edges"])

    code, params = refusal(save(client, flow, {**body, "edges": sent}))

    assert code == "invalid_request"
    assert params["errors"] == [{"field": f"edges[{index}].{end}", "reason": "not_on_this_canvas"}
                                for end in ("source", "target")]
    assert draft(flow) == before


@pytest.mark.parametrize("canvas, source, target", [("main", "r", "b"), ("s", "start", "y")])
def test_a_new_arrow_changes_only_the_canvas_it_is_saved_on(client, flow, keys, canvas, source, target):
    before = draft(flow)
    body = flow_graph.canvas_request(flow, keys.get(canvas, canvas))
    kept = [e for e in body["edges"] if e["target"] != keys[target]]
    new = {"client_key": "tmp_new", "source": keys[source], "target": keys[target]}

    response = save(client, flow, {**body, "edges": [*kept, new]})

    assert response.status_code == 200, response.json()
    here = {n["node_key"] for n in body["nodes"]}
    others = [{arrow for arrow in arrows(record) if arrow[1] not in here} for record in (before, draft(flow))]
    assert others[0] and others[0] == others[1]
    assert (response.json()["key_map"]["tmp_new"], keys[source], keys[target]) in arrows(draft(flow))


@pytest.mark.parametrize("canvas, dropped", [("main", "s"), ("s", "start"), ("s", "end")])
def test_a_save_that_leaves_only_part_of_a_subflow_is_refused(client, flow, keys, canvas, dropped):
    body = flow_graph.canvas_request(flow, keys.get(canvas, canvas))
    body["nodes"] = [n for n in body["nodes"] if n["node_key"] != keys[dropped]]
    body["edges"] = [e for e in body["edges"] if keys[dropped] not in (e["source"], e["target"])]

    code, _params = refusal(save(client, flow, body))

    assert code == "subflow_incomplete"


def test_a_start_card_on_the_main_canvas_is_refused(client, flow):
    code, _params = refusal(save(client, flow, {"draft_version": 0, "edges": [], "nodes": [
        {"client_key": "tmp_a", "node_type": "subflow_start", "label": "Alone"}]}))

    assert code == "subflow_incomplete"


@pytest.mark.parametrize("field, value, reason", [
    ("doc_type", "T", "must_be_null_for_non_document"),
    ("assignee", {"kind": "human", "user_id": "someone"}, "must_be_null_for_subflow_node")])
def test_a_subflow_card_takes_no_document_and_no_assignee(client, flow, field, value, reason):
    code, params = refusal(save(client, flow, {"draft_version": 0, "edges": [], "nodes": [
        {"client_key": "tmp_s", "node_type": "subflow", "label": "S", field: value}]}))

    assert code == "invalid_request"
    assert params["errors"] == [{"field": f"nodes[0].{field}", "reason": reason}]


def test_the_card_limit_counts_the_cards_of_every_canvas(client, flow, keys):
    body = flow_graph.canvas_request(flow, "main")
    body["nodes"] += [{"client_key": f"tmp_{i}", "node_type": "custom", "label": "More"} for i in range(294)]

    code, params = refusal(save(client, flow, body))

    assert code == "invalid_request" and {"field": "nodes", "reason": "too_many_items"} in params["errors"]


def test_a_card_does_not_change_its_canvas_or_become_a_subflow(client, flow, keys):
    body = flow_graph.canvas_request(flow)
    for node in body["nodes"]:
        if node["node_key"] == keys["b"]:
            node["subflow_key"] = keys["s"]
        if node["node_key"] == keys["x"]:
            node["node_type"] = "subflow"

    _code, params = refusal(save(client, flow, body))

    assert {e["reason"] for e in params["errors"]} == {"cannot_change"} and len(params["errors"]) == 2


def test_the_end_card_takes_two_lines_and_a_plain_card_inside_does_not(client, flow, keys):
    body = flow_graph.canvas_request(flow, keys["s"])
    both = [*body["edges"], {"client_key": "tmp_1", "source": keys["start"], "target": keys["y"]}]
    into_end = {"client_key": "tmp_2", "source": keys["y"], "target": keys["end"]}
    into_card = {"client_key": "tmp_2", "source": keys["y"], "target": keys["x"]}

    refused = save(client, flow, {**body, "edges": [*both, into_card]})
    taken = save(client, flow, {**body, "edges": [*both, into_end]})

    code, params = refusal(refused)
    assert code == "graph_join_card_required" and params["node_keys"] == [keys["x"]]
    assert taken.status_code == 200, taken.json()


def test_a_confirmed_revision_keeps_which_cards_are_inside(client, flow, admin_user, keys):
    stored = draft(flow)

    revision_no = flow_graph.confirm_stored(flow, admin_user)["revision_no"]

    confirmed = definition_store.revision(flow["group_id"], revision_no)
    assert confirmed["nodes"] == stored["nodes"] and confirmed["edges"] == stored["edges"]
    assert definition_store.draft(flow["group_id"]) is None
    wire = client.get(f"/api/v1/flows/{flow['group_id']}/graph").json()["latest_revision"]["nodes"]
    assert {n["node_key"] for n in wire if n.get("subflow_key") == keys["s"]} == {
        keys[name] for name in ("start", "x", "y", "end")}
    assert all("subflow_key" not in n for n in wire if n["node_key"] in (keys["r"], keys["s"], keys["b"]))


def test_a_canvas_saved_on_a_revision_starts_from_all_its_cards(client, flow, admin_user, keys):
    flow_graph.confirm_stored(flow, admin_user)
    before = definition_store.revision(flow["group_id"], 1)

    response = save(client, flow, flow_graph.canvas_request(flow, "main"))

    assert response.status_code == 200, response.json()
    assert (cards(draft(flow)), arrows(draft(flow))) == (cards(before), arrows(before))


def test_the_same_cards_in_another_subflow_are_a_draft_to_confirm(flow, admin_user, keys):
    flow_id = flow["group_id"]
    flow_graph.confirm_stored(flow, admin_user)
    confirmed = definition_store.revision(flow_id, 1)
    record = {"draft_version": confirmed["source_draft_version"], "base_revision_no": 1,
              "updated_at": confirmed["confirmed_at"], "nodes": confirmed["nodes"], "edges": confirmed["edges"]}
    moved = [{k: v for k, v in n.items() if k != "subflow_key" or n["node_key"] != keys["y"]}
             for n in record["nodes"]]

    assert definition_store.settled_draft(flow_id, record)
    assert not definition_store.settled_draft(flow_id, {**record, "nodes": moved})


def test_a_draft_put_back_to_the_run_keeps_which_cards_are_inside(flow, admin_user, keys):
    flow_graph.confirm_stored(flow, admin_user)
    flow_graph.start(flow, admin_user)
    whole = definition_store.revision(flow["group_id"], 1)
    without_root = [n for n in whole["nodes"] if n["node_key"] != keys["r"]]

    nodes, _edges, added = draft_restore.restored(flow["group_id"], without_root, whole["edges"])

    assert keys["r"] in added
    assert {n["node_key"]: n for n in nodes} == cards(whole)


def test_a_flow_without_a_subflow_answers_and_stores_as_before(client, flow):
    nodes = [{"client_key": "tmp_r", "node_type": "document", "doc_type": "R", "label": "Requirement"},
             {"client_key": "tmp_a", "node_type": "custom", "label": "Work"}]
    edges = [{"client_key": "tmp_e", "source": "tmp_r", "target": "tmp_a"}]

    first = save(client, flow, {"draft_version": 0, "nodes": nodes, "edges": edges})
    again = save(client, flow, flow_graph.canvas_request(flow, "main"))

    assert first.status_code == again.status_code == 200
    assert set(first.json()) == set(again.json()) and "subflows" not in first.json()
    assert again.json()["removed_node_keys"] == [] == again.json()["removed_edge_ids"]
    assert all("subflow_key" not in n for n in draft(flow)["nodes"])
