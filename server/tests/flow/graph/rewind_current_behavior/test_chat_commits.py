"""Rewind when a later chat commit touches the same file or another file."""
from flowgate.delivery.gate.repository import git_integration
from testkit import git
from testkit.seed.flow_graph_rewind import ask as rewind, texts, told


def chat_commit(folder, name: str, text: str) -> str:
    """A commit with one parent on the Flow branch, as an edit-mode chat leaves it."""
    (folder / name).write_text(text, encoding="utf-8")
    git.run(["add", "-A"], folder)
    git.run(["commit", "-m", "chat fix"], folder)
    return git.run(["rev-parse", "HEAD"], folder)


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
