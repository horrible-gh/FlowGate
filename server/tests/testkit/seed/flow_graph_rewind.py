"""A Flow with Git whose cards and joins are rewound, read by what its folder holds.

    from testkit.seed import flow_graph_rewind as rewinds
    folder = rewinds.connected(project, flow, git_remote("main"))     # the Flow's worktree
    work = flow_graph_work.begin(flow, user, ["r a j c s", "r b j"])
    answer = rewinds.told(rewinds.ask(client, work, "j"))              # the route; 200 checked
    rewinds.again(work, b={"b.txt": "second\\n"})                       # the next command, its cards finished
    assert rewinds.texts(folder) == {"b.txt": "second\\n"}
"""
from __future__ import annotations

from pathlib import Path

from testkit import git

SHARED = "shared.txt"           # the repository's own file


def connected(project: dict, flow: dict, remote):
    from testkit.seed import delivery_gate

    delivery_gate.connect_git(project, remote)
    return delivery_gate.worktree_path(flow, delivery_gate.open_worktree(flow))


# -- the rewind --------------------------------------------------------------------------------------------------------

def ask(client, work, alias: str):
    return client.post(f"/api/v1/runs/{work.run_id}/nodes/{work.keys[alias]}/time-machine")


def told(response) -> dict:
    if response.status_code != 200:
        raise AssertionError(response.json())
    return response.json()["time_machine"]


def reasons(response) -> dict[str, dict]:
    """``{code: reason}`` of a refused rewind."""
    error = response.json().get("error") or {}
    if response.status_code != 409 or error.get("code") != "graph_time_machine_blocked":
        raise AssertionError(response.json())
    return {reason["code"]: reason for reason in error["params"]["reasons"]}


def begin_directly(work, alias: str) -> dict:
    """The rewind without the HTTP layer, for a stop in the middle of it."""
    from flowgate.flow.graph.time_machine import operation

    return operation.execute(work.flow, work.run_id, work.keys[alias], work.user["user_id"])


def again(work, **changed: dict) -> None:
    """The next command, then each card finished with the files it writes."""
    work.start()
    for alias, files in changed.items():
        work.finish(alias, files)


def statuses(work) -> list[str]:
    """What the run's journal tells of its rewinds, oldest first."""
    import json

    from flowgate.infra.db.connection import get_store
    rows = get_store()._fetch_all(
        "SELECT payload_json FROM graph_run_events WHERE run_id = ? AND cause = 'graph_time_machine' ORDER BY event_seq",
        [work.run_id])
    return [status for status in (json.loads(row["payload_json"]).get("operation_status") for row in rows) if status]


# -- the source --------------------------------------------------------------------------------------------------------

def texts(folder) -> dict[str, str]:
    """``{name: content}`` of the text files HEAD holds, as they are in the folder. A change that is not committed is an
    error. The repository's own file only when it was changed."""
    left = git.run(["status", "--porcelain"], folder)
    if left:
        raise AssertionError(f"not committed: {left}")
    found = {name: (folder / name).read_text(encoding="utf-8")
             for name in git.run(["ls-tree", "--name-only", "HEAD"], folder).split() if name.endswith(".txt")}
    return {name: text for name, text in found.items() if (name, text) != (SHARED, "base\n")}


def head(folder) -> str:
    return git.run(["rev-parse", "HEAD"], folder)


def branches(folder) -> dict[str, str]:
    listed = git.run(["for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads"], folder)
    return dict(line.split() for line in listed.splitlines())


def backups(folder) -> list[str]:
    """The commits the backup refs keep."""
    return git.run(["for-each-ref", "--format=%(objectname)", "refs/flowgate/backup"], folder).split()


def line_branch(folder, number: int = 2) -> str:
    from flowgate.infra.git.worktree.branch_names import line_branch_name

    return line_branch_name(git.run(["branch", "--show-current"], folder), number)


def line_folder(folder, number: int = 2) -> Path:
    """The worktree of the line, while it has one."""
    ref, listed = "branch refs/heads/" + line_branch(folder, number), git.run(["worktree", "list", "--porcelain"], folder)
    (found,) = [block.splitlines()[0] for block in listed.split("\n\n") if ref in block.splitlines()]
    return Path(found.removeprefix("worktree "))


