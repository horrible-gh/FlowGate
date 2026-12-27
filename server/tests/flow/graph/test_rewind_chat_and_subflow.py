"""The same route on lines inside a subflow and on the commits a chat made straight on the Flow branch: what the source
holds after the rewind and once the cards are done again."""
import pytest

from testkit.seed import flow_graph_rewind as rewinds, flow_graph_work

JOINED = ["r a j c s", "r b j"]             # a on the first line, b on the second, c after their join
A, B = {"a.txt": "a\n"}, {"b.txt": "b\n"}
AGAIN = "second\n"


@pytest.fixture
def folder(project, flow, git_remote):
    """The Flow's worktree in a project connected to a bare repository."""
    return rewinds.connected(project, flow, git_remote("main"))


@pytest.fixture
def begin(flow, admin_user, folder):
    def go(main, inside=(), **cards):
        work = flow_graph_work.begin(flow, admin_user, main, inside)
        for alias, files in cards.items():
            work.finish(alias, files)
        return work

    return go


@pytest.fixture
def rewind(client):
    def go(work, alias) -> dict:
        answer = rewinds.told(rewinds.ask(client, work, alias))
        assert answer["operation_status"] == "completed"
        return answer

    return go


def test_lines_inside_a_subflow_are_rewound_one_after_the_other_and_as_a_whole(begin, rewind, folder):
    work = begin(["r s c"], ["start x end", "start y end"], x={"x.txt": "x\n"}, y={"y.txt": "y\n"})

    rewind(work, "y")
    assert rewinds.texts(folder) == {"x.txt": "x\n"}
    rewinds.again(work, y={"y.txt": "y2\n"})
    assert work.states()["end"] == "done" and rewinds.texts(folder) == {"x.txt": "x\n", "y.txt": "y2\n"}

    rewind(work, "x")
    assert rewinds.texts(folder) == {}
    rewinds.again(work, x={"x.txt": "x2\n"})
    assert work.states()["end"] == "done" and rewinds.texts(folder) == {"x.txt": "x2\n", "y.txt": "y2\n"}

    rewind(work, "s")
    assert rewinds.texts(folder) == {}
    rewinds.again(work, x={"x.txt": "x3\n"}, y={"y.txt": "y3\n"})
    assert work.states()["end"] == "done" and rewinds.texts(folder) == {"x.txt": "x3\n", "y.txt": "y3\n"}


def test_the_chat_commits_of_a_card_are_undone_one_by_one(begin, rewind, folder):
    work = begin(["r a b s"], a=A)
    rewinds.chat_commit(folder, {"chat.txt": "one\n"}, card=(work, "a"))
    rewinds.chat_commit(folder, {"chat.txt": "one\ntwo\n"}, card=(work, "a"))
    kept = rewinds.chat_commit(folder, {"other.txt": "other\n"})

    assert len(rewind(work, "a")["reverts"]) == 3

    assert rewinds.texts(folder) == {"other.txt": "other\n"}
    rewinds.git.run(["merge-base", "--is-ancestor", kept, "HEAD"], folder)      # undone by commits: nothing moved


def test_a_chat_commit_after_the_join_is_laid_again_and_taken_back_later_with_its_card(begin, rewind, folder):
    work = begin(JOINED, a=A, b=B)
    first = rewinds.chat_commit(folder, {"chat.txt": "chat\n"}, card=(work, "a"))

    rewind(work, "j")

    assert rewinds.texts(folder) == {**A, "chat.txt": "chat\n"} and rewinds.head(folder) != first
    rewinds.again(work)
    assert rewinds.texts(folder) == {**A, **B, "chat.txt": "chat\n"}

    rewind(work, "a")                                   # below the join: undone where it was laid again

    assert rewinds.texts(folder) == {} and work.states()["b"] == "done"
    rewinds.again(work, a={"a.txt": AGAIN})
    assert work.states()["j"] == "done" and rewinds.texts(folder) == {"a.txt": AGAIN, **B}
