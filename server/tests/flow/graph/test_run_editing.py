"""The run's editing lock (``run.editing``): a running or paused run locks its Flow's graph; a stopped run frees it.

F187-2: an idle run takes a Canvas save at once (``graph_service.write_draft`` -> ``confirm.adopt_saved_draft``): the
draft becomes the next revision and the run adopts it, or the save stays a draft when the adoption is refused."""
import json

import pytest

from flowgate.flow.graph.engine import graph_service
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.engine.nodes import confirm as confirm_service
from flowgate.flow.graph.engine.run import service as run_service
from flowgate.flow.graph.model import draft_request
from flowgate.flow.graph.run import revision as run_revision
from flowgate.flow.graph.store import definition_store, run_store
from testkit import seed
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401  (fixtures)
from testkit.seed import flow_graph
from testkit.seed import flow_graph_release as states


@pytest.fixture
def line(flow, admin_user, held_ai):
    return flow_graph.working_line(flow, admin_user, 2)


def extended(line):
    keys = line["keys"]
    nodes = [flow_graph.kept(flow_graph.root("r"), keys["r"]), flow_graph.kept(flow_graph.card("a"), keys["a"]),
             flow_graph.kept(flow_graph.card("b"), keys["b"]), flow_graph.card("c")]
    return nodes, [(keys["r"], keys["a"]), (keys["a"], keys["b"]), (keys["b"], "c")]


def person(alias, user):
    return {"alias": alias, "node_type": "document", "doc_type": "T", "label": f"T {alias}",
            "assignee": flow_graph.human(user)}


def wire(record):
    """A stored draft or revision as the Canvas draft save request carries it (every key and arrow id kept)."""
    nodes = [{"node_key": n["node_key"], "client_key": None, "node_type": n["node_type"], "doc_type": n.get("doc_type"),
              "palette_item_id": n.get("palette_item_id"), "label": n.get("label"),
              "assignee": ({"kind": "human", "user_id": n.get("assignee_user_id")}
                           if n.get("assignee_kind") == "human" else None)} for n in record["nodes"]]
    edges = [{"edge_id": e["edge_id"], "client_key": None, "source": e["source"], "target": e["target"],
              "condition": e.get("condition")} for e in record["edges"]]
    return nodes, edges


def latest_record(flow_id):
    return definition_store.revision(flow_id, definition_store.latest_revision_no(flow_id))


def put_draft(client, flow_id, version, nodes, edges):
    """A person's Canvas save (``PUT .../graph/draft``)."""
    return client.put(f"/api/v1/flows/{flow_id}/graph/draft",
                      json={"draft_version": version, "nodes": nodes, "edges": edges})


def save_as(flow, user, version, nodes, edges):
    """The same save through the draft service, as ``user``."""
    request = draft_request.parse_draft({"draft_version": version, "nodes": nodes, "edges": edges})
    assert not request.errors, request.errors
    return graph_service.save_draft(flow, user["user_id"], request, None)


def new_card(client_key, source=None):
    node = {"client_key": client_key, "node_type": "document", "doc_type": "T", "label": f"T {client_key}"}
    edges = [{"client_key": f"{client_key}_e", "source": source, "target": client_key}] if source else []
    return node, edges


def completed_line(flow, user, *, gate=False):
    """1 -> 2 (-> confirm card g) confirmed and run: 1 and 2 done, the run idle ``completed``. -> (run_id, keys)"""
    seed.documents.create_document(flow, user, type_code="R", title="Requirement")
    nodes = [flow_graph.root("1"), person("2", user)] + ([flow_graph.gate("g")] if gate else [])
    edges = [("1", "2")] + ([("2", "g")] if gate else [])
    keys = flow_graph.confirm(flow, user, nodes, edges)["keys"]
    run_id = flow_graph.start(flow, user)["run_id"]
    states.ran(run_id, (keys["1"], keys["2"]))
    return run_id, keys


def adoption_events(run_id):
    return [json.loads(row["payload_json"]) | {"actor_user_id": row.get("actor_user_id")}
            for row in run_store.events(run_id) if row.get("cause") == "revision_adopted"]


