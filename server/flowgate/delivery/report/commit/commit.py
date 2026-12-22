"""TR commit point service.

A TR document being approved is the moment its work becomes history: this service is
called right after the approval transition has committed, decides whether that TR gets
a commit in the group worktree, makes it, and writes one ledger row either way.

Three rules run through every function here.

1. **The approval never fails because of git.** Nothing in this module raises: git
   disabled, no worktree, the lock held by a finalize, a broken commit — each one is a
   ``skipped_reason`` string in the returned payload and a ``no_commit`` ledger row, and
   the caller's approval stands. Uncommitted work is never lost
   either — it stays in the worktree for the next TR commit or the finalize absorb.
2. **The commit scope is the worktree, not the document's reported list.** ``## Changed files``
   is prose a worker wrote; trusting it would silently hand one TR's file to the next TR's
   commit, and a later rewind would then revert somebody else's work. The list
   is still used — as a *comparison*, reported back as ``reported_diff`` so the screen can
   warn — but never as a filter.
3. **A TR that changed nothing gets a row, not a commit.** An empty anchor commit would
   break finalize's "a group that did nothing is discarded" branch, while a
   missing row would make "nothing to cancel" indistinguishable from "the commit could
   never be attempted" at rewind time.
"""
from __future__ import annotations

import logging
from typing import Any, Iterable, Optional

from flowgate.workspace.document.repository import documents as db_docs
from flowgate.delivery.gate.repository import git_integration as db_git
from flowgate.delivery.report.repository import tr_commit_ledger as db_ledger
from flowgate.delivery.report.repository import tr_history_recovery as db_recovery
from flowgate.infra.db.connection import get_store
from flowgate.delivery.gate.merge import review as git_service
from flowgate.delivery.report.commit import scope as tr_scope_service
from flowgate.infra.storage import paths as storage_paths

_log = logging.getLogger(__name__)

TR_TYPE_CODE = "TR"

# artifact_list_max — the same cap the finalize result already uses. the plan
# spells the number "20" while calling it "same as the finalize list cap"; the finalize cap is
# 200 (git_service.FINALIZE_ARTIFACT_LIST_MAX), so the shared-cap intent both documents
# state is what is implemented, and the count is always exact regardless of the cap.
ARTIFACT_LIST_MAX = git_service.FINALIZE_ARTIFACT_LIST_MAX

# panel_commit_list_max — how many rows the Git status panel shows before it
# folds the rest into "N more". The response never truncates silently: the total travels
# with the list ("no silent truncation").
PANEL_COMMIT_LIST_MAX = 20


def doc_code(doc: Optional[dict]) -> str:
    """``{seq:04d}-{TYPE}`` — the plan's short code, assembled from the document of the
    moment. Never stored (seq moves when the workflow is edited, the design K9)."""
    if not doc:
        return ""
    seq = doc.get("seq")
    type_code = (doc.get("type_code") or "").upper()
    if seq is None or not type_code:
        return str(doc.get("doc_id") or "")
    return f"{int(seq):04d}-{type_code}"


def _tr_commit_type(group_id: Optional[str]) -> str:
    """TR source changes use fix/feat even when an R group has no design doc."""
    if not group_id:
        return "chore"
    try:
        # The query returns creation order, as in derive_commit_type(). Only the
        # first B/R root matters here; finalize's design-document rule does not.
        for root in db_docs.get_documents_by_group_id(group_id):
            root_type = (root.get("type_code") or root.get("type") or "").upper()
            if root_type in ("B", "R"):
                return "fix" if root_type == "B" else "feat"
    except Exception:
        # Metadata failure must never fail an approval.
        pass
    return "chore"


def commit_subject(doc: dict) -> str:
    """Use an ASCII draft, or a typed fallback identifying the TR and group.

    Conventional drafts are preserved. Other valid drafts receive the TR-only
    root type. Missing, non-ASCII and oversized drafts use a deterministic
    fallback without translation; finalize and chat type rules are unchanged.
    """
    draft = git_service.normalize_subject(doc.get("commit_message"))
    if draft and draft.isascii() and len(draft) <= git_service.COMMIT_SUBJECT_MAX:
        if git_service.is_conventional_subject(draft):
            subject = draft
        else:
            subject = git_service.conventional_subject(
                _tr_commit_type(doc.get("group_id")), draft,
            )
    else:
        code = git_service.normalize_subject(doc_code(doc))
        group_code = git_service.normalize_subject(
            str(doc.get("group_id") or "").rsplit(".", 1)[-1]
        )
        # Malformed legacy metadata must not leak non-ASCII text into Git.
        code = code if code and code.isascii() else "unknown-TR"
        group_code = group_code if group_code and group_code.isascii() else "unknown"
        subject = git_service.TR_FALLBACK_SUBJECT.format(
            commit_type=_tr_commit_type(doc.get("group_id")),
            doc_code=code, group_code=group_code,
        )
    return git_service.normalize_subject(subject)[:git_service.COMMIT_SUBJECT_MAX]


def _parse_reported(doc: dict) -> Optional[Any]:
    """The TR body's ``## Changed files`` section, parsed once. None when it cannot be read.

    Shared by:func:`_reported_paths` (the commit-scope comparison, the design K2) and
    :func:`_declared_no_source_changes` ('s quiet/warning call) so both read
    the same parse of the same body instead of two file reads disagreeing.
    """
    try:
        raw_path = (doc.get("file_path") or "").strip()
        if not raw_path:
            return None
        path = storage_paths.resolve_storage_path(
            raw_path, doc.get("project_id"), branch=(doc.get("branch") or "main")
        )
        if path is None or not path.is_file():
            return None
        body = path.read_text(encoding="utf-8")
    except Exception:
        _log.warning("tr commit: reading %s failed", doc.get("doc_id"), exc_info=True)
        return None
    return tr_scope_service.parse_reported_files(body)


def _reported_paths(doc: dict) -> Optional[list[str]]:
    """The TR's ``## Changed files`` list, or None when the body cannot be read.

    None and [] are different: an unreadable body must not be reported as "the TR
    declared nothing", which would mark every committed file as unreported.
    """
    parsed = _parse_reported(doc)
    if parsed is None or not parsed.found:
        return None
    return list(parsed.paths)


# skip reasons that mean "git could not even be asked" (project git off,
# no worktree). They stay ``git_inactive``/``no_worktree`` on the wire (the plan's
# closed set is unchanged); only whether the toast is quiet depends on the TR's own
# declaration, since git itself has nothing to say when it never ran.
_CONDITIONALLY_QUIET_SKIP_REASONS = frozenset({"git_inactive", "no_worktree"})
# ``git_service.create_tr_commit`` already proved these two from the real worktree
# diff (no_changes: nothing staged at all; artifacts_only: only tool debris) — no
# document to consult, always quiet.
_ALWAYS_QUIET_SKIP_REASONS = frozenset({"no_changes", "artifacts_only"})


def _declared_no_source_changes(doc: dict) -> bool:
    """True when the TR's own ``## Changed files`` section explicitly says nothing changed.

    Doc-level, so it still answers when git cannot be asked at all (the earlier implementation's "git
    before the gate" case). Used only to demote a git_inactive/no_worktree skip from an
    actionable warning to a quiet one — it never decides what git_service actually
    commits, so module rule 2 (the reported list is never a filter) still holds.
    """
    parsed = _parse_reported(doc)
    return bool(parsed and parsed.found and parsed.declared_none and not parsed.paths)


def _worktree_shows_pending_changes(doc: dict) -> Optional[bool]:
    """A second, git-independent-of-config opinion for the git_inactive/no_worktree
    quiet call (rejection on revision 0 of this TR): the TR's own "없음" declaration
    can be wrong or incomplete, and git_inactive in particular can mean the project's
    git INTEGRATION is off while the group's worktree directory is still sitting on
    disk with real, undeclared edits (R6 — that case must stay a warning).

    Resolves the same worktree path :func:`git_service.create_tr_commit` would have
    used and asks it directly with :func:`git_service.probe_worktree_pending_changes`
    — read-only, no lock, so it cannot race the real commit path.

    Returns ``False`` — not ``None`` — the moment resolution proves no worktree was
    ever assigned to this group at all (no group, no project, no state row, no branch
    on the row, no directory on disk): a worktree is the only place a source edit can
    exist, so a group that never had one, or whose assigned branch has no directory on
    disk, could not possibly be carrying an undeclared change (rejection on revision 3
    of this TR — "make no-work/no-worktree states with no actual commit target
    converge to a quiet no-op"). ``None`` is now reserved for the one case that is genuinely
    unknowable: a directory that *does* exist but git itself cannot answer for it (no
    git binary, not a real repo, a timeout) or an unexpected setup failure — there, and
    only there, the caller still has nothing but the TR's own declaration to fall back
    on, same as before this function existed.

    Deliberately does NOT gate on ``state.worktree_registered`` (rejection on revision
    1 of this TR): ``create_tr_commit`` itself returns ``no_worktree`` both when that
    flag is off AND when it is on but the directory is simply gone, and slot cleanup's
    :func:`~flowgate.delivery.gate.repository.git_integration.unregister_worktree` clears only the
    flag, never ``branch`` — so a stale on-disk worktree for that branch, still full of
    real, undeclared edits, is exactly the case a ``worktree_registered`` gate here
    would hide. Requiring only ``branch`` plus an on-disk directory answers instead of
    trusting the flag: an unregistered slot whose directory is truly gone still resolves
    to ``wt_path.is_dir()`` being False, which is now itself the "no changes" answer.
    """
    group_id = doc.get("group_id")
    if not group_id:
        return False
    try:
        project_id = git_service._project_of_group(group_id)
        if not project_id:
            return False
        state = db_git.get_state(group_id)
        if not state or not state.get("branch"):
            return False
        project_name = git_service._project_name(project_id)
        if not project_name:
            return False
        wt_path = git_service.src_root(project_name, state["branch"])
        if not wt_path.is_dir():
            return False
    except Exception:
        _log.warning(
            "tr commit: worktree pending-changes probe setup failed for %s",
            group_id, exc_info=True,
        )
        return None
    return git_service.probe_worktree_pending_changes(wt_path)


