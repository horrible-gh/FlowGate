"""``POST /flows/{flow_id}/graph/draft/move``: cards go into a subflow or come out of it in one save. The rules of the
arrows are in ``test_subflow_moves``; here are the save, the places, the lines and the refusals."""
import pytest

from flowgate.flow.card.identity import card_numbers
from flowgate.flow.graph.store import definition_store, layout_store, line_store
from testkit import seed
from testkit.seed import flow_graph
from testkit.seed import flow_graph_release as states


def move(client, flow, cards, subflow, version=None, **more):
    if version is None:
        version = (definition_store.draft(flow["group_id"]) or {"draft_version": 0})["draft_version"]
    return client.post(f"/api/v1/flows/{flow['group_id']}/graph/draft/move",
                       json={"draft_version": version, "cards": cards, "subflow": subflow, **more})


def moved(client, flow, keys, names, into=True):
    response = move(client, flow, [keys[name] for name in names.split()], keys["s"] if into else None)
    assert response.status_code == 200, response.json()
    return response.json()


def refusal(response, status):
    assert response.status_code == status, response.json()
    error = response.json()["error"]
    assert error["message"]
    return error["code"], error["params"]


def places(client, flow, keys):
    """``{node_key: (x, y)}`` of both canvases as a person sees them."""
    out = {}
    for params in ({}, {"subflow": keys["s"]}):
        response = client.get(f"/api/v1/flows/{flow['group_id']}/canvas", params={"view": "draft", **params})
        assert response.status_code == 200, response.json()
        out |= {n["node_key"]: (n["position"]["x"], n["position"]["y"]) for n in response.json()["nodes"]}
    return out


def ran(flow, user, keys, **statuses):
    """The confirmed Flow with an idle run in which the named cards have these statuses."""
    flow_graph.confirm_stored(flow, user)
    run_id = flow_graph.start(flow, user)["run_id"]
    states.ran(run_id, [])
    for name, status in statuses.items():
        write = states.set_status if flow_graph.node_row(run_id, keys[name]) else states.left_over
        write(run_id, keys[name], status)
    return run_id


ONE, TWO = ["start a end"], ["start a end", "start c end"]


@pytest.mark.parametrize("main, inside, main_after, inside_after, joins", [
    (["r s x b"], ONE, "r>s s>b", "start>a a>x x>end", 0),
    (["r s x b"], TWO, "r>s s>b", "start>a start>c a>join c>join join>x x>end", 1),
    (["r x s b"], ONE, "r>s s>b", "start>x x>a a>end", 0),
    (["r x b s"], ONE, "r>b b>s", "start>a a>end start>x x>end", 0),
    (["r s b", "x"], [], "r>s s>b", "start>x x>end", 0),
    (["r s b", "x"], ONE, "r>s s>b", "start>a a>end x", 0),
    (["r x b", "s"], [], "r>s s>b", "start>x x>end", 0),
], ids=["right after", "right after two ends", "right before", "linked elsewhere", "no arrow, empty subflow",
        "no arrow, other cards", "subflow without an arrow"])
def test_a_card_goes_into_a_subflow(client, flow, admin_user, main, inside, main_after, inside_after, joins):
    keys = flow_graph.drawn(flow, admin_user, main, inside)

    body = moved(client, flow, keys, "x")

    assert flow_graph.chart(flow, keys) == (set(main_after.split()), set(inside_after.split()))
    assert (body["subflow"], body["moved"], len(body["joins"])) == (keys["s"], [keys["x"]], joins)
    draft = definition_store.draft(flow["group_id"])
    assert body["draft_version"] == draft["draft_version"]
    stored = {edge["edge_id"] for edge in draft["edges"]}
    assert {edge["edge_id"] for edge in body["added_edges"]} <= stored and not set(body["removed_edge_ids"]) & stored


@pytest.mark.parametrize("cards, main_after, inside_after", [
    ("x", "r>x x>s s>b", "start>y y>end z"), ("y", "r>s s>y y>b", "start>x x>end z"),
    ("z", "r>s s>b z", "start>x x>y y>end"), ("x y", "r>x x>y y>s s>b", "start>end z")],
    ids=["the first card", "a later card", "no arrow", "every linked card"])
def test_cards_come_out_of_a_subflow(client, flow, admin_user, cards, main_after, inside_after):
    keys = flow_graph.drawn(flow, admin_user, ["r s b"], ["start x y end", "z"])

    body = moved(client, flow, keys, cards, into=False)

    assert flow_graph.chart(flow, keys) == (set(main_after.split()), set(inside_after.split()))
    assert body["subflow"] is None


