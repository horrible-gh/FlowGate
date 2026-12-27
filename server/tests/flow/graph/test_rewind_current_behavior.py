"""``POST /runs/{run_id}/nodes/{node_key}/time-machine`` on a real repository, as it behaves today: which ranges are
taken back, which are refused as a whole (nothing changes), and what the files hold afterwards."""
import pytest

from flowgate.delivery.gate.repository import git_integration
from testkit import git
from testkit.seed import delivery_gate, flow_graph_work

JOINED = ["r a j c s", "r b j"]             # a on the first line, b on the second, joined on the main canvas


@pytest.fixture
def folder(project, flow, git_remote):
    """The Flow's worktree in a project connected to a bare repository."""
    delivery_gate.connect_git(project, git_remote("main"))
    return delivery_gate.worktree_path(flow, delivery_gate.open_worktree(flow))


@pytest.fixture
def begin(flow, admin_user, folder):
    def go(main, inside=()):
        return flow_graph_work.begin(flow, admin_user, main, inside)

    return go


def rewind(client, work, alias):
    return client.post(f"/api/v1/runs/{work.run_id}/nodes/{work.keys[alias]}/time-machine")


def told(response) -> dict:
    assert response.status_code == 200, response.json()
    return response.json()["time_machine"]


def refusal(response) -> dict:
    """The only reason of a refused rewind."""
    assert response.status_code == 409, response.json()
    assert response.json()["error"]["code"] == "graph_time_machine_blocked"
    (reason,) = response.json()["error"]["params"]["reasons"]
    return reason


def texts(folder) -> dict[str, str]:
    """What the tests wrote: ``{name: content}`` of the text files HEAD holds, the worktree clean. The repository's own
    file is left out."""
    assert git.run(["status", "--porcelain"], folder) == ""
    names = [name for name in git.run(["ls-tree", "--name-only", "HEAD"], folder).split() if name.endswith(".txt")]
    return {name: (folder / name).read_text(encoding="utf-8") for name in names if name != "shared.txt"}


def refs(folder) -> str:
    return git.run(["for-each-ref", "--format=%(refname) %(objectname)"], folder)


def chat_commit(folder, name: str, text: str) -> str:
    """A commit with one parent on the Flow branch, as an edit-mode chat leaves it."""
    (folder / name).write_text(text, encoding="utf-8")
    git.run(["add", "-A"], folder)
    git.run(["commit", "-m", "chat fix"], folder)
    return git.run(["rev-parse", "HEAD"], folder)


def test_a_range_with_a_join_of_the_main_canvas_is_refused_as_a_whole(client, begin, folder):
    work = begin(JOINED)
    work.finish("a", {"a.txt": "a\n"})
    work.finish("b", {"b.txt": "b\n"})
    assert work.states()["j"] == "done" and texts(folder) == {"a.txt": "a\n", "b.txt": "b\n"}
    before = refs(folder), work.states()

    for asked in ("j", "a", "b"):               # the join itself, a card of the first line, one of the second
        reason = refusal(rewind(client, work, asked))
        assert reason["code"] == "commit_attribution_missing"
        assert reason["attempt_ids"] == [work.attempt("j")["attempt_id"]]
    assert (refs(folder), work.states()) == before
    assert texts(folder) == {"a.txt": "a\n", "b.txt": "b\n"}


def test_a_card_after_a_join_is_rewound_and_the_joined_results_stay(client, begin, folder):
    work = begin(JOINED)
    work.finish("a", {"a.txt": "a\n"})
    work.finish("b", {"b.txt": "b\n"})
    work.finish("c", {"c.txt": "c\n"})

    assert len(told(rewind(client, work, "c"))["reverts"]) == 1

    assert work.states()["j"] == "done" and work.states()["c"] == "pending"
    assert texts(folder) == {"a.txt": "a\n", "b.txt": "b\n"}


def test_a_card_of_the_second_line_is_refused_before_its_line_is_joined(client, begin, folder):
    work = begin(JOINED)
    work.finish("b", {"b.txt": "b\n"})
    before = refs(folder), work.states()

    reason = refusal(rewind(client, work, "b"))

    # the Flow branch does not hold the commit at all, so the Git session is not opened
    assert (reason["code"], reason["sub"]) == ("no_worktree", "commits_absent")
    assert (refs(folder), work.states()) == before


def test_a_card_of_the_second_line_is_refused_after_the_end_of_its_subflow_merged_it(client, begin, folder):
    work = begin(["r s c"], ["start x end", "start y end"])
    for alias in ("x", "y"):
        work.finish(alias, {f"{alias}.txt": f"{alias}\n"})
    before = refs(folder), work.states()

    for asked in ("y", "s"):                    # the card itself, the subflow it is in
        reason = refusal(rewind(client, work, asked))
        assert (reason["code"], reason["reason"]) == ("git_revert_blocked", "integration_commit_off_branch")
        assert reason["commit_sha"] == work.attempt("y")["integrated_commit"]
    assert (refs(folder), work.states()) == before
    assert texts(folder) == {"x.txt": "x\n", "y.txt": "y\n"}


def test_a_rewound_card_works_again_from_the_source_without_its_first_result(client, begin, folder):
    work = begin(["r a b s"])
    work.finish("a", {"a.txt": "first\n", "old.txt": "old\n"})
    work.finish("b", {"b.txt": "b\n"})
    head = git.run(["rev-parse", "HEAD"], folder)

    assert len(told(rewind(client, work, "a"))["reverts"]) == 2
    assert {"a", "b"} <= work.told("pending") and texts(folder) == {}
    git.run(["merge-base", "--is-ancestor", head, "HEAD"], folder)      # undone by new commits: never moved back

    work.start()
    work.finish("a", {"a.txt": "second\n"})
    work.finish("b", {"b.txt": "b\n"})

    assert {"a", "b"} <= work.told("done")
    assert texts(folder) == {"a.txt": "second\n", "b.txt": "b\n"}


def test_a_later_chat_commit_of_another_file_stays_when_the_card_is_rewound(client, begin, folder):
    work = begin(["r a b s"])
    work.finish("a", {"a.txt": "a\n"})
    chat_commit(folder, "chat.txt", "chat\n")

    told(rewind(client, work, "a"))

    assert texts(folder) == {"chat.txt": "chat\n"}


def test_a_later_chat_commit_of_the_same_file_opens_the_conflict_window(client, begin, flow, folder):
    work = begin(["r a b s"])
    work.finish("a", {"shared.txt": "card\n"})
    chat = chat_commit(folder, "shared.txt", "card\nchat\n")
    states = work.states()

    answer = told(rewind(client, work, "a"))

    assert answer["operation_status"] == "conflict" and answer["reverts"] == []
    parked = answer["conflict_session"]
    assert (parked["node_key"], parked["commit_sha"]) == (work.keys["a"], work.attempt("a")["integrated_commit"])
    assert parked["merge_id"] == git_integration.get_open_session_by_group(flow["group_id"])["merge_id"]
    assert git.run(["diff", "--name-only", "--diff-filter=U"], folder) == "shared.txt"
    assert (folder / "shared.txt").read_text(encoding="utf-8") == "card\nchat\n"        # nothing overwritten
    assert git.run(["rev-parse", "HEAD"], folder) == chat and work.states() == states
