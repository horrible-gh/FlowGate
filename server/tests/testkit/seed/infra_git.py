"""A Git-integrated project with one Flow, and the real repository states the git tests start from.

Everything runs for real: the project config goes through ``config.save_config``, the base checkout is
cloned from the ``git_remote`` bare repository over a ``file://`` URL and the Flow slot is made by
``ensure_worktree``. Server imports are made inside the functions (the modules need the store first).
"""
from __future__ import annotations

import itertools
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from testkit import git

MODULE = "none"
_names = itertools.count(1)


def try_git(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    """``git <args>`` with the fixed identity; unlike ``testkit.git.run`` a failure is returned, not raised."""
    env = {**os.environ, "GIT_AUTHOR_NAME": "T", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "T", "GIT_COMMITTER_EMAIL": "t@t"}
    return subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, env=env)


@dataclass
class Slot:
    """One project, one Flow and the places its Git state lives."""
    remote: object          # the ``GitRemote`` the project is configured with
    project: dict
    group: dict
    base_branch: str = "main"

    @property
    def project_id(self) -> str:
        return self.project["project_id"]

    @property
    def group_id(self) -> str:
        return self.group["group_id"]

    @property
    def branch(self) -> str:
        from flowgate.infra.git.worktree import service
        return service.worktree_branch_name(self.project_id, MODULE, self.group_id)

    @property
    def base_root(self) -> Path:
        from flowgate.infra.storage.paths import src_root
        return src_root(self.project["project_name"], self.base_branch)

    @property
    def path(self) -> Path:
        from flowgate.infra.storage.paths import src_root
        return src_root(self.project["project_name"], self.branch)

    def base(self, *args: str) -> str:
        """A real git command in the base checkout."""
        return git.run(list(args), self.base_root)

    def work(self, *args: str) -> str:
        """A real git command in the Flow's worktree."""
        return git.run(list(args), self.path)

    def registered(self) -> list[Path]:
        """Resolved paths of every worktree the base checkout's git lists, prunable ones included."""
        listed = self.base("worktree", "list", "--porcelain")
        return [Path(line[len("worktree "):]).resolve() for line in listed.splitlines()
                if line.startswith("worktree ")]

    def branches(self) -> list[str]:
        """Local branch names of the base checkout's repository."""
        listed = self.base("for-each-ref", "--format=%(refname:short)", "refs/heads")
        return sorted(line for line in listed.splitlines() if line)

    def ledger(self) -> dict | None:
        from flowgate.delivery.gate.repository import git_integration
        return git_integration.get_state(self.group_id)


def integrated_slot(remote, *, base_branch: str = "main") -> Slot:
    """A project whose Git integration is enabled for ``remote``, with a Flow that has no slot yet."""
    from flowgate.infra.git import config
    from testkit.seed import flows, projects, users

    project = projects.create_project(users.create_admin(), name=f"GitProject{next(_names)}")
    config.save_config(project["project_id"], {
        "repo_url": remote.bare.as_uri(), "provider": "generic", "base_branch": base_branch, "enabled": True})
    return Slot(remote, project, flows.create_flow(project, module=MODULE), base_branch)


def provision(slot: Slot) -> Slot:
    """Make the base checkout and the Flow's slot through ``ensure_worktree``."""
    from flowgate.infra.git.worktree import service

    result = service.ensure_worktree(slot.project_id, MODULE, slot.group_id)
    assert result == "ok", service.take_worktree_failure_reason()
    return slot


def dispose(slot: Slot) -> None:
    """Discard the Flow the way the dispose route does (git leftovers are not touched)."""
    from flowgate.workspace.document.workflow import process

    assert process.dispose_group(slot.group_id, "other", "Dropped plan")["status"] == "success"


def open_session(slot: Slot, files: tuple = ("shared.txt",), *, kind: str = "merge") -> int:
    """An open merge session of the Flow with ``files`` unresolved; returns its ``merge_id``."""
    from flowgate.delivery.gate.repository import git_integration

    return git_integration.create_session(slot.group_id, list(files), kind=kind)