def test_cards_moved_together_keep_their_arrows_and_what_hangs_on_them(client, flow, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s x y b"], ONE)
    flow_id = flow["group_id"]
    numbers = card_numbers.numbers(flow_id)
    between = [e for e in definition_store.draft(flow_id)["edges"] if e["source"] == keys["x"]]
    cards = {n["node_key"]: n["label"] for n in definition_store.draft(flow_id)["nodes"]}

    moved(client, flow, keys, "y x")

    draft = definition_store.draft(flow_id)
    assert flow_graph.chart(flow, keys)[1] == {"start>a", "a>x", "x>y", "y>end"}
    assert [e for e in draft["edges"] if e["source"] == keys["x"]] == between
    assert {n["node_key"]: n["label"] for n in draft["nodes"]} == cards
    assert card_numbers.numbers(flow_id) == numbers


@pytest.mark.parametrize("main, inside, cards, into", [
    (["r s x y b", "r q", "z"], [*TWO, "d"], "x y", True), (["r x b", "s", "z"], [], "x", True),
    (["r s b", "r q", "z"], ["start x y end", "d"], "x", False), (["r s b"], ["start x y end"], "x y", False)],
    ids=["into a subflow", "into an empty subflow", "out of a subflow", "everything out"])
def test_only_the_moved_cards_change_their_place(client, flow, admin_user, main, inside, cards, into):
    seed.documents.create_document(flow, admin_user, title="Beside the cards")
    keys = flow_graph.drawn(flow, admin_user, main, inside)
    before = places(client, flow, keys)

    body = moved(client, flow, keys, cards, into)

    after = places(client, flow, keys)
    told = {at["node_key"]: (at["x"], at["y"]) for at in body["positions"]}
    assert set(told) == {keys[name] for name in cards.split()} | set(body["joins"])
    assert {key: at for key, at in after.items() if key not in told} == {
        key: at for key, at in before.items() if key not in told}
    assert {key: after[key] for key in told} == told
    record = definition_store.draft(flow["group_id"])
    canvas_of = {n["node_key"]: n.get("subflow_key") for n in record["nodes"]}
    for key, (x, y) in told.items():
        assert not [other for other, at in after.items() if other != key and canvas_of.get(other) == canvas_of[key]
                    and abs(at[0] - x) < 200 and abs(at[1] - y) < 100]


def test_a_branch_keeps_its_lines_when_its_first_card_goes_in(client, flow, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r x b", "r c", "s"])

    moved(client, flow, keys, "x")

    order = line_store.edge_order(flow["group_id"])
    leaving = sorted((e for e in definition_store.draft(flow["group_id"])["edges"] if e["source"] == keys["r"]),
                     key=lambda e: order[e["edge_id"]])
    assert [e["target"] for e in leaving] == [keys["s"], keys["c"]]


def test_a_branch_keeps_the_chosen_line_when_its_card_goes_in(client, flow, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r c", "r x b", "s"])
    line_store.set_mainline(flow["group_id"], keys["r"], keys["x"], admin_user["user_id"])

    moved(client, flow, keys, "x")

    assert line_store.mainlines(flow["group_id"])[keys["r"]] == keys["s"]


def test_an_idle_run_takes_the_move_at_once(client, flow, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s x b"], ONE)
    run_id = ran(flow, admin_user, keys, r="done")
    revision = definition_store.latest_revision_no(flow["group_id"])

    moved(client, flow, keys, "x")

    assert definition_store.latest_revision_no(flow["group_id"]) == revision + 1
    assert int(flow_graph.run_row(run_id)["revision_no"]) == revision + 1
    assert flow_graph.chart(flow, keys)[1] == {"start>a", "a>x", "x>end"}


def assert_unchanged(client, flow, cards, subflow, status):
    flow_id = flow["group_id"]
    before = (definition_store.draft(flow_id), layout_store.positions(flow_id))
    code, params = refusal(move(client, flow, cards, subflow), status)
    assert (definition_store.draft(flow_id), layout_store.positions(flow_id)) == before
    return code, params


@pytest.mark.parametrize("statuses, reason, named, cards, into", [
    ({"x": "done"}, "card_started", "x", "x", True), ({"x": "rejected"}, "card_started", "x", "x", True),
    ({"a": "done"}, "card_started", "a", "a", False), ({"a": "open"}, "subflow_running", "a", "y", True),
    ({"a": "review"}, "subflow_running", "a", "d", False), ({"end": "open"}, "subflow_running", "end", "y", True),
    ({"end": "open"}, "subflow_running", "end", "d", False), ({"x": "open"}, "next_card_started", "x", "y", True),
    ({"x": "done"}, "next_card_started", "x", "a", False)],
    ids=["a done card", "a rejected card", "a done card inside", "into a running subflow", "out of a running subflow",
         "into a subflow that joins its lines", "out of a subflow that joins its lines", "the next card is open",
         "the next card is done"])
def test_what_has_started_is_not_moved(client, flow, admin_user, statuses, reason, named, cards, into):
    keys = flow_graph.drawn(flow, admin_user, ["r s x b", "y"], ["start a end", "d"])
    ran(flow, admin_user, keys, r="done", **statuses)

    code, params = assert_unchanged(client, flow, [keys[cards]], keys["s"] if into else None, 409)

    assert (code, params["reason"], params["node_keys"], params["subflow_key"]) == (
        "subflow_card_started", reason, [keys[named]], keys["s"])


def test_a_started_card_inside_the_next_subflow_counts_as_the_next_card(client, flow, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s s2", "y"], ONE)
    keys["start2"] = next(n["node_key"] for n in definition_store.draft(flow["group_id"])["nodes"]
                          if n.get("subflow_key") == keys["s2"] and n["node_type"] == "subflow_start")
    ran(flow, admin_user, keys, r="done", start2="done")

    code, params = assert_unchanged(client, flow, [keys["y"]], keys["s"], 409)

    assert (code, params["reason"], params["node_keys"]) == ("subflow_card_started", "next_card_started", [keys["s2"]])


@pytest.mark.parametrize("status", ["running", "paused", "stopping"])
def test_a_flow_that_runs_takes_no_move(client, flow, admin_user, status):
    keys = flow_graph.drawn(flow, admin_user, ["r s b", "x"])
    states.held(ran(flow, admin_user, keys), status)

    code, _params = assert_unchanged(client, flow, [keys["x"]], keys["s"], 409)

    assert code == "graph_run_locked"


@pytest.mark.parametrize("card, into, code", [
    ("s2", True, "subflow_nested"), ("r", True, "subflow_card_fixed"), ("u", True, "subflow_card_fixed"),
    ("start", False, "subflow_card_fixed"),
    ("end", False, "subflow_card_fixed"), ("a", True, "invalid_request"), ("x", False, "invalid_request")])
def test_a_card_that_never_moves_is_refused(client, flow, admin_user, card, into, code):
    keys = flow_graph.drawn(flow, admin_user, ["r s x", "s2", "u"], ONE)

    assert assert_unchanged(client, flow, [keys[card]], keys["s"] if into else None, 422)[0] == code


def test_an_unknown_card_or_subflow_is_not_found(client, flow, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s x"])

    assert assert_unchanged(client, flow, ["gn_nowhere"], keys["s"], 404)[0] == "node_not_found"
    assert assert_unchanged(client, flow, [keys["x"]], keys["r"], 404)[0] == "subflow_not_found"


def test_a_move_in_an_unknown_flow_is_not_found(client, flow):
    response = client.post(f"/api/v1/flows/{flow['group_id']}x/graph/draft/move",
                           json={"draft_version": 1, "cards": ["gn_any"], "subflow": None})

    assert response.status_code == 404


def test_a_move_of_an_older_draft_is_refused(client, flow, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s x"])

    code, params = refusal(move(client, flow, [keys["x"]], keys["s"], version=0), 409)

    assert code == "draft_version_conflict" and params["current_draft_version"] == 1


@pytest.mark.parametrize("body, field", [
    ([], "body"), ({"cards": ["a"], "subflow": None}, "draft_version"),
    ({"draft_version": 1, "cards": [], "subflow": None}, "cards"),
    ({"draft_version": 1, "cards": ["a", "a"], "subflow": None}, "cards[1]"),
    ({"draft_version": 1, "cards": ["a", 3], "subflow": None}, "cards[1]"),
    ({"draft_version": 1, "cards": ["a"]}, "subflow"),
    ({"draft_version": 1, "cards": ["a"], "subflow": None, "canvas": "main"}, "canvas")])
def test_a_malformed_move_is_refused(client, flow, body, field):
    response = client.post(f"/api/v1/flows/{flow['group_id']}/graph/draft/move", json=body)

    code, params = refusal(response, 422)

    assert code == "invalid_request" and [error["field"] for error in params["errors"]] == [field]


def test_only_a_person_who_may_change_the_flow_moves_cards(api_client, flow, admin_user, outsider):
    keys = flow_graph.drawn(flow, admin_user, ["r s x"])
    document = seed.documents.create_document(flow, admin_user)
    worker = api_client(token=seed.tokens.issue_worker_token(document, admin_user)["raw_token"])

    as_worker, *others = (move(caller, flow, [keys["x"]], keys["s"])
                          for caller in (worker, api_client(outsider), api_client()))

    assert refusal(as_worker, 403)[0] == "token_kind_not_allowed"
    assert [response.status_code for response in others] == [403, 401]
    assert flow_graph.chart(flow, keys)[0] == {"r>s", "s>x"}
