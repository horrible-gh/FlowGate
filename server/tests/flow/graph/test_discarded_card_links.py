"""Arrows around a discarded card: it takes no new arrow, the arrows it had stay, and deleting it joins the card before
it to the card after it, also when that card has started."""
import pytest

from flowgate.flow.card.settings import repository as card_settings
from flowgate.flow.graph.engine import line_service
from flowgate.flow.graph.run import discard
from flowgate.flow.graph.store import definition_store, run_store
from testkit import seed
from testkit.seed import flow_graph
from testkit.seed import flow_graph_release as states


def person_card(alias, user):
    return {"alias": alias, "node_type": "document", "doc_type": "T", "label": f"T {alias}",
            "assignee": flow_graph.human(user)}


@pytest.fixture
def drawn(flow, admin_user):
    """``drawn(edges)``: the cards the arrows name, confirmed and run, every card pending. -> (run_id, {alias: key})"""
    def make(edges):
        seed.documents.create_document(flow, admin_user, type_code="R", title="Requirement")
        aliases = list(dict.fromkeys(alias for edge in edges for alias in edge))
        nodes = [flow_graph.root(aliases[0])] + [person_card(alias, admin_user) for alias in aliases[1:]]
        keys = flow_graph.confirm(flow, admin_user, nodes, edges)["keys"]
        run_id = flow_graph.start(flow, admin_user)["run_id"]
        states.ran(run_id, [keys[aliases[0]]])
        return run_id, keys
    return make


@pytest.fixture
def discarded(flow, admin_user):
    return lambda key: card_settings.put(flow["group_id"], key, discard.FIELD, True, admin_user["user_id"])


def latest(flow):
    return definition_store.revision(flow["group_id"], definition_store.latest_revision_no(flow["group_id"]))


def wire(node):
    """A stored card as the draft save request carries it: the person who works on it is one ``assignee``."""
    person = {"kind": "human", "user_id": node.get("assignee_user_id")} if node.get("assignee_kind") == "human" else None
    return dict(node, client_key=None, assignee=person)


def save(client, flow, *, without=(), arrows=(), cards=(), cut=(), was=None):
    """A person's Canvas save on the latest definition: ``without`` cards and their arrows and the ``cut`` arrows,
    ``arrows`` and ``cards`` new (``was``: the key a new card had before an undo brought it back)."""
    draft = definition_store.draft(flow["group_id"])
    record = draft or latest(flow)
    nodes = [wire(n) for n in record["nodes"] if n["node_key"] not in without]
    edges = [dict(e, client_key=None) for e in record["edges"]
             if not {e["source"], e["target"]} & set(without) and (e["source"], e["target"]) not in cut]
    body = {"draft_version": draft["draft_version"] if draft else 0,
            "nodes": nodes + [{"client_key": c, "node_type": "document", "doc_type": "T", "label": "T",
                               "discarded_from": (was or {}).get(c)} for c in cards],
            "edges": edges + [{"client_key": f"tmp_e{i}", "source": s, "target": t} for i, (s, t) in enumerate(arrows)]}
    return client.put(f"/api/v1/flows/{flow['group_id']}/graph/draft", json=body)


def pairs(record):
    return {(e["source"], e["target"]) for e in record["edges"]}


@pytest.mark.parametrize("out", [True, False])
def test_a_discarded_card_takes_no_new_arrow_and_keeps_the_ones_it_has(client, flow, drawn, discarded, out):
    _run_id, k = drawn([("r", "a"), ("a", "b")])
    discarded(k["b"])
    before = pairs(latest(flow))

    arrow = (k["b"], "tmp_n") if out else ("tmp_n", k["b"])
    refused = save(client, flow, cards=["tmp_n"], arrows=[arrow])
    kept = save(client, flow, cards=["tmp_n"], arrows=[(k["a"], "tmp_n")])

    assert refused.status_code == 409, refused.text
    error = refused.json()["error"]
    assert (error["code"], error["params"]["node_keys"]) == ("graph_discarded_card_link", [k["b"]])
    assert kept.status_code == 200, kept.text
    assert before < pairs(latest(flow))


@pytest.mark.parametrize("run_status", ["idle", "running", "paused"])
@pytest.mark.parametrize("status", ["pending", "open", "review", "done"])
def test_deleting_a_discarded_card_joins_its_neighbours_whatever_the_next_card_did(client, flow, drawn, discarded,
                                                                                   status, run_status):
    run_id, k = drawn([("r", "a"), ("a", "b"), ("b", "c")])
    states.set_status(run_id, k["a"], "done")
    if status in ("open", "review"):
        states.started(run_id, k["c"], status)
    else:
        states.set_status(run_id, k["c"], status)
    if run_status != "idle":
        states.held(run_id, run_status)
    discarded(k["b"])
    before = flow_graph.node_states(run_id)[k["c"]]

    saved = save(client, flow, without=[k["b"]], arrows=[(k["a"], k["c"])])

    assert saved.status_code == 200, saved.text
    assert pairs(latest(flow)) == {(k["r"], k["a"]), (k["a"], k["c"])}
    run = run_store.current_run(flow["group_id"])
    assert int(run["revision_no"]) == definition_store.latest_revision_no(flow["group_id"])
    assert flow_graph.node_states(run_id)[k["c"]] == before == status


