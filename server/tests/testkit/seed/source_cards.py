"""Cards of source changes (chat work, pulls of the upstream branch) as a Flow holds them, and the commits behind them.

    from testkit.seed import source_cards
    sha = source_cards.commit(folder, "a.txt", "a\\n")      # somebody commits in the worktree by hand
    [card] = source_cards.cards(flow)                       # {"key", "kind", "label", "status"}, first line in order
    source_cards.told(client, flow, card)                   # [(kind, sha)] of its reflection, oldest first
"""
from __future__ import annotations

import contextlib
from pathlib import Path


def commit(folder, name: str, text: str, subject: str | None = None) -> str:
    """The file ``name`` written and committed in ``folder``; the new commit."""
    from testkit import git

    (Path(folder) / name).write_text(text, encoding="utf-8")
    git.run(["add", "--", name], folder)
    git.run(["commit", "-m", subject or f"write {name}"], folder)
    return head(folder)


def head(folder) -> str:
    from testkit import git

    return git.run(["rev-parse", "HEAD"], folder).strip()


def revision(flow: dict) -> dict:
    """The Flow's latest confirmed definition; one without cards when nothing was confirmed."""
    from flowgate.flow.graph.store import definition_store

    number = definition_store.latest_revision_no(flow["group_id"])
    return definition_store.revision(flow["group_id"], number) if number else {"nodes": [], "edges": []}


def line(flow: dict) -> list[dict]:
    """The confirmed cards, each followed by the one its first arrow leads to, with their state in the Flow's run."""
    from flowgate.flow.graph.store import run_store
    from testkit.seed import flow_graph

    record, run = revision(flow), run_store.current_run(flow["group_id"])
    states = flow_graph.node_states(run["run_id"]) if run else {}
    nodes = {n["node_key"]: n for n in record["nodes"]}
    nexts: dict[str, str] = {}
    for edge in record["edges"]:
        nexts.setdefault(edge["source"], edge["target"])
    key = next((k for k in nodes if all(e["target"] != k for e in record["edges"])), None)
    out = []
    while key is not None:
        node = nodes[key]
        out.append({"key": key, "kind": node.get("palette_item_id"), "label": node["label"], "status": states.get(key)})
        key = nexts.get(key)
    return out


def cards(flow: dict) -> list[dict]:
    """Only the cards of source changes on that line."""
    return [card for card in line(flow) if card["kind"] in ("chat_work", "base_pull")]


def told(client, flow: dict, card: dict) -> list[tuple]:
    """``(commit kind, commit)`` of the card's reflection as its window reads it, oldest first."""
    response = client.get(f"/api/v1/flows/{flow['group_id']}/nodes/{card['key']}/reflections")
    assert response.status_code == 200, response.text
    return [(c["commit_kind"], c["commit_sha"]) for c in reversed(response.json()["commits"])]


def files(client, flow: dict, card: dict) -> set[str]:
    """The paths of the card's reflection."""
    response = client.get(f"/api/v1/flows/{flow['group_id']}/nodes/{card['key']}/reflections")
    assert response.status_code == 200, response.text
    return {f["path"] for c in response.json()["commits"] for f in c["files"]}


def attempt(flow: dict, card: dict) -> dict:
    """What a rewind reads of the card: its attempt's commits and the commits of its ledger rows."""
    from flowgate.delivery.report.repository import tr_commit_ledger
    from flowgate.flow.graph.store import run_store

    [row] = [a for a in run_store.committed_attempts(flow["group_id"]) if a["node_key"] == card["key"]]
    ledger = tr_commit_ledger.by_attempt(row["attempt_id"]) or {}
    return {"from": row["input_commit"], "to": row["integrated_commit"], "result": row["result_commit"],
            "ledger": (ledger.get("state"), ledger.get("commit_sha"))}


def unfinished(flow: dict) -> int:
    """How many cards were asked for and are not made yet."""
    from flowgate.delivery.gate.jobs import store
    from flowgate.infra.db import operation_job

    return len(operation_job.active_jobs_of_group(flow["group_id"], store.SOURCE_CARD_CREATE))


def make_waiting(flow: dict) -> None:
    """A worker takes up the oldest card that is not made yet, until none is left. No worker runs in a test by itself."""
    from flowgate.delivery.gate.jobs import store
    from flowgate.infra.db import operation_job
    from testkit.seed import infra_git

    for _attempt in range(10):
        waiting = operation_job.active_jobs_of_group(flow["group_id"], store.SOURCE_CARD_CREATE)
        if not waiting:
            return
        infra_git.run_job(waiting[0]["job_id"])
    raise AssertionError(f"cards still waiting: {waiting}")


def make_again(flow: dict) -> None:
    """The server went away once the cards were made and before their jobs were ended: a worker takes them all up again."""
    from flowgate.infra.db.connection import get_store, now_iso

    reopened = get_store()._execute_affected(
        "UPDATE operation_job SET status = 'pending', result = NULL, finished_at = NULL, available_at = ? "
        "WHERE group_id = ? AND kind = 'source_card_create' AND status = 'succeeded'", [now_iso(), flow["group_id"]])
    assert reopened and unfinished(flow) == reopened
    make_waiting(flow)


def give_up(flow: dict) -> None:
    """The cards that are not made yet failed as often as a job may in a row."""
    from flowgate.infra.db.connection import get_store, now_iso

    get_store()._execute("UPDATE operation_job SET status = 'recovery_required', recovery_since = ? WHERE group_id = ? "
                         "AND kind = 'source_card_create' AND status IN ('pending', 'blocked', 'retry_wait')",
                         [now_iso(), flow["group_id"]])


def chat_that_never_told(flow: dict, chat: dict, start: str) -> None:
    """An edit-mode chat run that began on the commit ``start`` and whose server went away before its end was told."""
    from flowgate.ai.invoke.repository import chat_ai_leases

    chat_ai_leases.note_start_head("aiv2_never_told_01", chat["doc_id"], flow["group_id"], start)


@contextlib.contextmanager
def branch_unreadable():
    """Where a Flow branch stands cannot be told meanwhile: its worktree and its repository give no answer."""
    from unittest import mock

    from flowgate.delivery.report.reflection import record

    with mock.patch.object(record, "group_root", lambda _group_id: (None, None)), \
            mock.patch.object(record, "flow_source", lambda _group_id: (None, None, None)):
        yield


@contextlib.contextmanager
def pull_not_followed():
    """The server goes away right after a pull is recorded: nothing of what follows the record happens."""
    from flowgate.flow.graph.run import integration
    from flowgate.shared import ai_run_ports

    ai_run_ports.unregister(ai_run_ports.BASE_PULLED)
    try:
        yield
    finally:
        integration.register_ai_run_ports()


@contextlib.contextmanager
def git_in_use(flow: dict):
    """Another Git operation holds the Flow's source meanwhile."""
    from flowgate.infra.git.locks import manager as locks

    context = locks.new_context("req")
    held = locks.acquire("G", flow["project_id"], group_id=flow["group_id"], holder_kind="source_mutation", ctx=context)
    assert held.ok, held
    try:
        yield
    finally:
        locks.release(context, held.lock_key)


def attach(flow: dict, card_key: str, doc: dict) -> None:
    """``doc`` becomes one of the documents of the card."""
    from flowgate.flow.card.documents import repository

    repository.insert(flow["group_id"], card_key, "instruction", "CH", doc["doc_id"], False, 9, None)
