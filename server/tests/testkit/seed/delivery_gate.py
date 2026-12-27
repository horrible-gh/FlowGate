"""Git integration for the delivery/gate tests: a project connected to a real bare repository.

    from testkit.seed import delivery_gate
    delivery_gate.connect_git(project, git_remote())   # config saved, base checkout cloned
    delivery_gate.open_worktree(flow)                  # the Flow's branch and worktree
    delivery_gate.gate_flow(flow, user)                # a confirmed revision R (bound root) -> gate
    delivery_gate.job_worker(); delivery_gate.run_job(job_id)   # one Runner claim of a queued job
    delivery_gate.card_merge_conflict(worktree_flow)   # a card's merge stopped on a conflict, its session open

The builders call the gate's own service functions; they need ``store`` and ``storage_root``.
"""
from __future__ import annotations


def repo_url(remote) -> str:
    """The ``file://`` URL the config validation accepts for a local bare repository."""
    return f"file://{remote.url}"


def connect_git(project: dict, remote, *, base_branch: str = "main", provision: bool = True) -> dict:
    """Save an enabled Git config for ``project`` and (by default) clone its base checkout."""
    from flowgate.delivery.gate.merge import review as git_service

    project_id = project["project_id"]
    git_service.save_config(project_id, {
        "repo_url": repo_url(remote), "base_branch": base_branch, "enabled": True,
    })
    if provision:
        result = git_service.provision_manual(project_id)["result"]
        if result["status"] in ("failed", "blocked"):
            raise AssertionError(f"base provisioning failed: {result}")
    return git_service.get_config_view(project_id)["config"]


def base_checkout(project: dict, branch: str = "main"):
    """Path of the project's base checkout (what provisioning cloned)."""
    from flowgate.delivery.gate.merge import review as git_service

    return git_service.src_root(project["project_name"], branch)


def open_worktree(flow: dict) -> dict:
    """Create the Flow's branch and worktree the way a first card run does; return its state row."""
    from flowgate.delivery.gate.merge import review as git_service
    from flowgate.infra.git.worktree import service as worktree

    outcome = worktree.ensure_worktree(flow["project_id"], flow.get("module") or "none", flow["group_id"],
                                       trigger="test")
    state = git_service.db_git.get_state(flow["group_id"])
    if outcome != "ok" or not state or not state.get("worktree_registered"):
        raise AssertionError(f"worktree not created: {outcome} {state}")
    return state


def worktree_path(flow: dict, state: dict):
    """Folder of the Flow's worktree."""
    from flowgate.delivery.gate.merge import review as git_service
    from flowgate.workspace.project.repository import projects

    project = projects.get_by_id(flow["project_id"])
    return git_service.src_root(project["project_name"], state["branch"])


def work_folder(flow: dict):
    """The work folder of a Flow whose branch exists (``open_worktree``)."""
    from flowgate.delivery.gate.merge import review as git_service
    from flowgate.infra.storage import paths
    from flowgate.workspace.project.repository import projects

    project = projects.get_by_id(flow["project_id"])
    return paths.flow_work_dir(project["project_name"], git_service.db_git.get_state(flow["group_id"])["branch"])


TEMP_REPORT = "temp-dirs.json"
TEMP_SCRIPT = (
    "import json, os, sys, tempfile\n"
    "from pathlib import Path\n"
    "found = [tempfile.gettempdir(), *(os.environ[name] for name in ('TMPDIR', 'TMP', 'TEMP'))]\n"
    f"Path('{TEMP_REPORT}').write_text(json.dumps(found))\n"
    "sys.exit(int(sys.argv[1]))\n"
)


def write_temp_script(folder) -> str:
    """Write a script into ``folder`` that stores the temp folders it sees and ends with its argument as exit code."""
    (folder / "temp_dirs.py").write_text(TEMP_SCRIPT, encoding="utf-8")
    return "temp_dirs.py"


def reported_temp_dirs(folder) -> set[str]:
    """The temp folders the script of ``write_temp_script`` saw when it ran in ``folder``."""
    import json

    return set(json.loads((folder / TEMP_REPORT).read_text(encoding="utf-8")))


def root_document(flow: dict, owner: dict, *, review_status: str | None = None) -> dict:
    """The Flow's requirement root (an ``R`` document); ``review_status="wf_done"`` is its final approval."""
    from flowgate.workspace.document.repository import documents as stored
    from testkit.seed import documents

    root = documents.create_document(flow, owner, type_code="R", title="Requirement")
    if review_status is not None:
        root = stored.update(root["doc_id"], {"doc_review_status": review_status}) or root
    return root


