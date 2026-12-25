"""A started card nothing works on goes back to pending instead of blocking the Flow (``run.release``).

- Cancelling a discard puts that card back to pending with its attempt invalidated, and the unfinished cards below it
  too; a done card below it stays done; a card something still works on keeps its state.
- The run (assessment, draft confirmation, run command): a definition refused only for such a card
  (``graph_anchor_closed`` / ``graph_node_protected``) is taken, the card goes back to pending and the run goes on.
  The assessment never writes. A done card refuses as before, and so does the Canvas draft save.
"""
import pytest

from flowgate.flow.card.settings import repository as card_settings
from flowgate.flow.graph.run import discard, editing, release
from flowgate.flow.graph.store import definition_store, run_store
from testkit import seed
from testkit.seed import flow_graph
from testkit.seed import flow_graph_release as states


def person_card(alias, user):
    return {"alias": alias, "node_type": "document", "doc_type": "T", "label": f"T {alias}",
            "assignee": flow_graph.human(user)}


@pytest.fixture(autouse=True)
def drafts_kept(keep_saved_draft):
    """An idle run takes a Canvas save at once (``graph_service._adopt_when_idle``). These cases are about a
    draft left as saved — one whose adoption was refused at save time, or saved before the run went idle — and what
    its confirmation and the run command do with it, so here the save keeps its draft."""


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


def save_card_after(client, flow, source):
    """A person's Canvas save: the current draft (else the latest revision) plus a new card after ``source``."""
    flow_id = flow["group_id"]
    draft = definition_store.draft(flow_id)
    nodes, edges = wire(draft or definition_store.revision(flow_id, definition_store.latest_revision_no(flow_id)))
    body = {"draft_version": draft["draft_version"] if draft else 0,
            "nodes": nodes + [{"client_key": "tmp_new", "node_type": "document", "doc_type": "T", "label": "T"}],
            "edges": edges + [{"client_key": "tmp_en", "source": source, "target": "tmp_new"}]}
    return client.put(f"/api/v1/flows/{flow_id}/graph/draft", json=body)


def discard_path(flow, key):
    return f"/api/v1/flows/{flow['group_id']}/nodes/{key}/discard"


def adoption(client, flow):
    response = client.get(f"/api/v1/flows/{flow['group_id']}/runs/revision-adoption")
    assert response.status_code == 200, response.text
    return response.json()


def confirm_draft(client, flow):
    draft = definition_store.draft(flow["group_id"])
    return client.post(f"/api/v1/flows/{flow['group_id']}/graph/revisions",
                       json={"draft_version": draft["draft_version"], "base_revision_no": 1})


def refused(response, status, code):
    assert response.status_code == status, response.text
    error = response.json()["error"]
    assert error["code"] == code, response.text
    return error


# ── cancelling a discard ──

@pytest.mark.parametrize("status", ["open", "review"])
def test_cancelled_discard_puts_the_card_back_to_pending_and_it_closes_nothing(client, flow, three, status):
    run_id, k = three
    attempt_id = states.started(run_id, k[3], status)

    discarded = client.post(discard_path(flow, k[3]), json={"reason": "Not needed"})
    left = flow_graph.node_states(run_id)[k[3]]
    cancelled = client.delete(discard_path(flow, k[3]))

    assert discarded.status_code == 200 and discarded.json()["discarded"] is True, discarded.text
    assert left == status
    assert cancelled.status_code == 200, cancelled.text
    assert (cancelled.json()["changed"], cancelled.json()["discarded"]) == (True, False)
    assert flow_graph.node_states(run_id)[k[3]] == "pending"
    assert states.attempt(attempt_id) == ("invalidated", release.REASON_DISCARD)
    # Nothing is closed by it any more: 2 takes a new card, and 3 takes its input from another card.
    saved = save_card_after(client, flow, k[2])
    assert saved.status_code == 200, saved.text
    draft = definition_store.draft(flow["group_id"])
    new = next(e["target"] for e in draft["edges"] if e["source"] == k[2] and e["target"] != k[3])
    moved = [e for e in draft["edges"] if e["target"] != k[3]] + [
        {"edge_id": "ge_moved", "source": new, "target": k[3], "condition": None}]
    editing.protect_definition(flow["group_id"], draft["nodes"], moved)


@pytest.mark.parametrize("below,after", [("open", "pending"), ("review", "pending"), ("done", "done")])
def test_cancelled_discard_puts_back_the_unfinished_cards_below_and_leaves_a_done_one(client, flow, admin_user, three,
                                                                                      below, after):
    run_id, k = three
    above = states.started(run_id, k[2], "open")
    card_settings.put(flow["group_id"], k[2], discard.FIELD, True, admin_user["user_id"])   # 3 started meanwhile
    lower = None
    if below == "done":
        states.set_status(run_id, k[3], "done")
    else:
        lower = states.started(run_id, k[3], below)

    response = client.delete(discard_path(flow, k[2]))

    assert response.status_code == 200, response.text
    found = flow_graph.node_states(run_id)
    assert (found[k[1]], found[k[2]], found[k[3]]) == ("done", "pending", after)
    assert states.attempt(above) == ("invalidated", release.REASON_DISCARD)
    if lower is not None:
        assert states.attempt(lower) == ("invalidated", release.REASON_DISCARD)


