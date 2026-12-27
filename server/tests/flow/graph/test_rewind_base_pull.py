"""``POST /runs/{run_id}/nodes/{node_key}/time-machine`` on a card that holds a pull of the upstream branch: the files and
the recorded upstream commit are those from before the pull, the upstream keeps the work of others when the Flow is merged,
and the next pull brings everything in again."""
import pytest

from flowgate.flow.graph.time_machine import operation
from testkit import git
from testkit.seed import flow_graph_pull, flow_graph_rewind as rewinds

A, B, C = {"a.txt": "a\n"}, {"b.txt": "b\n"}, {"c.txt": "c\n"}
ONE, TWO, THREE, OTHER = ({f"{name}.txt": f"{name}\n"} for name in ("one", "two", "three", "other"))
BASE = {"shared.txt": "base\n"}


@pytest.fixture
def pulls(client, project, flow, git_remote):
    remote = git_remote("main")
    return flow_graph_pull.Pulls(client, flow, rewinds.connected(project, flow, remote), remote)


@pytest.fixture
def begin(flow, admin_user):
    def go(main, **marked):
        return flow_graph_pull.begin(flow, admin_user, main, **marked)

    return go


@pytest.fixture
def rewind(client):
    def go(work, alias) -> dict:
        answer = rewinds.told(rewinds.ask(client, work, alias))
        assert answer["operation_status"] == "completed"
        return answer

    return go


def published(client, work) -> set[str]:
    response = client.get(f"/api/v1/runs/{work.run_id}")
    assert response.status_code == 200, response.json()
    names = {key: alias for alias, key in work.keys.items()}
    return {names[row["node_key"]] for row in response.json()["run"]["node_runs"] if row["already_published"]}


def test_a_pull_by_button_is_taken_back_and_can_be_made_again(begin, rewind, pulls):
    work = begin(["r a t c s"], pulls=["t"])
    work.finish("a", A)
    before = rewinds.head(pulls.folder)
    one = pulls.upstream("one.txt", "one\n")
    with pulls.card(work, "t"):
        pulls.button()
    work.finish("c", C)
    assert pulls.recorded() == one and rewinds.texts(pulls.folder) == {**A, **ONE, **C}

    assert rewind(work, "t")["reverts"] == []

    assert work.states()["a"] == "done" and {"t", "c"} <= work.told("pending")
    assert rewinds.head(pulls.folder) == before and rewinds.texts(pulls.folder) == A and pulls.recorded() is None
    assert pulls.merged() == {**BASE, **A, **ONE}                   # the work of others stays in the upstream branch
    rewinds.again(work)
    with pulls.card(work, "t"):
        pulls.button()
    assert rewinds.texts(pulls.folder) == {**A, **ONE} and pulls.recorded() == one


@pytest.mark.parametrize("forward", [False, True], ids=["merged", "moved-forward"])
def test_a_pull_a_chat_made_with_git_is_taken_back_under_later_work(client, begin, rewind, pulls, forward):
    work = begin(["r t c s"], pulls=["t"])
    before = rewinds.head(pulls.folder)
    one = pulls.upstream("one.txt", "one\n")
    with pulls.card(work, "t", forward=forward):
        pulls.chat(forward=forward)
    rewinds.chat_commit(pulls.folder, OTHER)
    work.finish("c", C)
    assert pulls.recorded() is None and published(client, work) == set()

    rewind(work, "t")

    assert rewinds.texts(pulls.folder) == OTHER and pulls.recorded() is None
    assert git.run(["rev-parse", "HEAD^"], pulls.folder) == before
    assert pulls.merged() == {**BASE, **ONE, **OTHER}
    pulls.button()
    assert rewinds.texts(pulls.folder) == {**ONE, **OTHER} and pulls.recorded() == one


def test_the_middle_one_of_several_pulls_is_taken_back(begin, rewind, pulls):
    work = begin(["r a t1 t2 s"], pulls=["t1", "t2"])
    work.finish("a", A)
    one = pulls.upstream("one.txt", "one\n")
    with pulls.card(work, "t1"):
        pulls.button()
    first = rewinds.head(pulls.folder)
    pulls.upstream("one.txt", "one more\n")
    two = pulls.upstream("two.txt", "two\n")
    with pulls.card(work, "t2"):
        pulls.button()

    rewind(work, "t2")

    assert rewinds.head(pulls.folder) == first and rewinds.texts(pulls.folder) == {**A, **ONE}
    assert pulls.recorded() == one
    rewinds.again(work)
    with pulls.card(work, "t2"):
        pulls.button()
    assert pulls.recorded() == two
    three = pulls.upstream("three.txt", "three\n")
    pulls.button()                                                  # a pull from before pulls had cards

    rewind(work, "t2")

    # the same upstream commit is merged again, with all it holds
    assert rewinds.texts(pulls.folder) == {**A, "one.txt": "one more\n", **TWO, **THREE}
    assert git.run(["rev-parse", "HEAD^1", "HEAD^2"], pulls.folder).split() == [first, three]
    assert pulls.recorded() == three and pulls.merged() == {**BASE, **rewinds.texts(pulls.folder)}


