"""After a branch was moved, no stored text names a commit that is no longer in it, but where history is kept."""
import pytest

from flowgate.flow.graph.time_machine import operation
from testkit import git
from testkit.seed import flow_graph_rewind as rewinds, flow_graph_work

# What happened stays as it happened.
HISTORY = {
    ("graph_run_events", "payload_json"), ("graph_attempt_runs", "request_json"),
    ("group_work_base_sync_log", "result_head"), ("git_merge_session", "context"),
}


def kept(table: str, column: str, row: dict) -> bool:
    if (table, column) in HISTORY:
        return True
    if table == "graph_node_attempts":
        return row["status"] == "invalidated"
    if table == "tr_commit_ledger":
        return row["state"] == "canceled"
    if table == "commit_reflections":                       # replaced by the new commit, or told as taken out
        return bool(row["replaced_by_sha"] or row["removed_at"])
    return False


@pytest.fixture
def moved(client, flow, project, admin_user, git_remote):
    """Two lines joined, a chat commit after the join that is recorded for the first card; then the join rewound."""
    folder = rewinds.connected(project, flow, git_remote("main"))
    work = flow_graph_work.begin(flow, admin_user, ["r a j c s", "r b j"])
    work.finish("a", {"a.txt": "a\n"})
    work.finish("b", {"b.txt": "b\n"})
    chat = rewinds.chat_commit(folder, {"chat.txt": "chat\n"}, card=(work, "a"))
    work.finish("c", {"c.txt": "c\n"})
    before = set(git.run(["rev-list", "--branches"], folder).split())
    assert rewinds.told(rewinds.ask(client, work, "j"))["operation_status"] == "completed"
    gone = before - set(git.run(["rev-list", "--branches"], folder).split())
    return work, folder, chat, gone


def test_an_old_commit_is_named_only_where_history_is_kept(moved):
    _work, folder, chat, gone = moved
    assert chat in gone and len(gone) >= 3 and rewinds.texts(folder) == {"a.txt": "a\n", "chat.txt": "chat\n"}

    left = [(table, column) for table, column, row in rewinds.rows_naming(gone) if not kept(table, column, row)]

    assert left == []


def test_a_commit_recorded_before_the_move_is_followed_to_the_one_that_stands_now(moved):
    work, folder, chat, _gone = moved

    assert operation.moved_commit(work.flow_id, chat) == rewinds.head(folder)
    assert operation.moved_commit(work.flow_id, "f" * 40) == "f" * 40
