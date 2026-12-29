"""Seed generators of the flow/workflow tests: Git projects, documents, approval jobs, rejection history, AI run leases,
group worktrees with measurable changes and disposed Flows.

    from testkit.seed import flow_workflow
    checkout = flow_workflow.connect_git(project, git_remote("feature-branch"))   # base branch main
    flow = seed.flows.create_flow(project)                                        # pins ``main`` as its work base
    flow_workflow.start_group_branch(flow, checkout)                              # the Flow's worktree branch exists
    worktree = flow_workflow.start_worktree(project, flow, checkout)              # a real worktree, floor verified
    flow_workflow.leave_change(worktree, "notes.txt")                             # a file nobody reported
    flow_workflow.report_changes(flow, owner, ["notes.txt"])                      # a TR that reports it
    lease = flow_workflow.hold_flow(flow)                                         # an AI run holds the Flow
    flow_workflow.reject(client, document, "reason")                              # the review reject route
    flow_workflow.dispose(flow)                                                   # the product's Flow disposal

The project's base checkout is a copy of the remote's working clone, so it holds the local branches of the shape
(``main``, ``feature/v0.2.0``) and the remote-tracking ones (``remote-only``). A group worktree is made by
``git worktree add`` in that checkout and registered in the ledger the way a started Flow has it; the floor is recorded by
the product's own ``record_fork``. A lease is made through the lease repository the invoke engine admits runs with, so the
mutation policy of the server refuses a person's change of the Flow exactly as it does while a run is starting.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path


def connect_git(project: dict, remote, *, base_branch: str = "main") -> Path:
    """Enable Git for ``project`` through the config service and put its base checkout in the test's storage.

    Returns the checkout path. Create Flows afterwards: a new Flow in a Git project pins the base branch as its work base.
    """
    from flowgate.infra.git import config as git_config
    from flowgate.infra.storage import paths
    from testkit import git

    git_config.save_config(project["project_id"], {
        "repo_url": f"file://{remote.url}", "provider": "generic", "base_branch": base_branch, "enabled": True})
    checkout = paths.src_root(project["project_name"], base_branch)
    checkout.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(remote.seed, checkout)
    git.run(["fetch", "origin"], checkout)
    return checkout


def start_group_branch(flow: dict, checkout: Path) -> str:
    """Create the branch the Flow's worktree is made on in ``checkout``, as a started worktree leaves it."""
    from flowgate.delivery.gate.merge import review
    from testkit import git

    name = review.worktree_branch_name(flow["project_id"], flow.get("module") or "none", flow["group_id"])
    git.run(["branch", name], checkout)
    return name


def set_group_status(flow: dict, status: str) -> None:
    """Put the Flow in ``status`` (``draft``, ``in_progress``, ``clarifying``, ``approved``, ``closed``) directly."""
    from flowgate.workspace.project.repository import groups

    groups.update(flow["group_id"], {"status": status})


def filed_document(flow: dict, owner: dict, *, type_code: str = "N", body: str = "# Body\n\nSome text.\n",
                   doc_review_status: str | None = None, **fields) -> dict:
    """A document of ``flow`` with a stored body file (needs the ``storage_root`` fixture), as approval reads it.

    ``doc_review_status`` is set on the row after it is made; ``fields`` go to the document service unchanged.
    """
    from flowgate.flow.card.documents import repository
    from flowgate.infra.storage import paths
    from flowgate.workspace.document.core import service
    from flowgate.workspace.document.repository import documents
    from flowgate.workspace.project.numbering import service as numbering

    flow_id, project_id = flow["group_id"], flow["project_id"]
    module = flow.get("module") or "none"
    code = numbering.reserve_document(group_id=flow_id, doc_type=type_code, module=module)
    path = paths.document_path(project_id=project_id, group_code=flow_id, doc_code=code, filename="document.md",
                               module=module, branch=repository.project_branch(project_id))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    created = service.create_document({
        "doc_id": f"{flow_id}.{code}", "project_id": project_id, "module": module, "group_id": flow_id,
        "type_code": type_code, "seq": int(code.split("-", 1)[0]), "title": f"{type_code} document", "status": "draft",
        "owner_id": owner["user_id"], "file_path": paths.to_storage_relative(path, project_id), **fields,
    }, actor_user_id=owner["user_id"])
    if doc_review_status is not None:
        created = documents.update(created["doc_id"], {"doc_review_status": doc_review_status})
    return created