@pytest.mark.parametrize("paused", [False, True])
def test_draft_save_is_refused_while_the_run_holds_the_flow(flow, admin_user, line, paused):
    run = flow_graph.start(flow, admin_user)
    if paused:
        run_service.pause_run(flow, run["run_id"], None, admin_user["user_id"])

    with pytest.raises(GraphApiError) as refused:
        flow_graph.save_draft(flow, admin_user, *extended(line))

    assert (refused.value.status, refused.value.code) == (409, "graph_run_locked")
    assert refused.value.params["run_id"] == run["run_id"]


def test_draft_save_is_taken_once_the_run_is_stopped(flow, admin_user, line):
    run = flow_graph.start(flow, admin_user)
    run_service.stop_run(flow, run["run_id"], None, admin_user["user_id"])

    saved = flow_graph.save_draft(flow, admin_user, *extended(line))

    assert saved["keys"]["c"].startswith("gn_")
    # F187-2: the idle (stopped) run takes the save at once: the draft is the next revision and the run adopted it.
    # The draft stays on that revision with the version the save wrote, holding nothing to confirm.
    latest = definition_store.latest_revision_no(flow["group_id"])
    draft = definition_store.draft(flow["group_id"])
    assert (draft["draft_version"], draft["base_revision_no"]) == (saved["draft_version"], latest)
    assert definition_store.settled_draft(flow["group_id"])
    assert int(run_store.current_run(flow["group_id"])["revision_no"]) == latest


def test_idle_run_leaves_out_a_card_whose_arrows_a_save_removed(flow, admin_user, line):
    """F187-2: a card whose arrows were all removed on an idle run's Canvas is out of the run at once, and the
    designer's ▶ that confirms the draft it saved is answered with the revision the save made."""
    keys = line["keys"]
    run = flow_graph.start(flow, admin_user)
    run_service.stop_run(flow, run["run_id"], None, admin_user["user_id"])
    base = definition_store.latest_revision_no(flow["group_id"])
    nodes = [flow_graph.kept(flow_graph.root("r"), keys["r"]), flow_graph.kept(flow_graph.card("a"), keys["a"]),
             flow_graph.kept(flow_graph.card("b"), keys["b"])]

    saved = flow_graph.save_draft(flow, admin_user, nodes, [(keys["r"], keys["a"])])

    latest = definition_store.latest_revision_no(flow["group_id"])
    assert latest == base + 1
    assert int(run_store.current_run(flow["group_id"])["revision_no"]) == latest
    assert not any(r["node_key"] == keys["b"] and r["status"] == "pending" for r in run_store.node_runs(run["run_id"]))
    confirmed = confirm_service.confirm_revision(flow, admin_user["user_id"], saved["draft_version"], base, None)
    assert confirmed["revision_no"] == latest
    assert definition_store.latest_revision_no(flow["group_id"]) == latest
    assert definition_store.draft(flow["group_id"]) is None              # confirmed: the adopted draft is gone


def test_join_waits_only_for_the_lines_left_once_a_save_cut_a_test_card_off(client, card_flow, admin_user):
    """F187-2 (the user's case): a join takes three lines; the test card t of one line is cut off on the Canvas of
    the idle run (every arrow of it removed) before it started. From that save on the run neither holds t nor waits
    for it: the join goes on with the two lines left."""
    flow_id = card_flow["group_id"]
    gates = ("a", "c", "b", "t")
    nodes = [flow_graph.root("r")] + [flow_graph.gate(alias) for alias in gates] + [flow_graph.join("j")]
    edges = [("r", "a"), ("a", "j"), ("r", "c"), ("c", "j"), ("r", "b"), ("b", "t"), ("t", "j")]
    k = flow_graph.confirm(card_flow, admin_user, nodes, edges)["keys"]
    for alias in gates:
        for field, value in (("auto_approve", False), ("merge_mode", "hold")):
            response = client.patch(f"/api/v1/flows/{flow_id}/nodes/{k[alias]}/settings",
                                    json={"field": field, "value": value})
            assert response.status_code == 200, response.text
    run_id = flow_graph.start(card_flow, admin_user)["run_id"]
    for alias in ("a", "c"):
        decided = client.post(f"/api/v1/runs/{run_id}/nodes/{k[alias]}/gate-decision",
                              json={"decision": "confirm", "request_id": f"confirm-{alias}"})
        assert decided.status_code == 200, decided.text
    if flow_graph.run_row(run_id)["status"] == "idle":
        flow_graph.start(card_flow, admin_user)
    found = flow_graph.node_states(run_id)
    held_back = tuple(found[k[alias]] for alias in ("a", "c", "b", "t", "j"))
    record = latest_record(flow_id)
    cut_nodes, cut_edges = wire(record)
    cut_edges = [e for e in cut_edges if k["t"] not in (e["source"], e["target"])]

    saved = put_draft(client, flow_id, 0, cut_nodes, cut_edges)

    assert held_back == ("done", "done", "open", "pending", "pending")         # j waited for t's line
    assert saved.status_code == 200, saved.text
    assert definition_store.latest_revision_no(flow_id) == record["revision_no"] + 1
    assert int(flow_graph.run_row(run_id)["revision_no"]) == record["revision_no"] + 1
    assert k["t"] not in flow_graph.node_states(run_id)                         # nothing waits for t any more
    assert flow_graph.run_row(run_id)["status"] == "idle"
    flow_graph.start(card_flow, admin_user)
    found = flow_graph.node_states(run_id)
    assert found[k["j"]] != "pending"                                            # a and c were enough
    assert found[k["b"]] == "open" and k["t"] not in found


