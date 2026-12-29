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
from typing import Any, Optional

# First, as before the split: ``commit_common`` imports the document repository ahead of
# everything else, which loads the server packages in the order the app loads them.
from flowgate.delivery.report.commit.commit_common import (  # noqa: F401 (re-exported)
    db_docs, doc_code, _tr_commit_type, commit_subject, commit_text, conflict_session,
)
from flowgate.delivery.gate.repository import git_integration as db_git
from flowgate.delivery.report.repository import tr_commit_ledger as db_ledger
from flowgate.delivery.gate.merge import review as git_service
from flowgate.delivery.report.commit import scope as tr_scope_service
from flowgate.infra.storage import paths as storage_paths
from flowgate.shared import commit_style
from flowgate.delivery.report.commit.commit_summary import (  # noqa: F401 (re-exported)
    PANEL_COMMIT_LIST_MAX, _row_view, _code_from_row, slot_commit_states, _reapply_pending, _last_block,
    _summarize, EMPTY_SUMMARY, group_commit_summary, group_commit_summaries,
)
from flowgate.delivery.report.commit.commit_cancel import (  # noqa: F401 (re-exported)
    CANCEL_BLOCK_RETRYABLE, empty_cancel_result, _park_conflict, _line, _skip_line, _cancel_line, _doc_codes,
    cancel_tr_commits, _blocked, _recover_before_cancel, _terminal_reopen, cancel_for_reopen, cancel_retry,
)
from flowgate.delivery.report.commit.commit_recovery import (  # noqa: F401 (re-exported)
    _session_head, _tree_matches, _finalize_reapply, _compensate_reapply, _require_recovery,
    recover_tr_history,
)
from flowgate.delivery.report.commit.commit_reapply import (  # noqa: F401 (re-exported)
    REAPPLY_SKIP_REASONS, empty_restore_result, _reapply_line, reapply_tr_commits, restore_for_return,
    reapply_retry,
)

_log = logging.getLogger(__name__)

TR_TYPE_CODE = "TR"

# artifact_list_max — the same cap the finalize result already uses. the plan
# spells the number "20" while calling it "same as the finalize list cap"; the finalize cap is
# 200 (git_service.FINALIZE_ARTIFACT_LIST_MAX), so the shared-cap intent both documents
# state is what is implemented, and the count is always exact regardless of the cap.
ARTIFACT_LIST_MAX = git_service.FINALIZE_ARTIFACT_LIST_MAX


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
        if "commit_message" not in doc or (doc["commit_message"] and "meta" not in doc):
            # the RPC approval route hands in the
            # transition's result dict, which has no commit_message key at all (unlike
            # a key present with value None, meaning "no draft was submitted"). Re-read
            # the full row so commit_text() sees the draft instead of every RPC
            # approval silently landing on the fallback subject. The meta says whether
            # the draft was received with a commit message style.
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
        message = commit_text(doc)
        if not git_service.normalize_subject(doc.get("commit_message")):
            preserved = db_ledger.latest_reopened_subject(group_id, doc["doc_id"])
            if preserved:
                message = preserved
        subject = commit_style.subject_of(message)
        outcome = (git_service.create_tr_commit(group_id, message, before_commit=before_commit)
                   if before_commit else git_service.create_tr_commit(group_id, message))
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


# ── parked conflict resolution ──────────────────────────────────────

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