def _is_quiet_skip(skipped_reason: str, doc: dict) -> bool:
    """the single place ReviewActionBar's toast severity is decided.

    Kept server-side on purpose: a client that string-matched ``skipped_reason``
    itself would be exactly the "forced client-only suppression through string matching" the earlier implementation
    forbids.
    """
    if skipped_reason in _ALWAYS_QUIET_SKIP_REASONS:
        return True
    if skipped_reason in _CONDITIONALLY_QUIET_SKIP_REASONS:
        # The worktree is the authoritative signal whenever it can answer, and "no
        # worktree was ever assigned to this group" is itself an answer (False, not
        # unknown) — rejection on revision 3 of this TR: "Git cannot determine whether changes
        # exist" must not be treated as "changes exist"; no-work/no-worktree is itself quiet.
        # A clean or nonexistent tree is quiet even when the TR omitted or malformed
        # Changed Files; pending source changes keep the warning even when the TR
        # incorrectly says "none". Only the genuinely unknowable case — a directory
        # that exists but that git itself cannot answer for — falls back to the
        # declaration, since only there could an unreported real change be hiding.
        pending = _worktree_shows_pending_changes(doc)
        if pending is not None:
            return not pending
        return _declared_no_source_changes(doc)
    return False


def _reported_diff(doc: dict, committed_paths: list[str]) -> dict[str, list[str]]:
    """K2 — what the TR declared vs. what the commit actually carries.

    Advisory only. A mismatch is a warning badge, never a block: the commit already
    happened and the diff is how a human notices a forgotten line in the document.
    """
    reported = _reported_paths(doc)
    if reported is None:
        return {"unreported": [], "missing": []}
    reported_set = set(reported)
    committed_set = set(committed_paths)
    return {
        "unreported": sorted(committed_set - reported_set),
        "missing": sorted(reported_set - committed_set),
    }


def _payload(
    *,
    committed: bool,
    commit: Optional[str],
    subject: Optional[str],
    skipped_reason: Optional[str],
    artifacts: list[str],
    reported_diff: dict[str, list[str]],
    quiet: bool = False,
) -> dict[str, Any]:
    """The the plan ``tr_commit`` object — one shape for all three entry points.

    ``quiet`` is the client's whole toast decision: ``committed`` still
    means success, and ``quiet`` true on a non-commit means "no toast at all", so
    ReviewActionBar never has to re-derive severity from ``skipped_reason`` itself.
    """
    return {
        "committed": committed,
        "commit": commit,
        "subject": subject,
        "skipped_reason": skipped_reason,
        "excluded_artifact_count": len(artifacts),
        "excluded_artifacts": list(artifacts[:ARTIFACT_LIST_MAX]),
        "reported_diff": reported_diff,
        "quiet": quiet,
    }


def on_document_approved(doc_id: str, document: Optional[dict] = None) -> Optional[dict]:
    """The approval hook. Returns the ``tr_commit`` payload, or None for a non-TR.

    None means "this approval was not a TR" — the caller then omits the key entirely so
    every existing non-TR approval response stays byte-identical.

    Called from all three approval entry points (the path route, the RPC route and the
    unmanned inbox auto-approve). It decides for itself whether the document is a TR and
    whether the group has git, so a fourth entry point only ever needs this one line.
    """
    try:
        doc = document if document is not None else db_docs.get_by_id(doc_id)
        if not doc or (doc.get("type_code") or "").upper() != TR_TYPE_CODE:
            return None
        if "commit_message" not in doc:
            # the RPC approval route hands in the
            # transition's result dict, which has no commit_message key at all (unlike
            # a key present with value None, meaning "no draft was submitted"). Re-read
            # the full row so commit_subject() sees the draft instead of every RPC
            # approval silently landing on the fallback subject.
            try:
                refetched = db_docs.get_by_id(doc_id)
            except Exception:
                refetched = None
            if refetched is not None:
                doc = refetched
        group_id = doc.get("group_id")
        if not group_id:
            # No group means no worktree to commit into. Still a TR approval, so the
            # key is present and says why — silence here is what makes a missing
            # commit unexplainable later.
            return _payload(
                committed=False, commit=None, subject=None,
                skipped_reason="git_inactive", artifacts=[],
                reported_diff={"unreported": [], "missing": []},
                quiet=_is_quiet_skip("git_inactive", doc),
            )

        # approval defers Graph history to the attempt's result commit.
        # Do this before every Git/group/ledger gate, including historical attempts.
        from flowgate.flow.graph.store import run_store
        before_commit = None
        authored = run_store.registered_document_attempt(group_id, doc_id)
        if authored:
            # a user_stop attempt never reaches the result merge, so deferring would
            # leave its approved work uncommitted forever. Commit its kept changes now.
            before_commit = _stopped_attempt_apply(authored)
            if before_commit is None:
                return _payload(
                    committed=False, commit=None, subject=None,
                    skipped_reason="graph_attempt_deferred", artifacts=[],
                    reported_diff={"unreported": [], "missing": []}, quiet=True,
                )

        # A Time Machine reopen preserves the original logical TR message as durable
        # ledger metadata, whether it uncommitted the prior round (a plain live rewind)
        # or left it in place because it is merged/pushed history (the earlier change
        # terminal reopen). Reapproval creates a new SHA from the current worktree
        # either way, but reuses that exact subject unless the document now carries an
        # explicit replacement draft.
        subject = commit_subject(doc)
        if not git_service.normalize_subject(doc.get("commit_message")):
            preserved = db_ledger.latest_reopened_subject(group_id, doc["doc_id"])
            if preserved:
                subject = preserved
        outcome = (git_service.create_tr_commit(group_id, subject, before_commit=before_commit)
                   if before_commit else git_service.create_tr_commit(group_id, subject))
        artifacts = list(outcome.get("excluded_artifacts") or [])

        if outcome.get("committed"):
            if outcome.get("commit_sha"):
                # the reflection of this commit, under the card the TR belongs to; never raises.
                from flowgate.delivery.report.reflection import record as reflection
                reflection.record_commit(
                    group_id=group_id, node_key=reflection.node_of_document(group_id, doc["doc_id"]),
                    commit_sha=str(outcome["commit_sha"]), commit_kind="work", doc_id=doc["doc_id"])
            diff = _reported_diff(doc, list(outcome.get("committed_paths") or []))
            _record(
                group_id=group_id, doc_id=doc["doc_id"], outcome=outcome, subject=subject,
            )
            return _payload(
                committed=True, commit=outcome.get("commit"),
                subject=outcome.get("subject") or subject, skipped_reason=None,
                artifacts=artifacts, reported_diff=diff,
            )

        _record(group_id=group_id, doc_id=doc["doc_id"], outcome=outcome, subject=subject)
        skipped_reason = outcome.get("skipped_reason") or "commit_failed"
        return _payload(
            committed=False, commit=None, subject=None,
            skipped_reason=skipped_reason,
            artifacts=artifacts, reported_diff={"unreported": [], "missing": []},
            quiet=_is_quiet_skip(skipped_reason, doc),
        )
    except Exception:
        # DB0008 §4-7: the ledger write lives outside the approval transaction and its
        # failure is swallowed here, exactly like the commit's. An approval that already
        # committed must not be turned into a 500 by its own bookkeeping.
        _log.warning("tr commit hook failed for %s", doc_id, exc_info=True)
        return None


def _stopped_attempt_apply(authored: dict):
    """the ``before_commit`` step for a TR whose authoring attempt was stopped by the user
    (``invalidated`` / ``user_stop``), else None (keep the graph deferral)."""
    attempt_id = (authored or {}).get("attempt_id")
    if not attempt_id:
        return None
    from flowgate.flow.graph.run.execution import workspace
    row = workspace.attempt(attempt_id)
    if not row or row.get("status") != "invalidated" or row.get("invalidated_reason") != "user_stop":
        return None
    return lambda wt_path: _apply_stopped_attempt(row, wt_path)


