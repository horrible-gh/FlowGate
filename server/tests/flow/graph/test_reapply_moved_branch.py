"""A commit somebody else made while the conflict of a chat or pull card was open: no screen gives the card up over it,
each refuses with nothing changed, and only a Stop closes the conflict, with that commit kept."""
import pytest

from testkit import git
from testkit.seed import flow_graph_rewind as rewinds, flow_source_again

IN_FLIGHT = {"chat": "REVERT_HEAD", "pull": "MERGE_HEAD"}


@pytest.fixture
def moved(client, project, flow, admin_user, git_remote):
    """``moved(alias)``: the card in its conflict, what its window shows and the commit made since."""
    def make(alias) -> tuple:
        card = flow_source_again.begin(client, project, flow, admin_user, git_remote, alias)
        shown, folder = card.run(), card.line.folder
        onto = git.run(["commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "somebody else"], folder)
        git.run(["update-ref", "HEAD", onto], folder)
        return card, shown, onto

    return make


def everything(card) -> dict:
    """The branch, the conflict on disk, the window with its session (without the time of the answer), and the cards."""
    folder = card.line.folder
    window = {name: value for name, value in card.client.get(card.path).json().items() if name != "server_ts"}
    return {"head": rewinds.head(folder), "in flight": git.run(["rev-parse", IN_FLIGHT[card.alias]], folder),
            "index": git.run(["ls-files", "-s"], folder),
            "files": {path.name: path.read_text(encoding="utf-8") for path in folder.glob("*.txt")},
            "window": window, "cards": card.work.states()}


@pytest.mark.parametrize("alias", ["chat", "pull"])
def test_nothing_is_given_up_over_a_commit_made_meanwhile(moved, alias):
    card, shown, onto = moved(alias)
    before = everything(card)
    assert before["head"] == onto and before["window"]["state"] == "needs_choice" and before["cards"][alias] == "open"

    window = card.press(shown, "give_up")

    assert (window.status_code, window.json()["error"]["code"]) == (409, "give_up_refused")
    assert everything(card) == before

    elsewhere = card.abort(shown)

    assert (elsewhere.status_code, elsewhere.json()["error"]["details"]["reason"]) == (409, "branch_moved")
    assert everything(card) == before


def test_a_stop_closes_the_conflict_of_a_pull_and_keeps_the_commit_made_meanwhile(moved):
    card, _shown, onto = moved("pull")

    card.work.stop()

    assert card.work.idle_reason() == "stopped" and card.work.states()["pull"] == "pending"
    assert card.source() == ({flow_source_again.SHARED: flow_source_again.LATEST}, onto)