def diverge(base_root: Path, source: str = "topic") -> None:
    """``main`` and ``source`` both rewrite ``shared.txt``: merging ``source`` into ``main`` conflicts."""
    git.run(["checkout", "-q", "-b", source, "main"], base_root)
    (base_root / "shared.txt").write_text("topic\n", encoding="utf-8")
    git.run(["commit", "-q", "-am", "topic change"], base_root)
    git.run(["checkout", "-q", "main"], base_root)
    (base_root / "shared.txt").write_text("main\n", encoding="utf-8")
    git.run(["commit", "-q", "-am", "main change"], base_root)


def stop_on_conflict(base_root: Path, source: str = "topic") -> None:
    """Start the merge of ``source`` into the checked-out branch and leave it stopped on the conflict."""
    # Rerere is switched off for the merge itself, whatever the host's git config says: the server captures
    # the raw conflict first and runs rerere explicitly.
    proc = try_git(["-c", "rerere.enabled=false", "-c", "rerere.autoupdate=false", "merge", "--no-edit", source],
                   base_root)
    assert proc.returncode != 0 and (base_root / ".git" / "MERGE_HEAD").exists(), proc.stdout + proc.stderr


def record_baseline(merge_id: int, base_root: Path) -> None:
    """What the resolver records when it opens a session: the heads the merge started from."""
    from flowgate.delivery.gate.repository import git_integration

    baseline = {"base_head": git.run(["rev-parse", "HEAD"], base_root),
                "merge_head": git.run(["rev-parse", "MERGE_HEAD"], base_root)}
    git_integration.set_session_context(merge_id, {"resolver_baseline": baseline})


# -- states of a Flow's slot the cleanup tests start from --------------------------------------------

def commit_file(slot: Slot, name: str) -> str:
    """Commit a new file ``name`` in the Flow's worktree; returns the new head."""
    (slot.path / name).write_text("x\n", encoding="utf-8")
    slot.work("add", "-A")
    slot.work("commit", "-q", "-m", f"add {name}")
    return slot.work("rev-parse", "HEAD")


def dirty_slot(slot: Slot) -> None:
    """An unmerged commit, an untracked file and an edited tracked file."""
    commit_file(slot, "unmerged.txt")
    (slot.path / "scratch.txt").write_text("debris\n", encoding="utf-8")
    (slot.path / "README.md").write_text("edited\n", encoding="utf-8")


def git_link_removed(slot: Slot) -> None:
    (slot.path / ".git").unlink()


def directory_deleted(slot: Slot) -> None:
    """The slot folder is gone but git still lists the worktree."""
    shutil.rmtree(slot.path)


def directory_deleted_and_pruned(slot: Slot) -> None:
    shutil.rmtree(slot.path)
    slot.base("worktree", "prune")


def conflict_in_base(slot: Slot) -> int:
    """The Flow's merge stopped on a conflict in the base checkout; returns the open session's ``merge_id``."""
    from flowgate.delivery.gate.repository import git_integration

    diverge(slot.base_root)
    stop_on_conflict(slot.base_root)
    merge_id = open_session(slot)
    git_integration.set_status(slot.group_id, "conflict", merge_id=merge_id)
    return merge_id


# ledger status, file the Flow committed (None = nothing), whether that branch was pushed to the remote
FINISHED_SLOTS = {
    "merged-and-contained": ("merged", None, False),
    "merged-with-unique-commit": ("merged", "unique.txt", False),
    "pushed-without-remote-branch": ("pushed", "pushed.txt", False),
    "pushed-with-remote-branch": ("pushed", "pushed.txt", True),
}


def finish_slot(slot: Slot, kind: str) -> None:
    """The Flow ended as one of ``FINISHED_SLOTS``: its ledger says merged or pushed."""
    from flowgate.delivery.gate.repository import git_integration

    status, name, pushed = FINISHED_SLOTS[kind]
    if name:
        commit_file(slot, name)
    if pushed:
        slot.work("push", "origin", slot.branch)
    git_integration.set_status(slot.group_id, status)


def assert_slot_gone(slot: Slot, *, branch_deleted: bool = True) -> None:
    """The worktree folder, its registration and its ledger entry are gone (and the branch when told)."""
    assert not slot.path.exists()
    assert slot.path.resolve() not in slot.registered()
    assert not any((slot.base_root / ".git" / "worktrees").glob("*"))
    assert (slot.branch not in slot.branches()) is branch_deleted
    assert not slot.ledger()["worktree_registered"]