def on_graph_report_approved(group_id: str, doc_id: str) -> Optional[dict]:
    """the Graph card panel approval (``flow/card/documents/decisions.write``) never ran
    ``on_document_approved``. A TR whose authoring attempt was stopped by the user has no result
    merge left to commit it, so commit its kept changes right at the approval. Every other TR
    stays deferred to its attempt's result merge (returns None). Never raises."""
    try:
        doc = db_docs.get_by_id(doc_id)
        if not doc or (doc.get("type_code") or "").upper() != TR_TYPE_CODE:
            return None
        from flowgate.flow.graph.store import run_store
        authored = run_store.registered_document_attempt(group_id, doc_id)
        if not authored or _stopped_attempt_apply(authored) is None:
            return None
        return on_document_approved(doc_id, doc)
    except Exception:
        _log.warning("stopped attempt commit failed for %s", doc_id, exc_info=True)
        return None


def _apply_stopped_attempt(row: dict, wt_path) -> Optional[str]:
    """Bring a stopped attempt's source into the group worktree: its latest user_stop snapshot
    (``refs/flowgate/preserved/<key>/*``), else its still-kept tree snapshotted with a private
    index. The diff from the group HEAD's merge-base is applied; nothing is applied on a
    conflict. Returns a skip reason or None (go on and commit). Runs under the group lock."""
    from flowgate.infra.git.command import _run_git
    from flowgate.delivery.gate import run_folders
    from flowgate.flow.graph.run.execution import workspace
    from flowgate.delivery.gate.merge.finalize import target as merge_target

    def out(args, cwd, env=None):
        proc = _run_git(args, cwd=cwd, extra_env=env)
        return (proc.stdout or "").strip() if proc.returncode == 0 else None

    key = merge_target.workspace_key(row["attempt_id"])
    with run_folders.temporary(git_service._project_of_group(row["group_id"]), row["group_id"], "stopped") as scratch:
        source = out(["for-each-ref", "--sort=-creatordate", "--count=1", "--format=%(objectname)",
                      workspace.PRESERVED_REF_PREFIX + key], wt_path)
        if not source:
            try:
                _directory, root, _name = workspace.location(row, workspace._project(row))
            except Exception:
                return "stopped_attempt_source_missing"
            if not (root.is_dir() and git_service._worktree_link_ok(root)):
                return "stopped_attempt_source_missing"
            env = {"GIT_INDEX_FILE": str(scratch / "index")}
            head = out(["rev-parse", "HEAD^{commit}"], root)
            if not head or out(["read-tree", head], root, env) is None \
                    or out(["add", "--all", "--", "."], root, env) is None:
                return "stopped_attempt_source_missing"
            tree = out(["write-tree"], root, env)
            source = tree and out(["-c", "user.name=FlowGate", "-c", "user.email=flowgate@localhost",
                                   "commit-tree", tree, "-p", head, "-m",
                                   "Stopped attempt files " + row["attempt_id"]], root)
            if not source:
                return "stopped_attempt_source_missing"
        base = out(["merge-base", "HEAD", source], wt_path)
        if not base:
            return "stopped_attempt_source_missing"
        patch = str(scratch / "stopped.patch")
        if out(["diff", "--binary", "--full-index", "--output=" + patch, base, source], wt_path) is None:
            return "commit_failed"
        if (scratch / "stopped.patch").stat().st_size == 0:
            return None  # nothing changed; the commit step reports no_changes
        if out(["apply", "--check", "--reverse", "--binary", patch], wt_path) is not None:
            return None  # already in the worktree (a re-approval)
        if out(["apply", "--check", "--binary", patch], wt_path) is None:
            _log.warning("stopped attempt %s does not apply to %s", row["attempt_id"], wt_path)
            return "stopped_attempt_conflict"
        if out(["apply", "--binary", patch], wt_path) is None:
            return "stopped_attempt_conflict"
    return None


# ``tr_commit_ledger.skip_reason`` CHECK (migration 086d). Any other reason (a branch merge claim, F132's
# stopped_attempt_*) is stored as ``commit_failed``; without this the INSERT failed and the round left no row.
_LEDGER_SKIP_REASONS = frozenset({
    "no_changes", "artifacts_only", "git_inactive", "no_worktree", "git_busy", "commit_failed",
})


def _record(*, group_id: str, doc_id: str, outcome: dict, subject: str) -> None:
    """One ledger row per approval round, whichever way the commit went."""
    try:
        if outcome.get("committed") and outcome.get("commit_sha"):
            db_ledger.record_commit(
                group_id=group_id, doc_id=doc_id,
                commit_sha=str(outcome["commit_sha"]),
                commit_subject=outcome.get("subject") or subject,
            )
        else:
            reason = outcome.get("skipped_reason") or "commit_failed"
            if reason not in _LEDGER_SKIP_REASONS:
                # The ledger column admits only its closed set (086d CHECK); the payload keeps the exact reason.
                _log.warning("tr commit skipped for %s: %s (ledger row: commit_failed)", doc_id, reason)
                reason = "commit_failed"
            db_ledger.record_no_commit(group_id=group_id, doc_id=doc_id, skip_reason=reason)
    except Exception:
        _log.warning("tr commit ledger write failed for %s", doc_id, exc_info=True)


# ── read models for the two screens ───────────────────────

def _row_view(row: dict, doc: Optional[dict] = None) -> dict[str, Any]:
    """One ledger row as a screen reads it. Short hashes are cut here (introduction);
    the ledger keeps the full 40 characters."""
    sha = row.get("commit_sha")
    cancel = row.get("cancel_commit")
    return {
        "doc_id": row.get("doc_id"),
        "history_track": "tr2" if (doc or row).get("type_code") == "TR2" else "tr",
        "doc_code": doc_code(doc) if doc is not None else _code_from_row(row),
        "state": row.get("state"),
        "commit": sha[:7] if sha else None,
        "subject": row.get("commit_subject"),
        "skipped_reason": row.get("skip_reason"),
        "cancel_commit": cancel[:7] if cancel else None,
        # K11 — two live rows for one step are otherwise indistinguishable.
        # A boolean, not the raw id: the screen says "restored", it does not join.
        "restored": row.get("restored_from_id") is not None,
        # `state` stays 'live' forever (the
        # commit really happened and was never reverted), but a terminal-reopened
        # row is no longer today's live/cancelable commit for this document; the
        # panel must render it as historical, not as the active step.
        "terminal_reopened": row.get("reopened_terminal_at") is not None,
    }


def _code_from_row(row: dict) -> str:
    seq, type_code = row.get("seq"), (row.get("type_code") or "").upper()
    if seq is None or not type_code:
        return str(row.get("doc_id") or "")
    return f"{int(seq):04d}-{type_code}"


