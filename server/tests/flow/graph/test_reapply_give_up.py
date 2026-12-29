"""The conflict of a chat or pull card that is run again after it was taken back can be given up: the source and the card
are as before the run, nothing starts by itself, and the next command tries anew."""
import pytest

from flowgate.flow.card.merge import auto_resolve
from flowgate.flow.graph.run.execution import workspace
from flowgate.flow.graph.run.result import merge as result_merge
from testkit.seed import flow_graph, flow_graph_rewind as rewinds, flow_graph_work, flow_source_again
from testkit.seed.flow_source_again import A, CHAT, LATEST, SHARED, THREE, TWO


@pytest.fixture
def again(client, project, flow, admin_user, git_remote):
    """``again("chat")`` / ``again("pull")``: the card taken back, its work does not fit any more."""
    def make(alias, **latest) -> flow_source_again.Again:
        return flow_source_again.begin(client, project, flow, admin_user, git_remote, alias, **latest)

    return make


def stands_still(card) -> None:
    """The card waits as after its rewind and nothing asks for it, not even the start of the server."""
    for _ in range(2):
        assert (card.work.states()[card.alias], card.work.states()["b"]) == ("pending", "pending")
        assert flow_graph.run_row(card.work.run_id)["status"] == "idle"
        assert card.client.get(card.path).json()["state"] == "hidden"
        result_merge.recover()


def rest(alias: str) -> dict:
    """What the source holds beside the shared file once the card's work is in it."""
    return {**A, **TWO, **THREE} if alias == "chat" else {"one.txt": "one\n"}


@pytest.mark.parametrize("alias", ["chat", "pull"])
def test_a_conflict_given_up_leaves_the_source_and_the_card_as_before(again, alias):
    """In the card's window, then by the abort of another screen; the next command tries anew, and the picked side of
    the card is what the source then holds."""
    card = again(alias)
    before = card.source()

    for where in ("window", "elsewhere"):
        shown = card.run()
        answer = card.press(shown, "give_up") if where == "window" else card.abort(shown)
        assert answer.status_code == 200, answer.text
        stands_still(card)
        assert card.source() == before, where

    answer = card.pick(card.run(), "card")

    assert answer.status_code == 200, answer.text
    assert (card.work.states()[alias], card.work.states()["b"]) == ("done", "open")
    assert card.line.texts() == {**rest(alias), SHARED: CHAT}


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
