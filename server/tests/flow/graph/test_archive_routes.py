"""Display-only Flow archive: ``GET /flows/{flow_id}/archive`` (state and eligibility), ``POST .../archive`` and
``POST .../restore``. An archived Flow refuses Graph changes until it is restored."""
from flowgate.workspace.document.workflow import process
from flowgate.workspace.project.repository import groups
from testkit import seed
from testkit.seed import documents, flow_graph, tokens


def test_a_new_flow_is_not_archived_and_may_be_archived(client, flow):
    response = client.get(f"/api/v1/flows/{flow['group_id']}/archive")

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["archived"] is False and body["archived_at"] is None
    assert body["eligible"] is True and body["reason"] is None


def test_archive_marks_the_flow_and_names_who_did_it(client, flow, admin_user):
    response = client.post(f"/api/v1/flows/{flow['group_id']}/archive")

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["archived"] is True and body["archived_at"]
    assert body["archived_by"] == admin_user["user_id"]
    assert body["eligible"] is False and body["reason"] == "already_archived"
    assert client.get(f"/api/v1/flows/{flow['group_id']}/archive").json()["archived"] is True


def test_archiving_an_archived_flow_answers_its_state_unchanged(client, flow):
    first = client.post(f"/api/v1/flows/{flow['group_id']}/archive").json()

    again = client.post(f"/api/v1/flows/{flow['group_id']}/archive")

    assert again.status_code == 200
    assert again.json()["archived_at"] == first["archived_at"]


def test_restore_brings_the_flow_back_and_graph_changes_are_allowed_again(client, flow, admin_user):
    client.post(f"/api/v1/flows/{flow['group_id']}/archive")
    refused = client.put(f"/api/v1/flows/{flow['group_id']}/graph/draft",
                         json={"draft_version": 0, "nodes": [], "edges": []})

    response = client.post(f"/api/v1/flows/{flow['group_id']}/restore")
    saved = client.put(f"/api/v1/flows/{flow['group_id']}/graph/draft",
                       json={"draft_version": 0, "nodes": [], "edges": []})

    assert refused.status_code == 409 and refused.json()["error"]["code"] == "flow_archived"
    assert response.status_code == 200, response.json()
    assert response.json()["archived"] is False and response.json()["archived_at"] is None
    assert saved.status_code == 200, saved.json()


def test_restoring_a_flow_that_is_not_archived_changes_nothing(client, flow):
    response = client.post(f"/api/v1/flows/{flow['group_id']}/restore")

    assert response.status_code == 200
    assert response.json()["archived"] is False and response.json()["eligible"] is True


def test_a_flow_whose_run_is_running_cannot_be_archived(client, flow, admin_user, held_ai):
    flow_graph.working_line(flow, admin_user, 1)
    flow_graph.start(flow, admin_user)

    state = client.get(f"/api/v1/flows/{flow['group_id']}/archive").json()
    response = client.post(f"/api/v1/flows/{flow['group_id']}/archive")

    assert state["eligible"] is False and state["reason"] == "work_unfinished"
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "work_unfinished"
    assert client.get(f"/api/v1/flows/{flow['group_id']}/archive").json()["archived"] is False


def test_archive_routes_are_refused_without_credentials(api_client, flow):
    assert api_client().get(f"/api/v1/flows/{flow['group_id']}/archive").status_code == 401
    assert api_client().post(f"/api/v1/flows/{flow['group_id']}/archive").status_code == 401
    assert api_client().post(f"/api/v1/flows/{flow['group_id']}/restore").status_code == 401


def test_archive_routes_are_refused_without_permission(api_client, client, flow, outsider):
    assert api_client(outsider).get(f"/api/v1/flows/{flow['group_id']}/archive").status_code == 403
    assert api_client(outsider).post(f"/api/v1/flows/{flow['group_id']}/archive").status_code == 403
    assert api_client(outsider).post(f"/api/v1/flows/{flow['group_id']}/restore").status_code == 403
    assert client.get(f"/api/v1/flows/{flow['group_id']}/archive").json()["archived"] is False