def slot_commit_states(doc_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    """``doc_id -> marker state`` for the workflow strip.

    The newest ledger row per document wins — a TR rewound and re-approved shows its
    new commit, not the canceled one. ``no_commit`` rows return nothing at all: a step
    that changed no source stays quiet, which is the point of the marker being absent.
    Never raises — a failed lookup just means no markers, and the strip looks exactly
    as it did before this feature.
    """
    try:
        latest = db_ledger.latest_by_doc(doc_ids)
    except Exception:
        _log.warning("tr commit slot states lookup failed", exc_info=True)
        return {}
    out: dict[str, dict[str, Any]] = {}
    for doc_id, row in latest.items():
        if row.get("state") not in ("live", "canceled"):
            continue
        sha, cancel = row.get("commit_sha"), row.get("cancel_commit")
        out[doc_id] = {
            "state": row.get("state"),
            "commit": sha[:7] if sha else None,
            "subject": row.get("commit_subject"),
            "cancel_commit": cancel[:7] if cancel else None,
            # K11 — the marker comes back to "committed" through the exact same
            # newest-row-wins rule that made it go away; this only lets the hover line
            # say the commit is a restored one rather than a fresh approval.
            "restored": row.get("restored_from_id") is not None,
        }
    return out


def _reapply_pending(rows: list[dict]) -> bool:
    """Is there a canceled commit this group could still put back?

    Computed from the rows already in hand rather than by a second query — this panel
    is where the review pulled an N+1 out, and one more per-slot round trip is
    how that comes back. It answers the same question
    :func:`~flowgate.delivery.report.repository.tr_commit_ledger.reappliable_rows` answers: a canceled
    row with a cancel commit and no newer live row for the same document.

    Bounded by the caller's LIMIT, so on a group with hundreds of rounds this can read
    False while an older row is still restorable. That is the honest direction to be
    wrong in: it hides a button, it never offers one that would do nothing.
    """
    newest_live: dict[str, int] = {}
    for row in rows:
        if row.get("state") != "live":
            continue
        doc_id = row.get("doc_id")
        row_id = int(row.get("id") or 0)
        if row_id > newest_live.get(doc_id, 0):
            newest_live[doc_id] = row_id
    for row in rows:
        if row.get("state") != "canceled" or not row.get("cancel_commit"):
            continue
        if int(row.get("id") or 0) > newest_live.get(row.get("doc_id"), 0):
            return True
    return False


def _last_block(block: Optional[dict]) -> Optional[dict[str, Any]]:
    """The last time the cancel/reapply gate refused this group, with its verdict.

    ``retryable`` is read off the ONE table (:data:`CANCEL_BLOCK_RETRYABLE`) rather than
    re-decided here, so the panel and the result screen can never disagree about whether
    a second press is worth offering.
    """
    reason = (block or {}).get("last_cancel_block_reason")
    if not reason:
        return None
    return {
        "reason": reason,
        "sub": (block or {}).get("last_cancel_block_sub"),
        "at": (block or {}).get("last_cancel_block_at"),
        "retryable": CANCEL_BLOCK_RETRYABLE.get(reason, False),
    }


def _summarize(rows: list[dict], block: Optional[dict] = None) -> dict[str, Any]:
    counts = {"live": 0, "canceled": 0, "no_commit": 0, "terminal_reopened": 0}
    for row in rows:
        # a terminal-reopened row keeps
        # `state = 'live'` (the commit is permanent history) but is no longer the
        # active/cancelable live commit for its document; counting it as `live`
        # here is exactly the miscount the earlier implementation forbids ("latest live marker"
        # must not point at a terminal-reopened C1). It gets its own bucket
        # instead of being dropped, so the panel still accounts for every row.
        if row.get("reopened_terminal_at"):
            counts["terminal_reopened"] += 1
            continue
        state = row.get("state")
        if state in counts:
            counts[state] += 1
    listed = [_row_view(row) for row in rows[:PANEL_COMMIT_LIST_MAX]]
    return {
        **counts,
        "commits": listed,
        "more": max(0, len(rows) - len(listed)),
        # whether the panel may draw [restore the source again] is decided
        # here and sent, not guessed on the screen from the row list.
        "reapply_pending": _reapply_pending(rows),
        "last_block": _last_block(block),
    }


EMPTY_SUMMARY = {
    "live": 0, "canceled": 0, "no_commit": 0, "terminal_reopened": 0, "commits": [], "more": 0,
    "reapply_pending": False, "last_block": None,
    # the parked conflict this group is sitting on, if any. Sent rather than
    # inferred: the panel must not have to guess from a `git_busy` block whether the group
    # is waiting on somebody else's git command or on a conflict of its own.
    "conflict_session": None,
}


def group_commit_summary(group_id: str) -> dict[str, Any]:
    """The Git status panel's per-slot block.

    ``live``/``canceled``/``no_commit`` counts are always exact; ``commits`` carries at
    most PANEL_COMMIT_LIST_MAX rows and ``more`` says how many were folded away, so the
    panel can render "N more" instead of quietly showing a short list.
    """
    try:
        rows = db_ledger.list_by_group(group_id)
        block = db_ledger.blocks_by_group([group_id]).get(group_id)
    except Exception:
        _log.warning("tr commit summary failed for %s", group_id, exc_info=True)
        return dict(EMPTY_SUMMARY)
    return {
        **_summarize(rows, block),
        "conflict_session": git_service.tr_conflict_session(group_id),
    }


def group_commit_summaries(group_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    """:func:`group_commit_summary` for a whole panel in one query.

    Groups with no ledger row are absent from the result; the caller substitutes the
    empty summary, so a group that predates this feature renders exactly as before.
    """
    ids = [g for g in group_ids if g]
    if not ids:
        return {}
    try:
        rows = db_ledger.list_by_groups(ids)
        blocks = db_ledger.blocks_by_group(ids)
    except Exception:
        _log.warning("tr commit summaries failed", exc_info=True)
        return {}
    grouped: dict[str, list[dict]] = {}
    for row in rows:
        grouped.setdefault(row.get("group_id"), []).append(row)
    return {
        gid: {
            **_summarize(rows_of, blocks.get(gid)),
            "conflict_session": git_service.tr_conflict_session(gid),
        }
        for gid, rows_of in grouped.items()
    }


# ── cancel side ───────────────────────

# Two of the five are worth a person's second press and three are not:
# a dirty worktree and a busy lock go away when the person tidies up or waits, while
# a merged group, a missing worktree and a git-inactive project will answer exactly
# the same thing forever — offering [Retry] there is a button that lies.
CANCEL_BLOCK_RETRYABLE = {
    "already_merged": False,
    "no_worktree": False,
    "git_inactive": False,
    "dirty_worktree": True,
    "git_busy": True,
    "history_recovery_required": False,
}


def empty_cancel_result() -> dict[str, Any]:
    """The the plan ``tr_commit_cancel`` object in its "nothing happened" form."""
    return {
        "attempted": False, "blocked_reason": None,
        "canceled": [], "skipped": [], "stopped_reason": None, "retryable": False,
        # merged/pushed rows the gate correctly refused to
        # reset/revert. Always present, like `conflict_session` below, so a terminal reopen
        # is never mistaken for the plain "nothing happened" shape.
        "terminal_reopened": [],
        # the parked conflict, when a revert stopped on one. Always present so a
        # reader never has to tell "no conflict" apart from "an older build's payload".
        "conflict_session": None,
    }


def _park_conflict(
    session: dict,
    *,
    kind: str,
    group_id: str,
    row: dict,
    code: str,
    target_sha: str,
    original_sha: Optional[str],
    subject: str,
    body: str,
) -> Optional[dict[str, Any]]:
    """Keep a conflicted revert as a session instead of wiping it.

    Until this existed, both loops answered a conflict by destroying the evidence and
    labelling the step `retryable=False` — truthfully, since pressing again produces the
    same conflict, and uselessly, since the one thing that WOULD help (looking at the
    file) had just been deleted. FlowGate already resolves conflicts, with an inline
    editor and an AI run, for the finalize merge; all of that hangs off a conflict session
    row, so this makes one.

    Returns the session summary for the response, or None when the conflict could not be
    parked at all — no unmerged path, or a session already open for this group. None means
    the old destroy ran instead, so the caller's remaining bookkeeping is unchanged either
    way. `git clean` appears in neither path (0382).
    """
    parked = git_service.open_tr_conflict_session(
        session,
        kind=kind,
        group_id=group_id,
        ledger_row_id=int(row["id"]),
        doc_id=str(row.get("doc_id") or ""),
        doc_code=code,
        target_sha=target_sha,
        original_sha=original_sha,
        subject=subject,
        body=body,
    )
    if not parked:
        git_service.restore_after_failed_revert(session)
        return None
    return {
        "merge_id": parked["merge_id"],
        "kind": kind,
        "files": parked["files"],
        "doc_id": row.get("doc_id"),
        "doc_code": code,
        "review_state": git_service.TR_CONFLICT_REVIEW_OPEN,
    }


def _line(row: dict, code: str) -> dict[str, Any]:
    sha = row.get("commit_sha")
    return {
        "doc_id": row.get("doc_id"), "doc_code": code,
        "history_track": "tr2" if code.endswith("-TR2") else "tr",
        "commit": sha[:7] if sha else None,
    }


def _skip_line(row: dict, code: str, reason: str) -> dict[str, Any]:
    return {**_line(row, code), "reason": reason}


def _cancel_line(row: dict, code: str, cancel_sha: Optional[str]) -> dict[str, Any]:
    return {**_line(row, code), "cancel_commit": cancel_sha[:7] if cancel_sha else None}


def _doc_codes(rows: list[dict]) -> dict[str, str]:
    """``doc_id -> the earlier implementation`` for the rows in play, assembled from the documents of the
    moment (never from a stored copy — seq moves, the design K9)."""
    codes: dict[str, str] = {}
    for doc_id in {row.get("doc_id") for row in rows if row.get("doc_id")}:
        try:
            codes[doc_id] = doc_code(db_docs.get_by_id(doc_id))
        except Exception:
            codes[doc_id] = str(doc_id)
    return codes


def cancel_tr_commits(
    group_id: str,
    reopened_doc_ids: Iterable[str],
    *,
    exclude_row_ids: Optional[Iterable[int]] = None,
    opened_session: Optional[dict] = None,
) -> dict[str, Any]:
    """Revert the rewound region's TR commits, newest first.

    Shared by the rewind (P0006 §3) and the [Retry] retry (P0006 §4) — one gate
    ladder, one loop, one fallback set, so the two can never answer differently.

    ``exclude_row_ids`` takes single ledger ROWS out of the target list. It exists because
    "do not touch a step the person has already redone" is a statement about a row, not
    about a document: a step that was re-approved after a failed cancel has a fresh live
    row AND the stale one the cancel never got to, and dropping the whole document drops
    both. Only:func:`cancel_retry` passes it; the rewind's own cancel has no
    such rows yet.

    Raises nothing that the caller has to translate; it does let a truly unexpected
    error propagate so ``_rearm_git`` can drop the whole key rather than
    report a half-truth. The rewind itself has already committed and stands either way
.
    """
    result = empty_cancel_result()

    # G1 before the gates, on purpose: a group that never made a commit — documents
    # only, or git off — must end on the quiet "No commit to undo", not on a
    # `git_inactive` result screen implying something went wrong (note 1).
    excluded = {int(row_id) for row_id in (exclude_row_ids or []) if row_id is not None}
    targets = [
        row for row in db_ledger.live_rows(group_id, reopened_doc_ids)
        if int(row["id"]) not in excluded
    ]
    if not targets:
        # an interrupted reapply leaves its commit in the tree with no live
        # row yet, so while its journal is open "no targets" does not mean "nothing to
        # cancel". Refuse exactly as the gated path below does instead of reporting the
        # quiet no-op (the G1 case above has no journal, so it still ends quiet).
        if db_recovery.has_unresolved(group_id):
            return _blocked(
                result, group_id, "history_recovery_required", "recovery_required"
            )
        result["attempted"] = True
        return result

    codes = _doc_codes(targets)
    if opened_session is None:
        opened = git_service.open_cancel_session(
            group_id, [row.get("commit_sha") for row in targets]
        )
        if not opened.get("ok"):
            return _blocked(result, group_id, opened["blocked_reason"], opened["block_sub"])
        session = opened["session"]
    else:
        session = opened_session
    try:
        if db_recovery.has_unresolved(group_id):
            return _blocked(
                result, group_id, "history_recovery_required", "recovery_required"
            )
        result["attempted"] = True
        stopped = False
        for row in targets:
            row_id, code = row["id"], codes.get(row.get("doc_id"), "")
            if stopped:
                # Ordered work: skipping the conflicting commit and reverting the one
                # under it would conflict harder, so everything older is left alone.
                result["skipped"].append(_skip_line(row, code, "not_attempted"))
                continue
            if db_ledger.is_canceled(row_id):
                result["skipped"].append(_skip_line(row, code, "already_canceled"))
                continue

            sha = row.get("commit_sha") or ""
            subject = git_service.cancel_subject(row.get("commit_subject"))
            body = git_service.cancel_body(sha, code, group_id)
            outcome = git_service.revert_tr_commit(
                session, commit_sha=sha, subject=subject, body=body,
            )

            if outcome["kind"] == "blocked":
                sub = outcome.get("sub") or "revert_conflict"
                if sub == "revert_conflict":
                    # park it so it can still be resolved. Only a genuine conflict
                    # is parked: a timeout or a refused commit leaves nothing anybody could
                    # edit their way out of, and an unfinishable session on a group would
                    # block the next rewind for no gain.
                    result["conflict_session"] = _park_conflict(
                        session, kind=db_git.SESSION_KIND_TR_REVERT, group_id=group_id,
                        row=row, code=code, target_sha=sha, original_sha=sha,
                        subject=subject, body=body,
                    )
                else:
                    git_service.restore_after_failed_revert(session)
                db_ledger.record_cancel_attempt(row_id, failed_reason=sub)
                result["skipped"].append(_skip_line(row, code, "conflict"))
                result["stopped_reason"] = "conflict"
                stopped = True
                continue

            if outcome["kind"] == "empty":
                # Nothing left to undo. The row still becomes `canceled` — the state
                # is about the commit's effect being gone, not about who removed it —
                # but with no cancel commit, because an empty commit is noise.
                db_ledger.mark_canceled(row_id, cancel_commit=None, reason="empty_revert")
                result["skipped"].append(_skip_line(row, code, "already_canceled"))
                continue

            # Written per row, immediately: a crash one row later must
            # not leave a revert in git that the ledger still calls live, or the next
            # rewind would revert the revert.
            if db_ledger.mark_canceled(row_id, cancel_commit=outcome["commit"]):
                result["canceled"].append(_cancel_line(row, code, outcome["commit"]))
            else:
                _log.warning(
                    "tr cancel: ledger row %s was already canceled by another writer",
                    row_id,
                )
                result["skipped"].append(_skip_line(row, code, "already_canceled"))

        # Never true out of this loop: a conflict repeats on retry and the worktree
        # needs a person, so the screen offers no button.
        result["retryable"] = False
        return result
    finally:
        # Before the re-arm, always: `reopen_group_git` takes the same project lock and
        # it is not re-entrant (③).
        if opened_session is None:
            git_service.close_cancel_session(session)


def _blocked(
    result: dict, group_id: str, reason: str, sub: Optional[str]
) -> dict[str, Any]:
    result["attempted"] = False
    result["blocked_reason"] = reason
    result["retryable"] = CANCEL_BLOCK_RETRYABLE.get(reason, False)
    # The legacy group_git_state block columns intentionally keep their historical
    # closed vocabulary/length. An unresolved 0648 reapply is already durably recorded
    # in tr_history_recovery, so duplicating its longer code here would violate the
    # MySQL/MariaDB VARCHAR/CHECK contract and add a second source of truth.
    if reason != "history_recovery_required":
        try:
            db_ledger.record_block(group_id, reason, sub)
        except Exception:
            _log.warning("tr cancel block record failed for %s", group_id, exc_info=True)
    return result


def _recover_before_cancel(group_id: str) -> None:
    """Run the durable reapply recovery ahead of a cancel, as the reapply retry does.

    Best effort and fail-closed: whatever recovery cannot prove stays unresolved, and the
    cancel that follows still refuses with ``history_recovery_required``. Must be called
    without the project lock held — recovery opens its own cancel session.
    """
    try:
        if db_recovery.has_unresolved(group_id):
            recover_tr_history(group_id)
    except Exception:
        _log.warning("tr cancel: history recovery failed for %s", group_id, exc_info=True)


def _terminal_reopen(
    result: dict[str, Any], targets: list[dict], codes: dict[str, str],
) -> dict[str, Any]:
    """the merged/pushed reopen path.

    ``open_cancel_session`` has already refused with ``already_merged`` before
    acquiring the project lock or touching the worktree — no reset, no revert, base
    content untouched. That refusal is not a failure of this reopen; it IS the
    terminal reopen the earlier implementation asks for: the commit stays exactly as merged, and each
    target row is marked so :func:`~flowgate.delivery.report.repository.tr_commit_ledger.live_rows`
    stops offering it as a cancel target a plain rewind could never actually reach
    (it is buried under the merge). The workflow-level rewind that made the document
    editable again already ran before this function was ever called (T1's contract,
    unchanged); reapproval commits only the new delta on top of base, which already
    contains this content.
    """
    result["attempted"] = True
    result["history_mode"] = "terminal_reopen"
    result["_terminal_commit_sha"] = targets[0].get("commit_sha")
    for row in targets:
        code = codes.get(row.get("doc_id"), "")
        db_ledger.mark_terminal_reopened(row["id"])
        result["terminal_reopened"].append(_line(row, code))
    return result


def cancel_for_reopen(
    group_id: str, reopened_doc_ids: Iterable[str],
    terminal_session: Optional[dict] = None,
) -> dict[str, Any]:
    """Uncommit an exact live TR suffix and retain its content in the worktree.

    A group whose targets are already ``merged``/``pushed`` takes the DIFFERENT path
    defines: see:func:`_terminal_reopen`.
    """
    result = empty_cancel_result()
    reopened_doc_ids = list(reopened_doc_ids)
    docs = db_docs.get_documents_by_ids(reopened_doc_ids) if reopened_doc_ids else {}
    durable = any((docs.get(doc_id) or {}).get("type_code") == "TR2"
                  for doc_id in reopened_doc_ids)
    result["history_mode"] = "durable_revert" if durable else "legacy_uncommit"
    if terminal_session is None:
        # settle an interrupted reapply BEFORE reading the targets. Its Git
        # commit may be in the tree with no ledger row yet; read first, and the rewind
        # cancels nothing and reopens the TR2 over source it can never apply to again.
        # The strict terminal path already holds the project lock recovery would take.
        _recover_before_cancel(group_id)
    targets = db_ledger.live_rows(group_id, reopened_doc_ids)
    if not targets:
        # Recovery above could not settle it (lock contention, an unprovable journal):
        # the reapply commit may still be in the tree with no row to cancel, so the
        # rewind must not report "nothing to cancel" over it. Fail closed.
        if db_recovery.has_unresolved(group_id):
            return _blocked(
                result, group_id, "history_recovery_required", "recovery_required"
            )
        result["attempted"] = True
        return result

    codes = _doc_codes(targets)
    opened = git_service.open_cancel_session(
        group_id, [row.get("commit_sha") for row in targets],
    )
    if not opened.get("ok"):
        if opened["blocked_reason"] == "already_merged":
            # The normal session deliberately reports terminal status before G8--G10.
            # Reopen will re-provision the slot, so take a terminal-specific locked
            # session to fail closed if an extant worktree has unrelated edits.
            if terminal_session is not None:
                return _terminal_reopen(result, targets, codes)
            terminal = git_service.open_terminal_reopen_session(group_id)
            if not terminal.get("ok"):
                return _blocked(
                    result, group_id, terminal["blocked_reason"], terminal["block_sub"],
                )
            try:
                if db_recovery.has_unresolved(group_id):
                    return _blocked(
                        result, group_id, "history_recovery_required", "recovery_required"
                    )
                return _terminal_reopen(result, targets, codes)
            finally:
                git_service.close_cancel_session(terminal["session"])
        return _blocked(result, group_id, opened["blocked_reason"], opened["block_sub"])

    session = opened["session"]
    try:
        if db_recovery.has_unresolved(group_id):
            return _blocked(
                result, group_id, "history_recovery_required", "recovery_required"
            )
        if durable:
            durable_result = cancel_tr_commits(group_id, reopened_doc_ids,
                                               opened_session=session)
            durable_result["history_mode"] = "durable_revert"
            return durable_result
        result["attempted"] = True
        outcome = git_service.uncommit_tr_suffix(
            session, [row.get("commit_sha") for row in targets],
        )
        if outcome["kind"] != "ok":
            sub = outcome.get("sub") or "unsafe_suffix"
            for row in targets:
                db_ledger.record_cancel_attempt(row["id"], failed_reason=sub)
                result["skipped"].append(
                    _skip_line(row, codes.get(row.get("doc_id"), ""), "not_attempted")
                )
            # The cancel session has already passed all preflight gates. A suffix
            # validation or reset failure is an attempted-operation failure, not a
            # missing-worktree block; preserve its precise subcode for the caller.
            result["stopped_reason"] = sub
            return result

        for row in targets:
            code = codes.get(row.get("doc_id"), "")
            if db_ledger.mark_canceled(row["id"], cancel_commit=None):
                result["canceled"].append(_cancel_line(row, code, None))
            else:
                result["skipped"].append(_skip_line(row, code, "already_canceled"))
        return result
    finally:
        git_service.close_cancel_session(session)


def cancel_retry(group_id: str) -> dict[str, Any]:
    """The [Retry] path (P0006 §4 / L0007 §2.7).

    The rewind is long over, so there is no ``reopened`` list to work from; the targets
    come from the stored return point. A step re-approved in the meantime made a NEW
    commit, and reverting that would undo work the person just redid.

    fixed what "do not touch it" was doing here. It used to drop the whole
    DOCUMENT the moment its approval was back, and a document is not the unit: a step
    whose cancel was blocked (a dirty worktree, say) and which was then re-approved holds
    TWO live rows — the stale one the cancel never reached, and the fresh one the
    re-approval just committed. Dropping the document dropped both, so the stale row could
    never be reached again by any path, stayed ``live`` forever, and disappeared from the
    workflow strip (which only reads the newest row per step) while still counting in the
    panel badge. The exclusion is now stated on the row it is actually about: the newest
    live row of a re-approved document, and nothing else.

    Touches no document — this endpoint re-runs a cancel, it does not rewind anything.

    this is the one workflow path ``revert_pending`` leaves open, so it has to
    reach every document that guard holds. The guard reads the ledger (a reopened TR2 with
    a live commit), the return point only says what the last rewind captured — a group
    whose return point is gone or never listed the TR2 (the ``chat.0006`` shape) answered
    "nothing to cancel" here forever while every other mutation stayed refused. Those TR2s
    are added to the targets; they are not approved, so the re-approval exclusion below
    never touches them. An interrupted reapply is settled first for the same reason: the
    cancel refuses while one is unresolved, and the restore paths that used to be its only
    way out are themselves closed by ``revert_pending``.
    """
    from flowgate.flow.workflow.repository import workflow_return_points as db_rp

    _recover_before_cancel(group_id)
    doc_ids: list[str] = []
    reapproved: list[str] = []
    rp = db_rp.get_by_group(group_id)
    if rp:
        # `list_candidates(..., front_seq)` is the whole snapshot: front_seq is the
        # highest seq the return point holds, so nothing in it is filtered out here.
        for item in db_rp.list_candidates(rp["id"], int(rp["front_seq"])):
            doc_id = item.get("doc_id")
            if not doc_id:
                continue
            doc_ids.append(doc_id)
            doc = db_docs.get_by_id(doc_id)
            if doc and (doc.get("doc_review_status") or "") == "approved":
                reapproved.append(doc_id)
    for doc_id in db_ledger.revert_pending_doc_ids(group_id):
        if doc_id not in doc_ids:
            doc_ids.append(doc_id)
    if not doc_ids:
        result = empty_cancel_result()
        # Same fail-closed rule as :func:`cancel_tr_commits`: an unsettled reapply has no
        # live row, so it names no document, yet the retry has not succeeded.
        if db_recovery.has_unresolved(group_id):
            return _blocked(
                result, group_id, "history_recovery_required", "recovery_required"
            )
        result["attempted"] = True
        return result
    exclude: set[int] = set()
    if reapproved:
        exclude = set(db_ledger.newest_live_id_by_doc(reapproved).values())
    return cancel_tr_commits(group_id, doc_ids, exclude_row_ids=exclude)


# ── reapply side (K11 — the forward restore peels the cancel commits off) ──

# 's closed set for the other direction. Four of the five are the cancel loop's
# own vocabulary; `superseded` and `no_cancel_commit` are what only a reapply can hit.
REAPPLY_SKIP_REASONS = (
    "superseded", "no_cancel_commit", "empty_revert", "conflict", "not_attempted",
    "compensated",
)


def empty_restore_result() -> dict[str, Any]:
    """The ``tr_commit_restore`` object in its "nothing happened" form.

    Same five keys as :func:`empty_cancel_result` with ``canceled`` renamed ``reapplied``,
    on purpose: the screen that reads one reads the other, and a second shape would be a
    second set of branches to get wrong.
    """
    return {
        "attempted": False, "blocked_reason": None,
        "reapplied": [], "skipped": [], "stopped_reason": None, "retryable": False,
        "conflict_session": None,
    }


def _reapply_line(row: dict, code: str, new_sha: Optional[str]) -> dict[str, Any]:
    """One restored step. ``commit`` stays the ORIGINAL TR commit — that is the thing the
    person recognises; the reapply commit is the mechanism and rides alongside."""
    cancel = row.get("cancel_commit")
    return {
        **_line(row, code),
        "cancel_commit": cancel[:7] if cancel else None,
        "reapply_commit": new_sha[:7] if new_sha else None,
    }


def _session_head(session: dict) -> str:
    proc = git_service._run_git(
        ["rev-parse", "HEAD"], cwd=session["wt_path"],
        timeout=git_service.GIT_READ_TIMEOUT_SEC,
    )
    sha = (proc.stdout or "").strip()
    if proc.returncode != 0 or len(sha) != 40:
        raise RuntimeError("cannot read reapply worktree HEAD")
    return sha


def _tree_matches(session: dict, ref: str) -> bool:
    if not ref:
        return False
    proc = git_service._run_git(
        ["diff", "--quiet", ref, "HEAD"], cwd=session["wt_path"],
        timeout=git_service.GIT_READ_TIMEOUT_SEC,
    )
    return proc.returncode == 0


def _finalize_reapply(journal: dict, row: dict, git_sha: str) -> dict:
    with get_store().transaction():
        new_row = db_ledger.record_reapply(
            group_id=row["group_id"], doc_id=row["doc_id"],
            commit_sha=git_sha,
            commit_subject=row.get("commit_subject") or "",
            restored_from_id=int(row["id"]),
        )
        if not new_row or new_row.get("state") != "live" or new_row.get("commit_sha") != git_sha:
            raise RuntimeError("reapply ledger finalize did not create the expected live row")
        db_recovery.resolve(
            journal["recovery_id"], resolution="ledger_completed",
        )
    return new_row


def _compensate_reapply(session: dict, journal: dict, git_sha: str, reason: Exception | str) -> bool:
    pre_head = str(journal.get("pre_git_head_sha") or "")
    try:
        if _session_head(session) != git_sha:
            return False
        outcome = git_service.revert_tr_commit(
            session,
            commit_sha=git_sha,
            subject=f"Revert failed reapply {git_sha[:7]}",
            body=(
                "FlowGate automatic compensation: Git reapply succeeded but "
                f"ledger finalize failed. recovery={journal['recovery_id']}"
            ),
        )
        if outcome.get("kind") != "ok":
            return False
        if not _tree_matches(session, pre_head):
            return False
        db_recovery.resolve(
            journal["recovery_id"], resolution="compensated",
            error_detail=str(reason),
        )
        return True
    except Exception:
        _log.warning("tr reapply compensation failed", exc_info=True)
        return False


def _require_recovery(journal: dict, error: Exception | str) -> None:
    try:
        db_recovery.mark_recovery_required(journal["recovery_id"], str(error))
    except Exception:
        # Leaving prepared/git_applied unresolved is itself fail-closed. Never delete
        # the row merely because the phase update also failed.
        _log.warning("tr reapply recovery-required journal update failed", exc_info=True)


def recover_tr_history(group_id: str) -> dict[str, Any]:
    """Resolve durable interrupted reapply state under the same project Git mutex.

    Conservative by design: only a proved pre-Git tree, a recorded git_applied HEAD,
    or a tree already matching the pre-Git state is resolved. Anything ambiguous
    stays recovery_required.
    """
    pending = db_recovery.unresolved_by_group(group_id)
    if not pending:
        return {"status": "clear", "resolved": [], "remaining": []}

    source_rows: dict[int, dict] = {}
    target_shas: list[str] = []
    for journal in pending:
        source = db_ledger.get_by_id(int(journal["source_ledger_row_id"]))
        if source:
            source_rows[int(journal["source_ledger_row_id"])] = source
            if source.get("cancel_commit"):
                target_shas.append(source["cancel_commit"])

    opened = git_service.open_cancel_session(group_id, target_shas)
    if not opened.get("ok"):
        return {
            "status": "blocked",
            "blocked_reason": opened.get("blocked_reason"),
            "resolved": [],
            "remaining": [row["recovery_id"] for row in pending],
        }

    session = opened["session"]
    resolved: list[dict] = []
    try:
        for journal in pending:
            rid = journal["recovery_id"]
            source = source_rows.get(int(journal["source_ledger_row_id"]))
            if (
                not source
                or source.get("group_id") != group_id
                or source.get("doc_id") != journal.get("doc_id")
                or source.get("state") != "canceled"
            ):
                _require_recovery(journal, "source ledger row missing or no longer canceled")
                continue

            head = _session_head(session)
            pre_head = str(journal.get("pre_git_head_sha") or "")
            git_sha = str(journal.get("git_commit_sha") or "")

            if head == pre_head:
                try:
                    db_recovery.resolve(rid, resolution="compensated",
                                        error_detail="recovered before durable Git effect")
                    resolved.append({"recovery_id": rid, "resolution": "compensated"})
                except Exception as exc:
                    _require_recovery(journal, exc)
                continue

            if git_sha and head == git_sha:
                try:
                    _finalize_reapply(journal, source, git_sha)
                    resolved.append({"recovery_id": rid, "resolution": "ledger_completed"})
                    continue
                except Exception as exc:
                    if _compensate_reapply(session, journal, git_sha, exc):
                        resolved.append({"recovery_id": rid, "resolution": "compensated"})
                        continue
                    _require_recovery(journal, exc)
                    continue

            # A compensation may have committed another SHA while restoring exactly
            # the pre-reapply tree. Tree equality is enough to prove inactive source
            # effect; history identity is not rewritten.
            if pre_head and _tree_matches(session, pre_head):
                try:
                    db_recovery.resolve(rid, resolution="compensated",
                                        error_detail="recovered from compensated tree")
                    resolved.append({"recovery_id": rid, "resolution": "compensated"})
                except Exception as exc:
                    _require_recovery(journal, exc)
                continue

            _require_recovery(journal, "cannot prove ledger completion or compensation")
    finally:
        git_service.close_cancel_session(session)

    remaining = [row["recovery_id"] for row in db_recovery.unresolved_by_group(group_id)]
    return {"status": "clear" if not remaining else "recovery_required",
            "resolved": resolved, "remaining": remaining}


def reapply_tr_commits(group_id: str, doc_ids: Iterable[str]) -> dict[str, Any]:
    """Put canceled TR commits back with a durable Git-to-ledger recovery boundary."""
    result = empty_restore_result()

    # A retry is also the explicit recovery entry point for an interrupted reapply.
    if db_recovery.has_unresolved(group_id):
        recover_tr_history(group_id)
        if db_recovery.has_unresolved(group_id):
            return _blocked(
                result, group_id, "history_recovery_required", "recovery_required"
            )

    rows = db_ledger.reappliable_rows(group_id, doc_ids)
    codes = _doc_codes(rows)
    targets: list[dict] = []
    for row in rows:
        code = codes.get(row.get("doc_id"), "")
        if int(row.get("newer_live") or 0) > 0:
            result["skipped"].append(_skip_line(row, code, "superseded"))
        elif not row.get("cancel_commit"):
            result["skipped"].append(_skip_line(row, code, "no_cancel_commit"))
        else:
            targets.append(row)

    if not targets:
        result["attempted"] = True
        return result

    opened = git_service.open_cancel_session(
        group_id, [row.get("cancel_commit") for row in targets]
    )
    if not opened.get("ok"):
        return _blocked(result, group_id, opened["blocked_reason"], opened["block_sub"])

    session = opened["session"]
    try:
        if db_recovery.has_unresolved(group_id):
            return _blocked(
                result, group_id, "history_recovery_required", "recovery_required"
            )

        result["attempted"] = True
        stopped = False
        for row in targets:
            row_id, code = row["id"], codes.get(row.get("doc_id"), "")
            if stopped:
                result["skipped"].append(_skip_line(row, code, "not_attempted"))
                continue

            # Rows were discovered before open_cancel_session() acquired the project
            # mutex. A deletion that won first must make the stale restore a no-op.
            fresh_doc = db_docs.get_by_id(row["doc_id"])
            fresh_row = db_ledger.get_by_id(row_id)
            if (not fresh_doc or not fresh_row
                    or fresh_row.get("group_id") != group_id
                    or fresh_row.get("doc_id") != row.get("doc_id")
                    or fresh_row.get("state") != "canceled"
                    or fresh_row.get("cancel_commit") != row.get("cancel_commit")):
                result["skipped"].append(_skip_line(row, code, "not_attempted"))
                result["stopped_reason"] = "stale_history_target"
                stopped = True
                continue

            try:
                journal = db_recovery.create_prepared(
                    project_id=session["project_id"], group_id=group_id,
                    doc_id=row["doc_id"], source_ledger_row_id=row_id,
                    pre_git_head_sha=_session_head(session),
                )
            except Exception:
                _log.warning("tr reapply: recovery journal prepare failed", exc_info=True)
                result["skipped"].append(_skip_line(row, code, "not_attempted"))
                result["stopped_reason"] = "recovery_journal_failed"
                stopped = True
                continue

            cancel_sha = row.get("cancel_commit") or ""
            subject = git_service.reapply_subject(row.get("commit_subject"))
            body = git_service.reapply_body(
                cancel_sha, row.get("commit_sha") or "", code, group_id
            )
            outcome = git_service.reapply_tr_commit(
                session, cancel_commit=cancel_sha, subject=subject, body=body,
            )

            if outcome["kind"] == "blocked":
                sub = outcome.get("sub") or "reapply_conflict"
                if sub == "revert_conflict":
                    result["conflict_session"] = _park_conflict(
                        session, kind=db_git.SESSION_KIND_TR_REAPPLY, group_id=group_id,
                        row=row, code=code, target_sha=cancel_sha,
                        original_sha=row.get("commit_sha"), subject=subject, body=body,
                    )
                else:
                    git_service.restore_after_failed_revert(session)
                db_ledger.record_cancel_attempt(row_id, failed_reason=sub)
                try:
                    db_recovery.resolve(
                        journal["recovery_id"], resolution=None, error_detail=sub
                    )
                except Exception as exc:
                    _require_recovery(journal, exc)
                    result["blocked_reason"] = "history_recovery_required"
                    result["stopped_reason"] = "history_recovery_required"
                result["skipped"].append(_skip_line(row, code, "conflict"))
                if result["stopped_reason"] is None:
                    result["stopped_reason"] = "conflict"
                stopped = True
                continue

            if outcome["kind"] == "empty":
                try:
                    db_recovery.resolve(
                        journal["recovery_id"], resolution=None,
                        error_detail="empty_revert",
                    )
                except Exception as exc:
                    _require_recovery(journal, exc)
                    result["blocked_reason"] = "history_recovery_required"
                    result["stopped_reason"] = "history_recovery_required"
                    stopped = True
                result["skipped"].append(_skip_line(row, code, "empty_revert"))
                continue

            git_sha = outcome["commit"]
            try:
                db_recovery.mark_git_applied(journal["recovery_id"], git_sha)
                journal = db_recovery.by_recovery_id(journal["recovery_id"]) or journal
                _finalize_reapply(journal, row, git_sha)
            except Exception as finalize_error:
                journal = db_recovery.by_recovery_id(journal["recovery_id"]) or journal
                if _compensate_reapply(session, journal, git_sha, finalize_error):
                    result["skipped"].append(_skip_line(row, code, "compensated"))
                    result["stopped_reason"] = "recovery_compensated"
                else:
                    _require_recovery(journal, finalize_error)
                    result["blocked_reason"] = "history_recovery_required"
                    result["stopped_reason"] = "history_recovery_required"
                stopped = True
                continue

            result["reapplied"].append(_reapply_line(row, code, git_sha))

        result["retryable"] = False
        return result
    finally:
        git_service.close_cancel_session(session)

def restore_for_return(group_id: str, restored_doc_ids: Iterable[str]) -> dict[str, Any]:
    """The forward restore's reapply — the mirror of :func:`cancel_for_reopen`.

    Runs AFTER the document transaction has committed, never inside it: git is slow, it
    takes the project lock, and the rewind side already split for exactly that reason.
    """
    return reapply_tr_commits(group_id, restored_doc_ids)


def reapply_retry(group_id: str) -> dict[str, Any]:
    """The Git status panel's "restore the source again" button — cancel_retry's mirror.

    Deliberately does NOT read the return point. A completed forward restore deletes it
    (`return_point_cleared`), so a retry hung off the snapshot would answer "nothing to do"
    in precisely the case that needs an answer: the documents came forward, the source did
    not, and the return point is gone. The targets are instead every canceled row of the
    group whose document is approved right now, and the "no newer live row" condition
    inside :func:`~flowgate.delivery.report.repository.tr_commit_ledger.reappliable_rows` is what keeps
    that from applying anything twice.

    Touches no document.
    """
    doc_ids: list[str] = []
    seen: set[str] = set()
    for row in db_ledger.list_by_group(group_id):
        doc_id = row.get("doc_id")
        if not doc_id or doc_id in seen or row.get("state") != "canceled":
            continue
        seen.add(doc_id)
        doc = db_docs.get_by_id(doc_id)
        if doc and (doc.get("doc_review_status") or "") == "approved":
            doc_ids.append(doc_id)
    if not doc_ids:
        result = empty_restore_result()
        result["attempted"] = True
        return result
    return reapply_tr_commits(group_id, doc_ids)


# ── parked conflict resolution ──────────────────────────────────────

def conflict_session(group_id: str) -> Optional[dict[str, Any]]:
    """This group's open TR conflict session, or None. Thin pass-through by design —
    the screen asks one service for everything about TR commits."""
    return git_service.tr_conflict_session(group_id)


def commit_conflict_resolution(
    group_id: str, merge_id: int, *, review_fingerprint: Optional[str] = None,
) -> dict[str, Any]:
    """Finish a resolved TR conflict: make the commit, then write the ledger row.

    The two halves are split across the module boundary because that is where they belong
    — git_service owns git and the session table, this module owns the ledger — and the
    order is the one the earlier implementation asks for everywhere else: the commit exists before anything
    claims it does. If the ledger write is what fails, git holds a revert the ledger still
    calls live, and the next rewind reads that as "not cancelled yet" and tries again. The
    other order would leave the ledger claiming a cancel that never happened, and nothing
    ever goes back to check.

    Raises through :class:`GitServiceError` for the caller to translate: unlike the cancel
    and reapply loops this is a person pressing a button and waiting for an answer, not a
    best-effort step hanging off a document transition that must stand regardless.

    ``review_fingerprint`` is what the common review screen's [Approve] showed;
    git_service refuses (``stale_review``) a commit of any other tree. ``None`` is the
    legacy ``tr-commit`` press, unchanged.
    """
    outcome = git_service.commit_tr_conflict(
        group_id, merge_id, review_fingerprint=review_fingerprint,
    )
    result = dict(outcome.get("result") or {})
    kind, commit = result.get("kind"), result.get("commit")
    if result.get("graph_time_machine"):
        # a Graph Time Machine conflict has no ledger row and no cancel run; its operation went on from the
        # session's close notice (the rest restored, the revert commit made).
        return {"ok": True, "result": result}
    if kind == db_git.SESSION_KIND_GRAPH_ATTEMPT_MERGE:
        # the merge commit carries the attempt's result into the group branch; its ledger row is the
        # attempt's result and stays as it is. The Graph integration goes on from the session's close notice
        # (``db_git.on_session_closed``): done, then the next integrations.
        return {"ok": True, "result": result}
    row_id = result.get("ledger_row_id")
    row = db_ledger.get_by_id(int(row_id)) if row_id is not None else None
    written = False
    if row is not None and result.get("status") == "empty":
        # The resolution kept the tree as it already was, so there is no commit. Exactly
        # the cancel loop's `empty_revert`: a cancel becomes canceled-with-no-commit
        # (the effect is gone, nobody had to remove it), and a reapply writes nothing —
        # a live row would claim a commit that does not exist.
        written = (
            bool(db_ledger.mark_canceled(
                int(row_id), cancel_commit=None, reason="empty_revert"))
            if kind == db_git.SESSION_KIND_TR_REVERT else True
        )
    elif row is not None and kind == db_git.SESSION_KIND_TR_REVERT:
        written = bool(db_ledger.mark_canceled(int(row_id), cancel_commit=commit))
    elif row is not None and kind == db_git.SESSION_KIND_TR_REAPPLY:
        new_row = db_ledger.record_reapply(
            group_id=group_id,
            doc_id=str(row.get("doc_id") or ""),
            commit_sha=commit or "",
            commit_subject=row.get("commit_subject") or "",
            restored_from_id=int(row_id),
        )
        written = bool(new_row and new_row.get("state") == "live")
    if not written:
        # Judged by reading the row back — `_execute` returns no row count. The commit is
        # real either way, so this is reported, not swallowed.
        _log.warning(
            "tr conflict resolution: ledger row %s not updated after commit %s",
            row_id, commit,
        )
    result["ledger_written"] = written

    # And then keep going. A rewind asks for a RUN of commits to come off, and a conflict
    # stops the loop at that commit with everything older left `not_attempted` — correct,
    # because peeling the one underneath would conflict harder. But the person asked for
    # the whole run, and once this one is resolved nothing else in the product would pick
    # the rest up: a stop-at-conflict result carries `retryable=False`, so no screen offers
    # a second press. Resuming here is the only place the run can continue from, and the
    # alternative is a tree that is half-rewound with no button admitting it.
    #
    # Bounded by construction: each pass either commits a revert or parks a new conflict
    # session, and a parked session is what the caller sees next.
    try:
        result["continued"] = (
            cancel_retry(group_id) if kind == db_git.SESSION_KIND_TR_REVERT
            else reapply_retry(group_id)
        )
    except Exception:
        _log.warning(
            "tr conflict resolution: continuing the run failed for %s", group_id,
            exc_info=True,
        )
        result["continued"] = None
    return {"ok": True, "result": result}


def abort_conflict_resolution(group_id: str, merge_id: int) -> dict[str, Any]:
    """Give up on a parked TR conflict.

    The ledger row keeps exactly the state it already had — a cancel that gave up leaves a
    live commit, a reapply that gave up leaves a canceled one — so all that is written is
    one more line in the attempt log, which is where "we tried and stopped" has always
    lived (DB0008 §4-4).
    """
    outcome = git_service.abort_tr_conflict(group_id, merge_id)
    result = dict(outcome.get("result") or {})
    if result.get("graph_time_machine"):
        # no ledger row; the operation compensated from the session's close notice.
        return {"ok": True, "result": result}
    if result.get("kind") == db_git.SESSION_KIND_GRAPH_ATTEMPT_MERGE:
        # no cancel was attempted on the attempt's ledger row; its integration failed (conflict_aborted)
        # from the session's close notice.
        return {"ok": True, "result": result}
    row_id = result.get("ledger_row_id")
    if row_id is not None:
        try:
            db_ledger.record_cancel_attempt(
                int(row_id), failed_reason="conflict_abandoned"
            )
        except Exception:
            _log.warning(
                "tr conflict abort: attempt log failed for row %s", row_id, exc_info=True
            )
    return {"ok": True, "result": result}


# ── rewind preview ────────────────────────────────────

def commit_preview(group_id: str) -> dict[str, Any]:
    """What the rewind confirm dialog shows BEFORE the button is pressed.

    Rows are per commit, keyed by the step's ``seq`` so the dialog can put each one on
    its own step line; a step with no row renders as "No source changes" from the absence,
    which is why ``no_commit`` rows are not carried here.

    ``group_status`` is read through the same gate ladder the cancel uses, so the
    dialog and the button cannot disagree about the group.
    """
    status = git_service.cancel_group_status(group_id)
    rows = db_ledger.commit_rows_by_group(group_id)
    commits: list[dict[str, Any]] = []
    for row in rows:
        sha, cancel = row.get("commit_sha"), row.get("cancel_commit")
        commits.append({
            "seq": int(row["seq"]) if row.get("seq") is not None else None,
            "doc_id": row.get("doc_id"),
            "doc_code": _code_from_row(row),
            "commit": sha[:7] if sha else None,
            "subject": row.get("commit_subject"),
            "status": row.get("state"),
            "cancel_commit": cancel[:7] if cancel else None,
        })
    return {"group_status": status, "commits": commits}