def crowd(flow: dict, owner: dict, count: int = 200) -> None:
    """File ``count`` approved memos in ``flow``, all changed later than every other document of it (no stored body)."""
    from flowgate.infra.db.connection import get_store
    from flowgate.workspace.document.repository import documents

    flow_id, later = flow["group_id"], "2999-01-01T00:00:00+09:00"
    with get_store().transaction():
        for seq in range(5001, 5001 + count):
            documents.create({
                "doc_id": f"{flow_id}.{seq}-M", "project_id": flow["project_id"], "module": flow.get("module") or "none",
                "group_id": flow_id, "type_code": "M", "seq": seq, "title": "Memo", "owner_id": owner["user_id"]})
        get_store()._execute(
            "UPDATE documents SET doc_review_status = 'approved', updated_at = ? WHERE group_id = ? AND seq > 5000",
            [later, flow_id])


def decide(client, root: dict, types: tuple = ("T",), *, doc_class: str = "R"):
    """Decide the workflow of ``root`` through the decide route; each type gets its report step automatically."""
    steps = [{"id": number, "type": code, "label": f"Step {code}"} for number, code in enumerate(types, start=1)]
    return client.post(f"/api/v1/workflow/{root['doc_id']}/decide", json={"doc_class": doc_class, "sequence": steps})


def stored_document(doc_id: str) -> dict:
    """The stored row of a document, read as the server reads it."""
    from flowgate.workspace.document.repository import documents

    return documents.get_by_id(doc_id)


def set_document_status(document: dict, status: str) -> None:
    """Put the document in ``status`` directly, as a competing request that already committed would leave it."""
    from flowgate.workspace.document.repository import documents

    documents.update(document["doc_id"], {"status": status})


def set_review_status(document: dict, review_status: str) -> None:
    """Put the document in ``doc_review_status`` ``review_status`` directly (``rejected``, ``approved``, ...)."""
    from flowgate.workspace.document.repository import documents

    documents.update(document["doc_id"], {"doc_review_status": review_status})


def set_work_base(flow: dict, ref: str) -> None:
    """Store ``ref`` as the work base of the Flow directly, as a competing change that already committed would."""
    from flowgate.workspace.project.repository import groups

    groups.update_work_base_ref(flow["group_id"], ref)


def approval_job(flow: dict, document: dict, state: str = "freezing") -> dict:
    """The approval job (``final_approval_publish``) of ``document``, made through the job store as a final approval makes it.

    ``freezing``: just born, the approval request still holds its lease (it can be neither cancelled nor re-judged);
    ``waiting``: parked as ``blocked`` before the freeze (it can be cancelled);
    ``recovery``: parked as ``recovery_required`` (it can be re-judged or discarded);
    ``failed``: ended, nothing can be done to it any more.
    Returns the stored job row.
    """
    from flowgate.delivery.gate.jobs import store
    from flowgate.delivery.gate.publish import approval

    request = {"doc_id": document["doc_id"], "doc_revision_no": document.get("revision_no") or 0,
               "git_action": "merge", "target_branch": None, "commit_title": None, "group_id": flow["group_id"]}
    created = store.create_or_get_job(approval.KIND, flow["project_id"], request, group_id=flow["group_id"],
                                      payload={"doc_id": document["doc_id"], "git_action": "merge"})
    assert created.ok and created.ctx is not None, created
    if state == "waiting":
        store.finish_run(created.ctx, store.RunResult(store.BLOCKED, blocked_domain="G", blocked_lock_key="G:busy",
                                                      blocked_holder="another-job", blocked_operation="merge"))
    elif state == "recovery":
        store.finish_run(created.ctx, store.RunResult(store.RECOVERY, code="needs_judgement"))
    elif state == "failed":
        store.finish_run(created.ctx, store.RunResult(store.PERMANENT, code="publish_refused"))
    return store.get_job(created.job["job_id"])