def gate_flow(flow: dict, user: dict) -> dict:
    """Confirm the revision ``R -> gate`` of ``flow``, its R card bound to a new root document.

    Returns ``{"root": node key, "gate": node key, "root_doc": doc id}``. A run of it starts with the root
    done and waits at the open gate.
    """
    from flowgate.flow.graph.engine import graph_service
    from flowgate.flow.graph.engine.nodes import confirm
    from flowgate.flow.graph.model import draft_request
    from flowgate.flow.graph.store import definition_store

    root = root_document(flow, user)
    current = definition_store.draft(flow["group_id"])
    request = draft_request.parse_draft({
        "draft_version": current["draft_version"] if current else 0,
        "nodes": [{"client_key": "tmp_r", "node_type": "document", "doc_type": "R", "label": "R"},
                  {"client_key": "tmp_g", "node_type": "gate", "label": "Gate"}],
        "edges": [{"client_key": "tmp_e1", "source": "tmp_r", "target": "tmp_g"}],
    })
    if request.errors:
        raise AssertionError(f"invalid draft request: {request.errors}")
    saved = graph_service.save_draft(flow, user["user_id"], request, None)
    version = definition_store.draft(flow["group_id"])["draft_version"]
    confirm.confirm_revision(flow, user["user_id"], version, definition_store.latest_revision_no(flow["group_id"]),
                             None)
    keys = saved["key_map"]
    return {"root": keys["tmp_r"], "gate": keys["tmp_g"], "root_doc": root["doc_id"]}


def job_worker() -> str:
    """Make this process a server instance that runs gate jobs (what server start does); return its id."""
    from flowgate.delivery.gate.decisions.publish import job
    from flowgate.infra.git.locks import instance_registry

    job.install()
    return instance_registry.register()


def run_job(job_id: str) -> dict:
    """One Runner claim and run of a queued job (``job_worker`` first); return the job row after it."""
    from flowgate.delivery.gate.jobs import runner, store

    claim = runner.try_claim(job_id)
    if claim is None:
        raise AssertionError(f"job not claimable: {store.get_job(job_id)}")
    runner.execute(claim)
    return store.get_job(job_id)


def card_merge_conflict(worktree_flow: dict, name: str = "shared.txt") -> dict:
    """A card's result merged into the Flow's worktree that stopped on ``name``, kept as the Flow's open
    ``graph_attempt_merge`` session. Returns ``{"merge_id", "name", "result"}`` (``result``: the merged commit)."""
    import contextlib

    from flowgate.delivery.gate.merge import conflict
    from testkit import git

    root, branch = worktree_flow["path"], worktree_flow["branch"]

    def commit_text(text: str) -> str:
        (root / name).write_text(text, encoding="utf-8")
        git.run(["add", "-A"], root)
        git.run(["commit", "-m", text.strip()], root)
        return git.run(["rev-parse", "HEAD"], root)

    git.run(["checkout", "-b", "card-result"], root)
    result = commit_text("card\n")
    git.run(["checkout", branch], root)
    commit_text("flow\n")
    with contextlib.suppress(AssertionError):       # git exits non-zero on the conflict
        git.run(["merge", "--no-ff", "card-result"], root)
    session = conflict.open_tr_conflict_session(
        {"wt_path": root}, kind="graph_attempt_merge", group_id=worktree_flow["group_id"], ledger_row_id=0, doc_id="",
        doc_code="", target_sha=result, original_sha=None, subject="Merge card result", body="")
    if session is None:
        raise AssertionError("the conflict was not kept as a session")
    return {"merge_id": session["merge_id"], "name": name, "result": result}


def merge_session(flow: dict) -> int:
    """An open merge session of ``flow`` without conflict files, its worktree only recorded; return its ``merge_id``."""
    from flowgate.delivery.gate.repository import git_integration

    git_integration.register_worktree(flow["group_id"], flow["project_id"], "flow-branch")
    return git_integration.create_session(flow["group_id"], [])


def merge_session_status(merge_id: int) -> str:
    """``open``, ``done`` or ``aborted``."""
    from flowgate.delivery.gate.repository import git_integration

    return git_integration.get_session(merge_id)["status"]


def remote_commit(remote, branch: str, name: str, text: str) -> str:
    """Another writer moves the remote's ``branch`` ahead from the seed clone; return its new tip."""
    remote.git("fetch", "origin")
    remote.git("checkout", "-B", branch, f"origin/{branch}")
    (remote.seed / name).write_text(text, encoding="utf-8")
    remote.git("add", name)
    remote.git("commit", "-m", f"remote {name}")
    remote.git("push", "origin", branch)
    return remote.git("rev-parse", "HEAD")