def test_a_later_pull_without_a_card_keeps_its_upstream_commit_and_its_resolution(begin, rewind, pulls):
    work = begin(["r t s"], pulls=["t"])
    before = rewinds.head(pulls.folder)
    pulls.upstream("one.txt", "one\n")
    with pulls.card(work, "t", forward=True):
        pulls.chat(forward=True)
    rewinds.chat_commit(pulls.folder, {"shared.txt": "flow\n"})
    shared = pulls.upstream("shared.txt", "upstream\n")
    pulls.button("conflict")
    pulls.resolve({"shared.txt": "flow\nupstream\n"})

    rewind(work, "t")

    assert rewinds.texts(pulls.folder) == {**ONE, "shared.txt": "flow\nupstream\n"}
    assert git.run(["rev-parse", "HEAD^1^", "HEAD^2"], pulls.folder).split() == [before, shared]
    assert pulls.recorded() == shared


def test_a_line_that_left_after_the_pull_goes_back_too_and_joins_again(begin, rewind, pulls):
    work = begin(["r t a j s", "t b j"], pulls=["t"])
    one = pulls.upstream("one.txt", "one\n")
    with pulls.card(work, "t"):
        pulls.button()
    work.finish("b", B)
    assert rewinds.texts(rewinds.line_folder(pulls.folder)) == {**ONE, **B}

    rewind(work, "t")

    assert {"t", "a", "b"} <= work.told("pending") and rewinds.texts(pulls.folder) == {}
    holding = git.run(["branch", "--contains", one, "--format=%(refname:short)"], pulls.folder).split()
    assert [name for name in holding if name.startswith("fg/")] == []
    rewinds.again(work)
    with pulls.card(work, "t"):
        pulls.button()
    work.finish("a", A)
    work.finish("b", B)
    assert work.states()["j"] == "done" and rewinds.texts(pulls.folder) == {**ONE, **A, **B}


def test_a_pull_whose_conflict_was_resolved_goes_with_its_resolution(begin, rewind, pulls):
    work = begin(["r a t s"], pulls=["t"])
    work.finish("a", {"shared.txt": "flow\n"})
    pulls.upstream("shared.txt", "upstream\n")
    with pulls.card(work, "t", resolved=True):
        pulls.button("conflict")
        pulls.resolve({"shared.txt": "flow\nupstream\n"})
    rewinds.chat_commit(pulls.folder, OTHER)

    rewind(work, "t")

    assert rewinds.texts(pulls.folder) == {"shared.txt": "flow\n", **OTHER} and pulls.recorded() is None


def test_the_chat_work_after_a_pull_is_undone_alone_or_goes_with_the_pull(begin, rewind, pulls):
    work = begin(["r a t1 t2 s"], pulls=["t1"], chats=["t2"])
    work.finish("a", A)
    pulls.upstream("one.txt", "one\n")
    with pulls.card(work, "t1"):
        pulls.button()
    with pulls.card(work, "t2", chat=True):
        rewinds.chat_commit(pulls.folder, TWO)
        rewinds.chat_commit(pulls.folder, {**TWO, **THREE})

    assert len(rewind(work, "t2")["reverts"]) == 2
    assert rewinds.texts(pulls.folder) == {**A, **ONE}

    rewinds.again(work)
    with pulls.card(work, "t2", chat=True):
        rewinds.chat_commit(pulls.folder, TWO)
    rewind(work, "t1")
    assert rewinds.texts(pulls.folder) == A and {"t1", "t2"} <= work.told("pending")


@pytest.mark.parametrize("forward", [False, True], ids=["merged", "moved-forward"])
def test_a_pull_merged_into_the_upstream_or_pushed_is_refused(client, begin, pulls, forward):
    work = begin(["r t c s"], pulls=["t"])
    pulls.upstream("one.txt", "one\n")
    with pulls.card(work, "t", forward=forward):
        pulls.chat(forward=forward)
    work.finish("c", C)
    branch = git.run(["branch", "--show-current"], pulls.folder)
    git.run(["push", "origin", f"HEAD:refs/heads/{'main' if forward else branch}"], pulls.folder)
    before = rewinds.branches(pulls.folder), rewinds.texts(pulls.folder), work.states(), pulls.recorded()

    assert "already_published" in rewinds.reasons(rewinds.ask(client, work, "t"))

    assert published(client, work) == {"r", "t"} and rewinds.backups(pulls.folder) == []
    assert (rewinds.branches(pulls.folder), rewinds.texts(pulls.folder), work.states(), pulls.recorded()) == before


@pytest.mark.parametrize("phase", ["lay_again", "record"])
def test_a_pull_taken_back_is_finished_after_a_server_stop(begin, pulls, move_crash, phase):
    work = begin(["r t s"], pulls=["t"])
    pulls.upstream("one.txt", "one\n")
    with pulls.card(work, "t"):
        pulls.button()
    rewinds.chat_commit(pulls.folder, OTHER)

    with move_crash.after(phase):
        rewinds.begin_directly(work, "t")
    operation.recover()

    assert rewinds.statuses(work)[-1] == "completed" and work.states()["t"] == "pending"
    assert rewinds.texts(pulls.folder) == OTHER and pulls.recorded() is None