def provision_job(flow: dict) -> dict:
    """An active worktree-provision job of the Flow: registered, no worker has claimed it yet."""
    from flowgate.delivery.gate.jobs import store

    created = store.create_or_get_job("worktree_provision", flow["project_id"],
                                      {"group_id": flow["group_id"], "group_generation": 1},
                                      group_id=flow["group_id"], wake=False)
    assert created.ok, created
    return created.job


# --- rejection history ---


def reopen(document: dict) -> None:
    """Put the document back to ``pending_review``, as a re-review after a revision leaves it."""
    from flowgate.workspace.document.repository import documents

    documents.update(document["doc_id"], {"doc_review_status": "pending_review"})


def history_of(document: dict) -> list:
    """The stored ``rejection_history`` of the document, parsed."""
    from flowgate.workspace.document.repository import documents

    raw = documents.get_by_id(document["doc_id"]).get("rejection_history")
    return json.loads(raw) if raw else []


def reject(client, document: dict, comment: str) -> dict:
    """Reject ``document`` through the review reject route and return the newest rejection item."""
    response = client.post(f"/api/v1/documents/{document['doc_id']}/review_transitions/reject", json={"comment": comment})
    assert response.status_code == 200, response.text
    return history_of(document)[-1]


def store_history(document: dict, items: list) -> None:
    """Make ``document`` rejected with exactly ``items`` as its history (the latest reason follows the last item)."""
    from flowgate.workspace.document.repository import documents

    last = items[-1].get("reason") if items and isinstance(items[-1], dict) else None
    documents.update(document["doc_id"], {
        "doc_review_status": "rejected", "rejection_reason": last, "rejection_history": json.dumps(items)})


# --- AI run leases and extra branches ---


def hold_flow(flow: dict, run_id: str = "aiv_20260101_000001") -> dict:
    """The lease an admitted AI run holds on ``flow``; the run is unknown to the engine unless ``ai_runs.add`` made it."""
    from flowgate.ai.invoke.repository import group_ai_leases

    lease = group_ai_leases.acquire(group_id=flow["group_id"], project_id=flow["project_id"], run_id=run_id,
                                    chain_id=None, action_scope="new", worker_identity=None)
    assert lease is not None and lease["run_id"] == run_id, lease
    return lease


def lease_of(flow: dict) -> dict | None:
    """The lease on ``flow`` as the repository answers it, ``None`` when no AI run holds the Flow."""
    from flowgate.ai.invoke.repository import group_ai_leases

    return group_ai_leases.get_active(flow["group_id"])


def add_branch(checkout: Path, name: str, start: str = "main") -> str:
    """Create the local branch ``name`` at ``start`` in the base checkout (a branch a Flow may take as its work base)."""
    from testkit import git

    git.run(["branch", name, start], checkout)
    return name


# --- group worktrees, reported changes and disposal ---


def start_worktree(project: dict, flow: dict, checkout: Path) -> Path:
    """Give ``flow`` a real group worktree on its work base ``main`` and record its work-base floor as verified."""
    from flowgate.delivery.gate.merge import review
    from flowgate.delivery.gate.repository import git_integration as ledger
    from flowgate.infra.git.base import scope
    from flowgate.infra.storage import paths
    from testkit import git

    branch = review.worktree_branch_name(flow["project_id"], flow.get("module") or "none", flow["group_id"])
    worktree = paths.src_root(project["project_name"], branch)
    worktree.parent.mkdir(parents=True, exist_ok=True)
    git.run(["worktree", "add", "-b", branch, str(worktree), "main"], checkout)
    ledger.register_worktree(flow["group_id"], flow["project_id"], branch)
    work_base_ref = review.resolve_group_work_base_ref(flow["project_id"], flow["group_id"])
    recorded = scope.record_fork(flow["project_id"], flow["group_id"], worktree, start_ref="HEAD",
                                 work_base_ref=work_base_ref)
    assert recorded["work_base_state"] == "verified", recorded
    return worktree


def leave_change(worktree: Path, name: str, text: str = "changed\n") -> str:
    """Write the file ``name`` into the worktree, as an uncommitted new file a worker left there. Returns ``name``."""
    (worktree / name).write_text(text, encoding="utf-8")
    return name


