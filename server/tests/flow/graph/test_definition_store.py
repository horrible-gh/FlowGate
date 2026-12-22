"""``store.definition_store``: the conditional writes that keep one draft version and one revision number per Flow when
saves and confirmations race (the first save's insert-if-absent, the version-conditional bump, the base-revision check
of a confirmation in the Flow guard)."""
from concurrent.futures import ThreadPoolExecutor

from flowgate.flow.graph.store import definition_store
from testkit.seed import flow_graph


def wire_draft(version, label):
    return {"draft_version": version,
            "nodes": [{"client_key": "tmp_r", "node_type": "document", "doc_type": "R", "label": "Requirement"},
                      {"client_key": "tmp_a", "node_type": "custom", "label": label}],
            "edges": [{"client_key": "tmp_e1", "source": "tmp_r", "target": "tmp_a"}]}


def test_the_first_draft_row_is_created_once(flow, admin_user):
    created = [definition_store.create_draft(flow["group_id"], None, admin_user["user_id"]) for _ in range(2)]

    assert created == [1, 0]
    assert definition_store.draft(flow["group_id"])["draft_version"] == 1


def test_a_bump_from_a_version_already_bumped_changes_nothing(flow, admin_user):
    definition_store.create_draft(flow["group_id"], None, admin_user["user_id"])

    first = definition_store.bump_draft(flow["group_id"], 1, admin_user["user_id"])
    stale = definition_store.bump_draft(flow["group_id"], 1, admin_user["user_id"])

    assert (first, stale) == (1, 0)
    assert definition_store.draft(flow["group_id"])["draft_version"] == 2


def test_two_saves_of_the_same_version_at_once_keep_one(client, flow):
    path = f"/api/v1/flows/{flow['group_id']}/graph/draft"
    assert client.put(path, json=wire_draft(0, "Start")).status_code == 200

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda label: client.put(path, json=wire_draft(1, label)), ["Left", "Right"]))

    codes = sorted(response.status_code for response in responses)
    assert codes == [200, 409], [response.json() for response in responses]
    loser = next(response for response in responses if response.status_code == 409)
    winner = next(response for response in responses if response.status_code == 200)
    assert loser.json()["error"]["code"] == "draft_version_conflict"
    draft = definition_store.draft(flow["group_id"])
    assert draft["draft_version"] == winner.json()["draft_version"] == 2
    labels = {node["label"] for node in draft["nodes"]}
    assert len(labels & {"Left", "Right"}) == 1


def test_the_same_confirmation_sent_twice_at_once_makes_one_revision(client, flow, admin_user):
    """The same user sends the same request twice. Not a conflict: a draft save of an idle run may confirm the draft
    itself while the run button's confirmation of that draft is on its way, so the later one gets the same revision."""
    draft = flow_graph.save_draft(flow, admin_user, [flow_graph.root("r"), flow_graph.card("a")], [("r", "a")])
    path = f"/api/v1/flows/{flow['group_id']}/graph/revisions"
    body = {"draft_version": draft["draft_version"], "base_revision_no": None}

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: client.post(path, json=body), range(2)))

    answers = [response.json() for response in responses]
    assert [response.status_code for response in responses] == [201, 201], answers
    for answer in answers:
        assert (answer["flow_id"], answer["revision_no"]) == (flow["group_id"], 1)
        assert (answer["ownership"]["state"], answer["ownership"]["graph_revision_no"]) == ("graph", 1)
        assert answer["confirmed_by"] == admin_user["user_id"]
    first, second = (answer["root_binding"] for answer in answers)
    assert (first["node_key"], first["doc_id"]) == (second["node_key"], second["doc_id"])
    assert first["node_key"] == draft["keys"]["r"]
    assert definition_store.latest_revision_no(flow["group_id"]) == 1
    assert definition_store.revision(flow["group_id"], 2) is None