def chat_commit(folder, files: dict[str, str], *, card: tuple | None = None) -> str:
    """A commit with one parent on the Flow branch, as a chat makes it; ``card``: ``(work, alias)`` of the card it is
    recorded for. Returns it."""
    for name, text in files.items():
        (folder / name).write_text(text, encoding="utf-8")
    git.run(["add", "-A"], folder)
    git.run(["commit", "-m", "chat work"], folder)
    if card:
        from flowgate.delivery.report.reflection import record

        work, alias = card
        record.record_direct_commit(group_id=work.flow_id, node_key=work.keys[alias], commit_sha=head(folder))
    return head(folder)


# -- the conflict window -----------------------------------------------------------------------------------------------

def _session(flow_id: str) -> int:
    from flowgate.delivery.gate.repository import git_integration

    return int(git_integration.get_open_session_by_group(flow_id)["merge_id"])


def resolve(flow_id: str, files: dict[str, str]) -> None:
    """Every file of the open conflict gets the given content and the window commits."""
    from flowgate.delivery.gate.merge import conflict

    merge_id = _session(flow_id)
    conflict.resolve_conflicts(flow_id, merge_id, [{"path": path, "content": text} for path, text in files.items()], True)
    conflict.commit_tr_conflict(flow_id, merge_id)


def give_up(flow_id: str) -> None:
    from flowgate.delivery.gate.merge import conflict

    conflict.abort_tr_conflict(flow_id, _session(flow_id))


def set_run_status(work, status: str) -> None:
    from flowgate.infra.db.connection import get_store

    get_store()._execute("UPDATE graph_runs SET status = ? WHERE run_id = ?", [status, work.run_id])


# -- the database ------------------------------------------------------------------------------------------------------

def records() -> dict[str, list[dict]]:
    """Every row of the Flow's runs, attempts, events, jobs, ledger and reflections, by table. Not the Flow guard: it
    counts how often it was taken, by a refused request too."""
    from flowgate.infra.db import tables
    from flowgate.infra.db.connection import get_store

    store = get_store()
    names = sorted({table.name for table in vars(tables).values() if hasattr(table, "c") and hasattr(table, "name")})
    return {name: store._fetch_all(f"SELECT * FROM {name}") for name in names
            if (name.startswith(("graph_", "operation_job")) or "commit" in name or "reflection" in name)
            and name != "graph_flow_guards" and store.table_exists(name)}


def changed_records(before: dict[str, list[dict]]) -> dict[str, list[dict]]:
    """The rows of ``records`` that are new or different since ``before``, and the tables that lost one."""
    found = {}
    for name, rows in records().items():
        fresh = [row for row in rows if row not in before[name]]
        if fresh or len(rows) != len(before[name]):
            found[name] = fresh
    return found


def rows_naming(shas) -> list[tuple[str, str, dict]]:
    """``(table, column, row)`` of every stored text that holds one of the commit ids."""
    from flowgate.infra.db import tables
    from flowgate.infra.db.connection import get_store

    store, found = get_store(), []
    names = sorted({table.name for table in vars(tables).values() if hasattr(table, "c") and hasattr(table, "name")})
    for name in names:
        if not store.table_exists(name):
            continue
        for row in store._fetch_all(f"SELECT * FROM {name}"):
            found += [(name, column, row) for column, value in row.items()
                      if isinstance(value, str) and any(sha in value for sha in shas)]
    return found


def left(work, folder) -> tuple:
    """What a rewind that ends as if it had never begun leaves as it was."""
    return branches(folder), texts(folder), work.states()


def aliases(work, node_keys) -> set[str]:
    """The names the test gave to ``node_keys``."""
    names = {key: alias for alias, key in work.keys.items()}
    return {names[key] for key in node_keys}


def files_of(folder, commit) -> set[str]:
    """The names at the top of ``commit``."""
    return set(git.run(["ls-tree", "--name-only", commit], folder).split())