def record_unverified(flow: dict, reason: str = "fork_ambiguous") -> None:
    """Replace the Flow's recorded floor with an unverified one (``reason`` is the evidence the answer names)."""
    from flowgate.delivery.gate.repository import git_integration as ledger

    ledger.set_work_base_record(flow["group_id"], work_base_sha=None, work_base_sync_sha=None, state="unverified",
                                evidence={"reason": reason})


def report_changes(flow: dict, owner: dict, changed: list[str], *, type_code: str = "TR") -> dict:
    """An approved report document of ``flow`` whose stored work-scope verdict lists ``changed`` as reported."""
    from flowgate.workspace.document.repository import documents

    report = filed_document(flow, owner, type_code=type_code, doc_review_status="approved")
    meta = {"tr_scope": {"verdict": "pass", "reported": {"count": len(changed), "items": list(changed)}}}
    return documents.update(report["doc_id"], {"meta": json.dumps(meta)})


def dispose(flow: dict) -> None:
    """Dispose the Flow through the product's disposal: the file-less discard document that marks a group as disposed."""
    from flowgate.workspace.document.workflow import process

    result = process.dispose_group(flow["group_id"], reason_option="other", reason_detail="Dropped by the test")
    assert result.get("status") == "success", result


def stored_job(job: dict) -> dict:
    """The stored row of an approval job, read as the server reads it."""
    from flowgate.delivery.gate.jobs import store

    return store.get_job(job["job_id"])


# --- successions, Git checkouts that are broken and test documents ---


def succeed_root(root: dict, live: dict) -> None:
    """Make ``root`` a root that an R/B succession handed over to ``live`` (the live root of the same Flow).

    The old root stays readable as history; the marks are the ones a conversion leaves on it.
    """
    from flowgate.workspace.document.repository import documents

    mark = {"mode": "succession", "doc_id": live["doc_id"]}
    documents.update(root["doc_id"], {"superseded_by": live["doc_id"], "meta": json.dumps({"converted_to": mark})})


def convert_root(client, flow: dict, owner: dict, root: dict, new_type: str) -> dict:
    """Convert ``root`` (it needs a stored body) through the root-type route of an unassigned Flow; returns the new root.

    An approved memo that points at ``root`` is filed first: a root with a child document stays as history.
    """
    filed_document(flow, owner, type_code="M", doc_review_status="approved", target_id=root["doc_id"])
    response = client.patch(f"/api/v1/documents/{root['doc_id']}/root-type", json={"new_type": new_type})
    assert response.status_code == 200, response.text
    live = response.json()["data"]
    assert stored_document(root["doc_id"])["superseded_by"] == live["doc_id"], response.text
    return live


def add_blob_branch(checkout: Path, name: str = "blob-branch") -> str:
    """A local branch ref in the base checkout that names a file instead of a commit, so it never resolves to a commit.

    ``git branch`` refuses such a ref, so the ref file is written directly (``update-ref`` would refuse it too).
    """
    from testkit import git

    tracked = git.run(["ls-files"], checkout).splitlines()[0]
    blob = git.run(["hash-object", "-w", tracked], checkout)
    (checkout / ".git" / "refs" / "heads" / name).write_text(blob + "\n", encoding="utf-8")
    return name


def remove_checkout(checkout: Path) -> None:
    """Remove the project's base checkout from the test's storage (Git stays enabled in the project's settings)."""
    shutil.rmtree(checkout)


SPEC_TS = """---
test_contract_version: 2
---
# Login specification

## Test Specification

### TC-001: A valid login opens the session
- category: normal
- requirement: R0001 sec 1
- execution_mode: manual
- required: true
- precondition: An account exists.
- input: A correct password.
- procedure: Sign in with the account.
- expected: The session opens.
- check_points: The session cookie is set.
"""


def spec_report_pair(flow: dict, owner: dict) -> tuple[dict, dict]:
    """A specification TS with one required case that no run has answered, and its test report (TSR) pending review.

    The TSR points at the TS through ``target_id``, which is how the test gate finds the specification.
    """
    spec = filed_document(flow, owner, type_code="TS", body=SPEC_TS, doc_review_status="pending_review")
    report = filed_document(flow, owner, type_code="TSR", doc_review_status="pending_review", target_id=spec["doc_id"])
    return spec, report
