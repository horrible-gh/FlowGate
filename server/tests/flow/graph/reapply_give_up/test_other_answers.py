"""The conflict of a chat or pull card that is run again after it was taken back: a side picked for the file, a side that
deleted it, and a work card, whose conflict is not given up."""
import pytest

from flowgate.flow.card.merge import auto_resolve
from flowgate.flow.graph.run.execution import workspace
from testkit.seed import flow_graph_rewind as rewinds, flow_graph_work
from testkit.seed.flow_source_again import LATEST, SHARED, rest


@pytest.mark.parametrize("alias", ["chat", "pull"])
def test_the_latest_side_picked_for_the_file_is_what_the_source_holds(again, alias):
    card = again(alias)

    answer = card.pick(card.run(), "latest")

    assert answer.status_code == 200, answer.text
    assert (card.work.states()[alias], card.work.states()["b"]) == ("done", "open")
    assert card.line.texts() == {**rest(alias), SHARED: LATEST}


def test_a_side_that_deleted_the_file_is_refused(again):
    card = again("chat", latest=None)

    answer = card.pick(card.run(), "latest")

    assert (answer.status_code, answer.json()["error"]["code"]) == (422, "pick_unavailable")
    assert card.client.get(card.path).json()["state"] == "needs_choice"


def test_the_conflict_of_a_work_card_is_not_given_up(client, project, flow, admin_user, git_remote):
    folder = rewinds.connected(project, flow, git_remote("main"))
    work = flow_graph_work.begin(flow, admin_user, ["r a b"], mode="step")
    workspace.prepare_attempt(work.attempt("a")["attempt_id"], project_id=project["project_id"], group_id=work.flow_id)
    rewinds.chat_commit(folder, {SHARED: "group\n"})
    work.finish("a", {SHARED: "work\n"})
    path = f"/api/v1/flows/{work.flow_id}/nodes/{work.keys['a']}/merge"
    shown = client.get(path).json()
    assert shown["session"] and "give_up" not in shown["actions"]           # an AI is put on it first
    auto_resolve.stop_by_person(shown["session"]["merge_id"])
    shown = client.get(path).json()
    assert shown["state"] == "needs_choice" and "give_up" not in shown["actions"]

    answer = client.post(f"{path}/actions", json={"action": "give_up", "expected_attempt_id": shown["attempt_id"]})

    assert (answer.status_code, answer.json()["error"]["code"]) == (409, "merge_state_changed")