def test_archive_routes_of_a_missing_flow_are_not_found(client, flow):
    missing = {**flow, "group_id": flow["group_id"] + "x"}

    assert client.get(f"/api/v1/flows/{missing['group_id']}/archive").status_code == 404
    assert client.post(f"/api/v1/flows/{missing['group_id']}/archive").status_code == 404
    assert client.post(f"/api/v1/flows/{missing['group_id']}/restore").status_code == 404


def test_archive_routes_refuse_a_worker_token(api_client, flow, admin_user):
    document = documents.create_document(flow, admin_user)
    token = tokens.issue_worker_token(document, admin_user)["raw_token"]

    response = api_client(token=token).post(f"/api/v1/flows/{flow['group_id']}/archive")

    assert response.status_code == 403

def test_discarding_the_card_that_holds_the_flow_lets_it_archive_and_cancelling_holds_it_again(client, flow, admin_user):
    keys = flow_graph.linear(flow, admin_user, 1)["keys"]
    flow_graph.start(flow, admin_user)
    path = f"/api/v1/flows/{flow['group_id']}"
    held = client.get(f"{path}/archive").json()
    assert held["eligible"] is False and held["reason"] == "work_unfinished", held

    discarded = client.post(f"{path}/nodes/{keys['a']}/discard", json={"reason": "Not needed"})
    freed = client.get(f"{path}/archive").json()
    archived = client.post(f"{path}/archive").json()
    restored = client.post(f"{path}/restore").json()
    cancelled = client.delete(f"{path}/nodes/{keys['a']}/discard")

    assert discarded.status_code == 200, discarded.json()
    assert freed["eligible"] is True and freed["reason"] is None
    assert archived["archived"] is True and restored["archived"] is False
    assert cancelled.status_code == 200, cancelled.json()
    assert client.get(f"{path}/archive").json()["reason"] == "work_unfinished"


def test_archive_and_restore_keep_the_graph_and_the_flow_status(client, flow, admin_user):
    flow_graph.linear(flow, admin_user, 1)
    graph_before = client.get(f"/api/v1/flows/{flow['group_id']}/graph").json()
    status_before = groups.get_by_id(flow["group_id"])["status"]

    client.post(f"/api/v1/flows/{flow['group_id']}/archive")
    client.post(f"/api/v1/flows/{flow['group_id']}/restore")

    graph_after = client.get(f"/api/v1/flows/{flow['group_id']}/graph").json()
    assert graph_after["latest_revision"] == graph_before["latest_revision"]
    assert graph_after["draft"] == graph_before["draft"]
    assert groups.get_by_id(flow["group_id"])["status"] == status_before


def test_the_archive_mark_is_written_once_and_cleared_once(flow, admin_user):
    other = seed.users.create_admin()

    marked = [groups.set_archive(flow["group_id"], True, user["user_id"]) for user in (admin_user, other)]
    archived_by = groups.get_by_id(flow["group_id"])["archived_by"]
    cleared = [groups.set_archive(flow["group_id"], False, admin_user["user_id"]) for _ in range(2)]

    assert [bool(done) for done in marked] == [True, False] and archived_by == admin_user["user_id"]
    assert [bool(done) for done in cleared] == [True, False]


def test_an_archived_flow_leaves_the_flow_tree_until_it_is_restored(client, flow):
    project_id = flow["project_id"]

    def shown(**options):
        return flow["group_id"] in {node["id"] for node in process.get_group_tree(project_id, **options)["nodes"]}

    assert shown()
    client.post(f"/api/v1/flows/{flow['group_id']}/archive")
    hidden, listed = not shown(), shown(include_archived=True)
    client.post(f"/api/v1/flows/{flow['group_id']}/restore")

    assert hidden and listed
    assert shown()