def test_cancelled_discard_leaves_a_card_whose_result_is_being_merged(client, flow, admin_user, three):
    run_id, k = three
    attempt_id = states.started(run_id, k[3], "open")
    card_settings.put(flow["group_id"], k[3], discard.FIELD, True, admin_user["user_id"])
    states.merging(attempt_id)

    response = client.delete(discard_path(flow, k[3]))

    assert response.status_code == 200 and response.json()["discarded"] is False, response.text
    assert flow_graph.node_states(run_id)[k[3]] == "open"
    assert states.attempt(attempt_id) == ("active", None)


def test_cancelled_discard_of_a_running_flow_starts_the_ai_of_the_card_it_opens_again(client, flow, admin_user,
                                                                                      ai_starts):
    flow_graph.assign_ai_roles(admin_user, seed.providers.register_provider())
    seed.documents.create_document(flow, admin_user, type_code="R", title="Requirement")
    cards = [{"alias": alias, "node_type": "document", "doc_type": "T", "label": f"T {alias}"} for alias in ("a", "b")]
    k = flow_graph.confirm(flow, admin_user, [flow_graph.root("r"), *cards], [("r", "a"), ("r", "b")])["keys"]
    run_id = flow_graph.start(flow, admin_user)["run_id"]                 # both at work, so the run goes on without a
    assert client.post(discard_path(flow, k["a"])).status_code == 200
    before = ai_starts.node_keys.count(k["a"])

    response = client.delete(discard_path(flow, k["a"]))

    assert response.status_code == 200, response.text
    assert flow_graph.node_states(run_id)[k["a"]] == "open"
    assert ai_starts.node_keys.count(k["a"]) > before


def test_only_a_started_card_nothing_works_on_is_releasable(flow, three):
    run_id, k = three
    flow_id = flow["group_id"]
    assert release.releasable(flow_id, run_store.run_by_id(run_id)) == frozenset()     # done / pending cards only
    attempt_id = states.started(run_id, k[3], "open")
    run = run_store.run_by_id(run_id)

    assert release.releasable(flow_id, run) == frozenset({k[3]})
    assert release.releasable(flow_id, {**run, "status": "running"}) == frozenset()
    assert release.releasable(flow_id, {**run, "status": "running"}, run_statuses=release.UNLOCKED) == frozenset({k[3]})
    assert release.downstream(flow_id, run, k[1]) == {k[2], k[3]}
    assert release.downstream(flow_id, run, k[3]) == set()
    states.merging(attempt_id)
    assert release.releasable(flow_id, run) == frozenset()                              # its result is being merged


# ── the run ──

@pytest.mark.parametrize("status", ["open", "review"])
def test_confirmation_puts_a_started_card_back_instead_of_refusing(client, flow, three, status):
    """A card drawn after 2 while 3 waited, then 3 looks started with nobody working on it."""
    run_id, k = three
    saved = save_card_after(client, flow, k[2])
    attempt_id = states.started(run_id, k[3], status)

    assessed = adoption(client, flow)
    unchanged = (flow_graph.node_states(run_id)[k[3]], states.attempt(attempt_id))
    confirmed = confirm_draft(client, flow)
    put_back = (flow_graph.node_states(run_id)[k[3]], states.attempt(attempt_id))
    started = client.post(f"/api/v1/flows/{flow['group_id']}/runs", json={"mode": "full"})

    assert saved.status_code == 200, saved.text
    assert (assessed["adoptable"], assessed["target"]) == (True, "draft")
    assert unchanged == (status, ("active", None))                                     # the assessment never writes
    assert confirmed.status_code == 201, confirmed.text
    assert put_back == ("pending", ("invalidated", release.REASON_DEFINITION))
    assert started.status_code == 201, started.text
    assert started.json()["run"]["revision_no"] == 2


def test_run_command_puts_back_a_card_started_after_the_revision_was_confirmed(client, flow, three):
    run_id, k = three
    assert save_card_after(client, flow, k[2]).status_code == 200
    assert confirm_draft(client, flow).status_code == 201                              # 3 still waits
    waiting = flow_graph.node_states(run_id)[k[3]]
    attempt_id = states.started(run_id, k[3], "open")

    assessed = adoption(client, flow)
    unchanged = states.attempt(attempt_id)
    started = client.post(f"/api/v1/flows/{flow['group_id']}/runs", json={"mode": "full"})

    assert waiting == "pending"
    assert (assessed["adoptable"], assessed["target"]) == (True, "revision")
    assert unchanged == ("active", None)                                               # the assessment never writes
    assert started.status_code == 201, started.text
    assert started.json()["run"]["revision_no"] == 2
    assert states.attempt(attempt_id) == ("invalidated", release.REASON_DEFINITION)


def test_done_card_still_refuses_the_run(client, flow, three):
    run_id, k = three
    assert save_card_after(client, flow, k[2]).status_code == 200
    states.set_status(run_id, k[3], "done")

    assessed = adoption(client, flow)
    confirmed = confirm_draft(client, flow)

    assert (assessed["adoptable"], assessed["error"]["code"]) == (False, "graph_anchor_closed")
    refused(confirmed, 409, "graph_anchor_closed")
    assert flow_graph.node_states(run_id)[k[3]] == "done"


def test_draft_save_still_refuses_a_started_card(client, flow, three):
    """Only the run puts a card back; the Canvas save keeps its rule (a save is not a run command)."""
    run_id, k = three
    states.started(run_id, k[3], "open")

    error = refused(save_card_after(client, flow, k[2]), 409, "graph_anchor_closed")

    assert error["params"]["blocked"][0]["started_next_node_keys"] == [k[3]]
    assert flow_graph.node_states(run_id)[k[3]] == "open"