def test_completed_idle_run_goes_on_with_a_card_a_save_added(client, flow, admin_user):
    """F187-2: a save that adds a card after a completed run is adopted at once, and the run's ``completed`` follows the
    new definition, so the next ▶ opens the added card instead of only acknowledging the command. The adoption's
    event and stored history tell the idle reason the run has after it."""
    flow_id = flow["group_id"]
    run_id, k = completed_line(flow, admin_user)
    nodes, edges = wire(latest_record(flow_id))
    card, arrow = new_card("tmp_c", k["2"])

    saved = put_draft(client, flow_id, 0, nodes + [card], edges + arrow)
    assert saved.status_code == 200, saved.json()
    added = saved.json()["key_map"]["tmp_c"]
    run = run_store.current_run(flow_id)

    assert int(run["revision_no"]) == definition_store.latest_revision_no(flow_id)
    assert run["idle_reason"] != "completed"
    event = adoption_events(run_id)[-1]
    assert event["to_revision_no"] == int(run["revision_no"])
    assert event["idle_reason"] == run["idle_reason"]
    command = client.post(f"/api/v1/flows/{flow_id}/runs", json={"mode": "full"})
    assert command.status_code == 201, command.json()
    assert flow_graph.node_states(run_id)[added] != "pending"


def test_save_made_on_an_older_read_does_not_undo_a_save_the_idle_run_took(client, flow, admin_user):
    """F187-2: two Canvases read the same revision with no draft. The first saves a new card and the idle run takes it;
    the second then saves its older layout (``draft_version`` 0): refused as a draft version conflict, so the card
    stays in the revision and the run. The first Canvas goes on saving the version it was answered."""
    flow_id = flow["group_id"]
    run_id, k = completed_line(flow, admin_user)
    nodes, edges = wire(latest_record(flow_id))
    card, arrow = new_card("tmp_c", k["2"])

    first = put_draft(client, flow_id, 0, nodes + [card], edges + arrow)
    assert first.status_code == 200, first.text
    added, adopted = first.json()["key_map"]["tmp_c"], definition_store.latest_revision_no(flow_id)
    second = put_draft(client, flow_id, 0, nodes, edges)

    assert second.status_code == 409, second.text
    assert second.json()["error"]["code"] == "draft_version_conflict"
    assert second.json()["error"]["params"]["current_draft_version"] == first.json()["draft_version"]
    assert definition_store.latest_revision_no(flow_id) == adopted
    assert added in {n["node_key"] for n in latest_record(flow_id)["nodes"]}
    assert int(run_store.current_run(flow_id)["revision_no"]) == adopted
    assert flow_graph.node_states(run_id)[added] == "pending"
    kept_nodes, kept_edges = wire(definition_store.draft(flow_id))
    more, more_arrow = new_card("tmp_d", added)
    again = put_draft(client, flow_id, first.json()["draft_version"], kept_nodes + [more], kept_edges + more_arrow)
    assert again.status_code == 200, again.text
    assert definition_store.latest_revision_no(flow_id) == adopted + 1
    assert int(run_store.current_run(flow_id)["revision_no"]) == adopted + 1
    confirmed = client.post(f"/api/v1/flows/{flow_id}/graph/revisions",
                            json={"draft_version": again.json()["draft_version"], "base_revision_no": adopted + 1})
    assert confirmed.status_code == 201, confirmed.text
    assert confirmed.json()["revision_no"] == adopted + 1                      # nothing new to confirm
    assert definition_store.latest_revision_no(flow_id) == adopted + 1


