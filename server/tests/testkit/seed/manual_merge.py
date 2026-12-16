"""A Git-integrated Flow whose manual Git execution parks on a group update (pull) conflict.

The project, the Flow's worktree, the remote and the job runs are ``testkit.seed.infra_git``'s: the tests
take an ``infra_git.Slot`` and use ``edit``, ``upstream_change``, ``start_run`` and ``run_job`` as they
are. Only what those do not cover is here: running the jobs of a run until it reaches a state, the
conflict data and the steps that park a run on it. Server imports are made
inside the functions (the modules need the store first).
"""
from __future__ import annotations

import pytest

from testkit.seed import infra_git


def on_base(slot: infra_git.Slot, name: str) -> str:
    """``name`` as the remote's base branch holds it, byte for byte (``git show``, not stripped)."""
    proc = infra_git.try_git(["show", f"{slot.base_branch}:{name}"], slot.remote.bare)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


def tick(job_id: str) -> dict:
    """Make the job due now and take it once with ``infra_git.run_job``; returns the job afterwards."""
    from flowgate.infra.db.connection import get_store
    with get_store().transaction():
        get_store()._execute("UPDATE operation_job SET available_at = ? WHERE job_id = ?",
                             ["2000-01-01T00:00:00+00:00", job_id])
    return infra_git.run_job(job_id)


def drive(slot: infra_git.Slot, job_id: str, until) -> dict:
    """Ticks the run and its child jobs until ``until(view)`` holds (a bounded number of rounds)."""
    from flowgate.delivery.gate.jobs import store as job_store
    from flowgate.infra.db import operation_job as jobs
    from flowgate.infra.git import execution as ex
    for _ in range(12):
        for kind in (ex.KIND, "base_publish"):
            for row in jobs.jobs_of_group(slot.group_id, kind, ("pending", "blocked", "retry_wait")):
                tick(row["job_id"])
        view = ex.view(job_store.get_job(job_id))
        if until(view):
            return view
    pytest.fail(str(view))


# ── one side rewrote the function the other side added lines to ────────────────────────────────────
#
# The shape of F80's conflict: the base (F82) added "why it was skipped" log lines inside a function,
# the Flow rewrote that function so those lines have no place any more and already logs the same
# thing in one parameterised line. The right resolution is the Flow's side as it is.

NAMING_BASE = (
    "def name_target(flow, kind):\n"
    "    record = ledger_load(flow)\n"
    "    if record is None:\n"
    "        return {'status': 'unchanged'}\n"
    "    if record.get('busy'):\n"
    "        return {'status': 'unchanged', 'busy': True}\n"
    "    return save_candidate(flow, record)\n"
)
NAMING_THEIRS = (
    "def name_target(flow, kind):\n"
    "    record = ledger_load(flow)\n"
    "    if record is None:\n"
    "        logger.info('flow naming skipped reason=empty_message flow=%s target=%s', flow, 'chat')\n"
    "        return {'status': 'unchanged'}\n"
    "    if record.get('busy'):\n"
    "        logger.info('flow naming skipped reason=busy flow=%s target=%s', flow, 'chat')\n"
    "        return {'status': 'unchanged', 'busy': True}\n"
    "    return save_candidate(flow, record)\n"
)
NAMING_OURS = (
    "def name_target(flow, kind):\n"
    "    group, target, step = guard(flow, claim)\n"
    "    if step in ('missing', 'done'):\n"
    "        return step\n"
    "    if step in ('busy', 'unchanged'):\n"
    "        logger.info('flow naming skipped reason=%s flow=%s target=%s', step, flow, kind)\n"
    "        return 'unchanged'\n"
    "    return apply_candidate(flow, target)\n"
)
KEEP_OURS = {"side": "ours", "reason": "the rewritten function logs every skip reason in one line"}


def waiting_on_rewrite(slot: infra_git.Slot, ours=NAMING_OURS, base=NAMING_BASE, theirs=NAMING_THEIRS):
    """A ``push`` run parked on an update conflict whose chunk both sides changed over a common base.

    Returns ``(group_id, job_id, view)``.
    """
    infra_git.upstream_change(slot, "naming.py", base)
    infra_git.edit(slot, "note.txt", "first\n")
    first = infra_git.start_run(slot, "first", scope="push")
    assert drive(slot, first["jobId"], lambda v: v["status"] != "running")["status"] == "complete"
    assert (slot.path / "naming.py").read_text(encoding="utf-8") == base
    infra_git.edit(slot, "naming.py", ours)
    slot.remote.git("pull", "-q", "origin", slot.base_branch)   # the first run pushed the Flow's merge
    infra_git.upstream_change(slot, "naming.py", theirs)
    run = infra_git.start_run(slot, "second", scope="push")
    return slot.group_id, run["jobId"], drive(slot, run["jobId"], lambda v: v["mergeId"] is not None)


def person_starts(merge_id, run_id="run-ai-1", provider_id="prov-a", api_base_url=None):
    """Admit a manually requested conflict resolver without starting the provider."""
    from flowgate.delivery.gate.merge import resolver_continue

    def admit(**_):
        return resolver_continue.bind_run(
            {"run_id": run_id, "merge_id": merge_id, "action_scope": "resolve_conflict"})

    resolver_continue.human_started(admit, provider_id=provider_id, user_id="u1", locale="ko",
                                    messages=["keep both sides"])(api_base_url=api_base_url)