@pytest.mark.parametrize("was_discarded", [True, False])
def test_a_deleted_card_an_undo_brings_back_is_discarded_as_it_was(client, flow, drawn, discarded, was_discarded):
    _run_id, k = drawn([("r", "a"), ("a", "b"), ("b", "c")])
    flow_id = flow["group_id"]
    if was_discarded:
        discarded(k["b"])
        card_settings.put(flow_id, k["b"], discard.REASON_FIELD, "Not needed", None)
    deleted = save(client, flow, without=[k["b"]], arrows=[(k["a"], k["c"])] if was_discarded else [])

    undone = save(client, flow, cards=["tmp_b"], was={"tmp_b": k["b"]}, cut=[(k["a"], k["c"])],
                  arrows=[(k["a"], "tmp_b"), ("tmp_b", k["c"])])

    assert (deleted.status_code, undone.status_code) == (200, 200), deleted.text + undone.text
    back = undone.json()["key_map"]["tmp_b"]
    assert discard.state_of(flow_id, back) == {"discarded": was_discarded,
                                               "discard_reason": "Not needed" if was_discarded else None}
    assert pairs(latest(flow)) == {(k["r"], k["a"]), (k["a"], back), (back, k["c"])}


def test_a_card_that_kept_its_key_cannot_take_over_a_discard(client, flow, drawn):
    _run_id, k = drawn([("r", "a")])
    body = {"draft_version": 0, "nodes": [dict(wire(n), discarded_from=k["a"]) for n in latest(flow)["nodes"]], "edges": []}

    refused = client.put(f"/api/v1/flows/{flow['group_id']}/graph/draft", json=body)

    assert refused.status_code == 422, refused.text
    assert {"field": "nodes[0].discarded_from", "reason": "must_be_null_with_existing_key"} in (
        refused.json()["error"]["params"]["errors"])


def test_an_arrow_that_replaces_no_deleted_card_into_a_started_card_is_refused(client, flow, drawn, discarded):
    run_id, k = drawn([("r", "a"), ("a", "b"), ("b", "c"), ("r", "d")])
    states.set_status(run_id, k["c"], "done")
    discarded(k["b"])

    refused = save(client, flow, without=[k["b"]], arrows=[(k["a"], k["c"]), (k["d"], k["c"])])

    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["code"] == "graph_node_protected"


def test_two_discarded_cards_in_a_row_are_deleted_one_after_the_other(client, flow, drawn, discarded):
    run_id, k = drawn([("r", "a"), ("a", "b"), ("b", "c"), ("c", "d")])
    states.set_status(run_id, k["d"], "done")
    discarded(k["b"])
    discarded(k["c"])

    first = save(client, flow, without=[k["b"]], arrows=[(k["a"], k["c"])])
    second = save(client, flow, without=[k["c"]], arrows=[(k["a"], k["d"])])

    assert (first.status_code, second.status_code) == (200, 200), first.text + second.text
    assert pairs(latest(flow)) == {(k["r"], k["a"]), (k["a"], k["d"])}


def test_lines_that_met_at_a_deleted_discarded_card_meet_at_the_card_after_it(client, flow, admin_user, discarded):
    nodes = [flow_graph.root("r"), flow_graph.card("a"), flow_graph.card("b"), flow_graph.join("j"), flow_graph.card("c")]
    k = flow_graph.confirm(flow, admin_user, nodes, [("r", "a"), ("r", "b"), ("a", "j"), ("b", "j"), ("j", "c")])["keys"]
    flow_id = flow["group_id"]
    before = line_service.lines_of(flow_id, latest(flow)).line_of
    discarded(k["j"])

    saved = save(client, flow, without=[k["j"]], arrows=[(k["a"], k["c"]), (k["b"], k["c"])])

    assert saved.status_code == 200, saved.text
    draft = definition_store.draft(flow_id)
    assert {(k["a"], k["c"]), (k["b"], k["c"])} < pairs(draft)
    after = line_service.lines_of(flow_id, draft).line_of
    assert [after[k[alias]] for alias in "abc"] == [before[k[alias]] for alias in "abc"]


@pytest.mark.parametrize("chosen", [None, "d"])
def test_the_cards_after_a_deleted_discarded_branch_card_stay_on_their_lines(client, flow, admin_user, drawn, discarded,
                                                                             chosen):
    _run_id, k = drawn([("r", "b"), ("b", "c"), ("b", "d")])
    flow_id = flow["group_id"]
    if chosen:
        line_service.set_mainline(flow, admin_user["user_id"], k["b"], k[chosen])
    before = line_service.lines_of(flow_id, latest(flow)).line_of
    discarded(k["b"])

    saved = save(client, flow, without=[k["b"]], arrows=[(k["r"], k["c"]), (k["r"], k["d"])])

    assert saved.status_code == 200, saved.text
    after = line_service.lines_of(flow_id, latest(flow)).line_of
    expected = (2, 1) if chosen else (1, 2)
    assert (after[k["c"]], after[k["d"]]) == (before[k["c"]], before[k["d"]]) == expected


@pytest.mark.parametrize("chosen", [None, "b"])
def test_the_card_after_a_deleted_discarded_card_stays_on_its_line(client, flow, admin_user, drawn, discarded, chosen):
    """``b`` goes on with the first line (connected first, or chosen); ``c`` after it stays on that line."""
    order = [("r", "b"), ("r", "s")] if chosen is None else [("r", "s"), ("r", "b")]
    _run_id, k = drawn(order + [("b", "c")])
    flow_id = flow["group_id"]
    if chosen:
        line_service.set_mainline(flow, admin_user["user_id"], k["r"], k[chosen])
    before = line_service.lines_of(flow_id, latest(flow)).line_of
    discarded(k["b"])

    saved = save(client, flow, without=[k["b"]], arrows=[(k["r"], k["c"])])

    assert saved.status_code == 200, saved.text
    after = line_service.lines_of(flow_id, latest(flow)).line_of
    assert (after[k["c"]], after[k["s"]]) == (before[k["c"]], before[k["s"]]) == (1, 2)