def assert_slot_untouched(slot: Slot) -> None:
    assert slot.path.resolve() in slot.registered()
    assert slot.branch in slot.branches()
    assert slot.ledger()["worktree_registered"]


def dead_owner_lock(project_id: str, group_id: str) -> str:
    """A short G lock row left by a server instance that has died; returns its key."""
    from flowgate.delivery.gate.repository import git_concurrency
    from flowgate.infra.db.connection import now_iso
    from flowgate.infra.git.locks import manager as locks
    from testkit.seed import infra_process

    instance_id = infra_process.register_dead_instance()
    git_concurrency.mark_instance_dead(instance_id)
    key = locks.lock_key("G", project_id, group_id)
    git_concurrency.insert_lock(
        lock_key=key, domain="G", project_id=project_id, group_id=group_id, target_key=None,
        holder_ctx_id="req:dead", holder_kind="source_mutation", job_id=None, instance_id=instance_id,
        lock_epoch="le_" + "0" * 24, hold_class="short", acquired_at=now_iso(), heartbeat_until=None)
    return key


# -- manual Git executions (``flowgate.infra.git.execution``) --------------------------------------------

def edit(slot: Slot, name: str, text: str) -> None:
    """Leave ``name`` edited (uncommitted) in the Flow's worktree."""
    (slot.path / name).write_text(text, encoding="utf-8")


def upstream_change(slot: Slot, name: str, text: str) -> None:
    """Somebody else pushes a commit that writes ``name`` to the remote's base branch."""
    (slot.remote.seed / name).write_text(text, encoding="utf-8")
    slot.remote.git("add", name)
    slot.remote.git("commit", "-q", "-m", f"upstream {name}")
    slot.remote.git("push", "-q", "origin", slot.base_branch)


def conflicting_edits(slot: Slot) -> None:
    """The Flow's worktree and the remote's base branch rewrite ``README.md`` differently."""
    edit(slot, "README.md", "slot\n")
    upstream_change(slot, "README.md", "upstream\n")


def start_run(slot: Slot, request_id: str = "r1", **options) -> dict:
    """Start a manual Git execution of everything in the worktree (``merge`` unless told otherwise)."""
    from flowgate.infra.git import execution

    options = {"scope": "merge", "all": True, "message": "add work", **options}
    return execution.start(slot.group_id, request_id=request_id, **options)


def run_job(job_id: str) -> dict:
    """One attempt at the job the way the Runner takes it; returns the job as it is afterwards."""
    from flowgate.delivery.gate.jobs import runner, store

    claim = runner.try_claim(job_id)
    assert claim is not None, f"job {job_id} could not be claimed"
    runner.execute(claim)
    return store.get_job(job_id)


def _pass(clock, seconds: int) -> None:
    """Move the time and let this server tell that it is alive, as it does every few seconds. The heartbeat's own thread
    runs on real time: once it told a time of ``clock``, the next step would find the server dead."""
    from flowgate.infra.git.locks import instance_registry

    clock.advance(seconds)
    instance_registry.heartbeat_once()


def run_again(job_id: str, clock) -> dict:
    """The wait the job asked for is over: take it once more."""
    _pass(clock, 120)
    return run_job(job_id)


def recover_expired(clock) -> int:
    """The server was away until every job lease lapsed; the Sweeper judges what died. Returns the jobs it took."""
    from flowgate.delivery.gate.jobs import sweeper

    _pass(clock, 3600)
    return sweeper.step_expired_leases()


def park_on_update_conflict(slot: Slot) -> str:
    """Start a ``merge`` run whose update step stops on a conflict; returns the run's job id."""
    conflicting_edits(slot)
    job_id = start_run(slot)["jobId"]
    run_job(job_id)
    return job_id


def resolve_conflict(slot: Slot, merge_id: int, text: str = "resolved\n") -> None:
    """Resolve ``README.md`` in the worktree, commit the merge and close the session as done."""
    from flowgate.delivery.gate.repository import git_integration

    edit(slot, "README.md", text)
    slot.work("add", "README.md")
    slot.work("commit", "-q", "--no-edit")
    git_integration.close_session(merge_id, "done")
