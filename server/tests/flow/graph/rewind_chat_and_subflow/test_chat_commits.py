"""``POST /runs/{run_id}/nodes/{node_key}/time-machine`` with commits a chat made straight on the Flow branch: what the
source holds after the rewind and once the cards are done again."""
from testkit.seed import flow_graph_rewind as rewinds

JOINED = ["r a j c s", "r b j"]             # a on the first line, b on the second, c after their join
A, B = {"a.txt": "a\n"}, {"b.txt": "b\n"}
AGAIN = "second\n"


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
