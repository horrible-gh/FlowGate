"""The operation job kinds and the meaning fields of their requests, the job and lease ids, the store's errors and
the run result classes.

Split out of ``store.py``, which imports every name here back, so ``flowgate.delivery.gate.jobs.store`` still
exports them. ``store`` is on an import-time cycle: this module must not import it, and it imports nothing of the
server at module level.
"""
from __future__ import annotations

import hashlib
import json
import secrets
from dataclasses import dataclass
from typing import Optional

KINDS = ("final_approval_publish", "branch_merge_publish", "worktree_provision",
         "worktree_cleanup", "base_publish", "archive_preserve", "archive_restore",
         "archive_purge", "project_provision", "gate_publish", "gate_cleanup", "git_execution",
         "source_card_create")
FREEZE_KINDS = frozenset(("final_approval_publish",))

# (operation job): ``gate_publish`` is one confirm gate decision's Git apply, archive
# and completion. Its request key is the decision id (never a client key), so a decision has at most one job and a
# decision's key can never be reused. It has no freeze phase and, until the gate card installs its executor, no
# executor: the runner never claims it. A gate job ends ``succeeded`` or ``cancelled``; why it was cancelled is told by
# the job's ``phase_note``: a cancel with no external effect, or a recovery abandon. A finished job is never resumed
# (I5), and ``recovery_required`` is an unfinished job (it holds the gate until it is resolved).
GATE_PUBLISH = "gate_publish"
GATE_CANCEL_NO_EFFECT = "no_effect_canceled"
GATE_CANCEL_ABANDONED = "recovery_abandoned"
GATE_CANCEL_REASONS = (GATE_CANCEL_NO_EFFECT, GATE_CANCEL_ABANDONED)
# (end cleanup, migration 161): ``gate_cleanup`` is the end cleanup of a Flow's
# group slot after its run completed - its own job, so a lock wait, a crash or a restart resumes it at its recorded
# step. Its key is a fresh cleanup id per completion (one job per completion, made in the completion's transaction).
GATE_CLEANUP = "gate_cleanup"
# ``source_card_create`` makes the card of source changes no card made (a chat's work, a pull of the upstream branch):
# one job for one card. ``origin_id`` is what changed the source (``chat``: the AI run, ``base_pull``: the work base log
# entry of a pull by button). One chat run can leave several cards (work, a pull, work again), so ``start_head``, where
# the branch stood before the card's first commit, is part of the key too: it differs for each card of a run and is the
# same however often that card is asked for. ``end_head`` is the card's last commit and ``card`` what it is
# (``chat_work`` / ``base_pull``), both as judged when the run ended; the same key with another of them is refused.
# A pull's job is stored in the transaction that records the pull. A chat run stores one job first, before anything of
# its commits is read: ``origin`` and ``card`` are ``chat_range``, ``start_head`` and ``end_head`` are where the branch
# stood when the run started and ended (null: it could not be told), and its work is to ask for the jobs of the cards.
# The executor is ``flow.graph.run.source_card.job``: it never ends a job ``failed``.
SOURCE_CARD_CREATE = "source_card_create"
SOURCE_CARD_PULL = "base_pull"          # ``origin`` and ``card`` of a pull by button

# Meaning fields per kind — requester and time excluded (L 2.13.1).
_CANONICAL_FIELDS = {
    "git_execution": ("group_id", "scope", "target_branch", "message", "provider_id", "paths", "all", "resume_from", "commit_remaining"),
    "final_approval_publish": ("doc_id", "doc_revision_no", "git_action", "target_branch",
                               "commit_title", "group_id"),
    "worktree_provision": ("group_id", "group_generation"),
    "worktree_cleanup": ("group_id", "reason", "group_generation"),
    "branch_merge_publish": ("branch_merge_attempt_id",),
    "base_publish": ("project_id", "action", "source_identity"),
    "archive_preserve": ("archive_id", "action_seq"),
    "archive_restore": ("archive_id", "action_seq"),
    "archive_purge": ("archive_id", "action_seq"),
    "project_provision": ("project_id", "config_generation"),
    "gate_publish": ("decision_id", "group_id", "run_id", "node_key"),
    "gate_cleanup": ("group_id", "run_id", "cleanup_nonce"),
    "source_card_create": ("group_id", "origin", "origin_id", "start_head", "end_head", "card"),
}


class JobProgramError(RuntimeError):
    """A caller broke the store's contract (not a runtime race)."""

    def __init__(self, code: str, **details):
        super().__init__(code)
        self.code = code
        self.details = details


class LeaseLost(Exception):
    """The job is no longer ours. Write nothing, release locks, stop (L 2.15)."""


def new_job_id() -> str:
    return "opj_" + secrets.token_hex(13)       # 30 chars (DB §2.3 job_id)


def new_lease_token() -> str:
    return "lt_" + secrets.token_hex(16)        # 35 chars (DB §2.3 lease_token)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _canonical_json(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _json_or_none(value) -> Optional[str]:
    if value is None or isinstance(value, str):
        return value
    return _canonical_json(value)


def _normalize_branch(name) -> Optional[str]:
    if name is None:
        return None
    name = str(name).strip()
    return name[len("refs/heads/"):] if name.startswith("refs/heads/") else name


def _require(kind: str, req: dict, *names: str) -> list:
    missing = [n for n in names if req.get(n) in (None, "")]
    if missing:
        raise JobProgramError("request_key_required", kind=kind, missing=missing)
    return [str(req[n]) for n in names]


def fingerprint(kind: str, project_id: str, req: dict) -> str:
    """sha256 of the kind's meaning fields as canonical JSON (sorted keys, no spaces, UTF-8)."""
    fields = {}
    for name in _CANONICAL_FIELDS[kind]:
        value = project_id if name == "project_id" else req.get(name)
        if name == "target_branch":
            value = _normalize_branch(value)
        fields[name] = value
    return _sha256_hex(_canonical_json(fields))


SUCCESS = "success"
BLOCKED = "blocked"
TRANSIENT = "transient"
UNKNOWN = "unknown"
PERMANENT = "permanent"
HANDOFF = "handoff"
RECOVERY = "recovery"


@dataclass
class RunResult:
    cls: str
    code: Optional[str] = None
    result: object = None
    db_finalize_only: bool = False
    blocked_domain: Optional[str] = None
    blocked_lock_key: Optional[str] = None
    blocked_holder: Optional[str] = None
    blocked_operation: Optional[str] = None
