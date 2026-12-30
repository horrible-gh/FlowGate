"""The card a pull of the upstream branch leaves on the Flow: the two buttons, the Git run and a pull that conflicted."""
import pytest

from flowgate.flow.graph.store import layout_store
from testkit.seed import delivery_gate, flow_graph_work, infra_git, source_cards


@pytest.fixture
def upstream(remote):
    """``upstream(name, text)``: somebody else moves the upstream branch ahead."""
    return lambda name, text: delivery_gate.remote_commit(remote, "main", name, text)


@pytest.fixture
def press(client, worktree_flow):
    """``press(route)``: the user's button; the answer's result."""
    def go(route: str = "worktree/update-from-base") -> dict:
        response = client.post(f"/api/v1/groups/{worktree_flow['group_id']}/git/{route}")
        assert response.status_code == 200, response.text
        return response.json()["result"]

    return go


def test_the_card_of_a_pull_is_drawn_to_the_left_of_the_first_card_of_the_second_line(worktree_flow, admin_user,
                                                                                      upstream, press):
    work = flow_graph_work.begin(worktree_flow, admin_user, ["r a b"])
    at = {work.keys[alias]: spot for alias, spot in {"r": (0, 0), "a": (260, 0), "b": (260, 160)}.items()}
    for alias in "ab":
        work.finish(alias, {})
    for key, (x, y) in at.items():
        layout_store.save_position(work.flow_id, key, x, y, admin_user["user_id"])
    upstream("up.txt", "upstream\n")

    press()

    [card] = source_cards.cards(worktree_flow)
    assert {**at, card["key"]: (0, 160)}.items() <= layout_store.positions(work.flow_id).items()


@pytest.mark.parametrize("route", ["update-from-base", "worktree/update-from-base"])
def test_a_pull_with_a_button_leaves_one_done_card_with_what_it_brought(client, worktree_flow, upstream, press, route):
    before = source_cards.head(worktree_flow["path"])
    upstream("up.txt", "upstream\n")

    assert press(route)["status"] == "updated"

    merged = source_cards.head(worktree_flow["path"])
    [card] = source_cards.line(worktree_flow)
    assert (card["kind"], card["status"]) == ("base_pull", "done") and card["label"].startswith("main ")
    assert source_cards.told(client, worktree_flow, card) == [("merge", merged)]
    assert source_cards.files(client, worktree_flow, card) == {"up.txt"}
    assert source_cards.attempt(worktree_flow, card) == {
        "from": before, "to": merged, "result": merged, "ledger": ("live", merged)}
    assert (worktree_flow["path"] / "up.txt").read_text(encoding="utf-8") == "upstream\n"


def test_each_pull_has_its_own_card_and_one_that_brought_nothing_has_none(client, worktree_flow, admin_user, upstream, press):
    work = flow_graph_work.begin(worktree_flow, admin_user, ["r a b"])

    assert press()["status"] == "no_change"
    assert source_cards.cards(worktree_flow) == []

    upstream("one.txt", "1\n")
    press()
    upstream("two.txt", "2\n")
    press()
    assert press()["status"] == "no_change"

    first, second = source_cards.cards(worktree_flow)
    assert [c["key"] for c in source_cards.line(worktree_flow)] == [
        work.keys["r"], first["key"], second["key"], work.keys["a"], work.keys["b"]]
    assert [source_cards.files(client, worktree_flow, card) for card in (first, second)] == [{"one.txt"}, {"two.txt"}]
    assert [card["status"] for card in source_cards.line(worktree_flow)] == ["done", "done", "done", "open", "pending"]


def test_a_recorded_pull_gets_its_card_also_when_the_server_went_away_right_after_it(client, worktree_flow, admin_user,
                                                                                     upstream, press, worker):
    work = flow_graph_work.begin(worktree_flow, admin_user, ["r a b"])
    upstream("up.txt", "upstream\n")

    with source_cards.pull_not_followed():
        press()
    assert source_cards.cards(worktree_flow) == [] and source_cards.unfinished(worktree_flow) == 1
    work.finish("a", {"person.txt": "person\n"})
    assert work.states()["b"] == "pending"

    source_cards.make_waiting(worktree_flow)

    [card] = source_cards.cards(worktree_flow)
    assert source_cards.files(client, worktree_flow, card) == {"up.txt"}
    assert [c["status"] for c in source_cards.line(worktree_flow)] == ["done", "done", "done", "open"]


def test_a_pull_that_conflicted_gets_its_card_with_the_commit_that_resolved_it(client, worktree_flow, upstream, press):
    folder = worktree_flow["path"]
    source_cards.commit(folder, "shared.txt", "flow\n")
    upstream("shared.txt", "upstream\n")

    conflict = press()

    assert conflict["status"] == "conflict" and source_cards.cards(worktree_flow) == []

    resolved = client.post(f"/api/v1/groups/{worktree_flow['group_id']}/git/merge/{conflict['merge_id']}/resolve",
                           json={"files": [{"path": "shared.txt", "content": "flow\nupstream\n"}], "complete": True})

    assert resolved.status_code == 200 and resolved.json()["result"]["status"] == "updated", resolved.text
    [card] = source_cards.line(worktree_flow)
    assert (card["kind"], card["status"]) == ("base_pull", "done")
    assert source_cards.told(client, worktree_flow, card) == [("conflict_resolution", source_cards.head(folder))]
    assert (folder / "shared.txt").read_text(encoding="utf-8") == "flow\nupstream\n"


def test_building_the_flow_again_on_the_upstream_branch_leaves_no_card(worktree_flow, upstream, press):
    source_cards.commit(worktree_flow["path"], "flow.txt", "flow\n")
    upstream("up.txt", "upstream\n")

    press("worktree/reconstruct")

    assert (worktree_flow["path"] / "up.txt").read_text(encoding="utf-8") == "upstream\n"
    assert source_cards.revision(worktree_flow)["nodes"] == []


def test_the_pull_of_a_git_run_leaves_its_card(client, slot, worker):
    infra_git.edit(slot, "flow.txt", "flow\n")
    infra_git.upstream_change(slot, "up.txt", "upstream\n")

    infra_git.run_job(infra_git.start_run(slot)["jobId"])

    [card] = source_cards.line(slot.group)
    assert (card["kind"], card["status"]) == ("base_pull", "done")
    assert source_cards.files(client, slot.group, card) == {"up.txt"}
    assert (slot.path / "up.txt").read_text(encoding="utf-8") == "upstream\n"