def test_adoption_a_save_queued_takes_only_that_save(flow, admin_user, monkeypatch):
    """F187-2: a second person's save commits before the first save's adoption runs. The first adoption takes nothing
    (the draft is no longer the one it saved); the second save's own adoption makes the revision as that person."""
    flow_id = flow["group_id"]
    run_id, k = completed_line(flow, admin_user)
    other = seed.users.create_user()
    queued = []
    monkeypatch.setattr(graph_service, "after_release", queued.append)
    base = definition_store.latest_revision_no(flow_id)
    nodes, edges = wire(latest_record(flow_id))
    card, arrow = new_card("tmp_c", k["2"])
    first = save_as(flow, admin_user, 0, nodes + [card], edges + arrow)
    drafted_nodes, drafted_edges = wire(definition_store.draft(flow_id))
    more, more_arrow = new_card("tmp_d", first["key_map"]["tmp_c"])
    second = save_as(flow, other, first["draft_version"], drafted_nodes + [more], drafted_edges + more_arrow)

    assert len(queued) == 2
    queued[0]()
    assert definition_store.latest_revision_no(flow_id) == base
    assert definition_store.draft(flow_id)["draft_version"] == second["draft_version"]
    assert adoption_events(run_id) == []
    queued[1]()
    rev = definition_store.revision(flow_id, base + 1)
    assert definition_store.latest_revision_no(flow_id) == base + 1
    assert (rev["confirmed_by"], rev["source_draft_version"]) == (other["user_id"], second["draft_version"])
    assert int(run_store.current_run(flow_id)["revision_no"]) == base + 1
    assert [event["actor_user_id"] for event in adoption_events(run_id)] == [other["user_id"]]


@pytest.mark.parametrize("case", ["structure", "adoption_refused", "releases"])
def test_save_whose_adoption_is_refused_stays_a_draft(client, flow, admin_user, monkeypatch, case):
    """F187-2: the real save path of an idle run's Canvas with an adoption refused — a structure issue
    (``check_draft``: a second run start), a refusal of ``check_draft_adoption`` (a rejected confirm card), or cards
    the adoption would put back to pending (``releases``) — answers the save, keeps the draft as saved and leaves the
    run's revision, idle reason and card states as they were."""
    flow_id = flow["group_id"]
    run_id, k = completed_line(flow, admin_user, gate=True)
    if case == "adoption_refused":
        states.set_status(run_id, k["g"], "rejected")
    if case == "releases":
        monkeypatch.setattr(run_revision, "draft_adoption_releases", lambda group: frozenset({k["2"]}))
    base = definition_store.latest_revision_no(flow_id)
    before = (flow_graph.run_row(run_id)["idle_reason"], flow_graph.node_states(run_id))
    nodes, edges = wire(latest_record(flow_id))
    card, arrow = new_card("tmp_c")                                              # a card on no line
    added_nodes, added_edges = [card], arrow
    if case == "structure":
        added_nodes = [card, {"client_key": "tmp_x", "node_type": "document", "doc_type": "B", "label": "Bug x"}]
        added_edges = [{"client_key": "tmp_x_e", "source": "tmp_x", "target": "tmp_c"}]

    saved = put_draft(client, flow_id, 0, nodes + added_nodes, edges + added_edges)

    assert saved.status_code == 200, saved.text
    draft = definition_store.draft(flow_id)
    assert (draft["draft_version"], draft["base_revision_no"]) == (saved.json()["draft_version"], base)
    assert saved.json()["key_map"]["tmp_c"] in {n["node_key"] for n in draft["nodes"]}
    assert not definition_store.settled_draft(flow_id, draft)
    assert definition_store.latest_revision_no(flow_id) == base
    assert int(flow_graph.run_row(run_id)["revision_no"]) == base
    assert (flow_graph.run_row(run_id)["idle_reason"], flow_graph.node_states(run_id)) == before
    assert adoption_events(run_id) == []
