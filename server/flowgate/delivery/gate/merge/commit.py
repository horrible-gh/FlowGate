"""Commit-message pipeline and TR commit point / cancel / revert-reapply helpers.

Extracted from git_service.py (Appendix A).
"""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Callable, Optional, Sequence

from flowgate.workspace.document.repository import documents as db_documents
from flowgate.workspace.project.repository import groups as db_groups
from flowgate.ai.source import path_exclusion_rules
from flowgate.shared import commit_style

from flowgate.infra.git.credentials import GitServiceError, _author_env_from_cfg
from flowgate.infra.git.refs import _worktree_untracked_paths

# Code that moved to the modules below is imported back, so every name keeps being
# importable from this module. They import nothing that imports this module.
from flowgate.delivery.gate.merge.commit_cancel import (  # noqa: F401 (re-exported)
    _acquire_group_lock, _release_group_lock, _cancel_prelock_gate, _PREVIEW_STATUS_OF_BLOCK,
    cancel_group_status, open_cancel_session, open_terminal_reopen_session, _slot_cleanup_in_flight,
    _CancelGateFailed, close_cancel_session,
)
from flowgate.delivery.gate.merge.commit_revert import (  # noqa: F401 (re-exported)
    uncommit_tr_suffix, revert_tr_commit, reapply_tr_commit, _revert_one, restore_after_failed_revert,
)

_log = logging.getLogger(__name__)


AUTO_COMMIT_MSG = "chore: finalize workflow changes"


AUTO_COMMIT_DESIGN_TYPES = ("D", "DB", "P", "L")


# ── Commit message pipeline ────────
# Finalize-generated commit subjects are resolved through a fallback chain:
# approved-TR draft → ASCII group title → translated title → fixed English phrase.
COMMIT_SUBJECT_MAX = 200               # normalized subject max length


TRANSLATE_TIMEOUT_SEC = 3              # translate HTTP timeout (connect+read)


TRANSLATE_SOURCE = "auto"              # auto-detect source language


TRANSLATE_TARGET = "en"


# TR doc_review_status set whose commit_message draft is accepted.
DRAFT_ACCEPT_STATUSES = ("approved", "wf_done")


FIXED_FALLBACK_SUBJECT = "{commit_type}: finalize workflow changes"   # 


# Known machine-translation hallucinations / web boilerplate (lowercased, punctuation
# stripped, exact match) that must never become a commit subject.
BOILERPLATE_BLACKLIST = frozenset({
    "log in", "login", "sign in", "sign up", "sign out", "skip to content",
    "home", "menu", "search", "about", "contact", "register", "submit",
    "copyright", "all rights reserved", "read more", "learn more",
})


# the TR commit point's ASCII fail-closed fallback. The
# TR's own draft failed every check (missing / non-ASCII / oversized); this keeps the
# document identifiable without a translate round-trip.
TR_FALLBACK_SUBJECT = "{commit_type}: approve {doc_code} (group {group_code})"


# a conventional-commit type prefix, e.g. "fix(git): " or
# "feat: ". Matched so an already-conventional TR draft is not double-wrapped with a
# second type (`conventional_subject("chore", "fix(git): x")` would read as noise).
_CONVENTIONAL_SUBJECT_RE = re.compile(r"^[a-z][a-z0-9]*(\([^()\r\n]+\))?!?: \S")


def is_conventional_subject(text: str) -> bool:
    """is ``text`` already ``type(scope): summary``?

    A capital type or a colon with no following space is not conventional and is passed
    through to be wrapped, not mistaken for one already in the right shape.
    """
    return bool(_CONVENTIONAL_SUBJECT_RE.match(text or ""))


def derive_commit_type(group_id: str) -> Optional[str]:
    """Conventional-commit type for a group, or None when undecidable.

    B-rooted → fix; R-rooted → feat when a design doc exists else chore.
    """
    try:
        docs = db_documents.get_documents_by_group_id(group_id)
    except Exception:
        return None
    root_type: Optional[str] = None
    has_design_doc = False
    for doc in docs:
        doc_type = (doc.get("type_code") or doc.get("type") or "").upper()
        if doc_type in AUTO_COMMIT_DESIGN_TYPES:
            has_design_doc = True
        if root_type is None and doc_type in ("B", "R"):
            root_type = doc_type
    if root_type == "B":
        return "fix"
    if root_type == "R":
        return "feat" if has_design_doc else "chore"
    return None


def conventional_subject(commit_type: str, summary: str) -> str:
    """``"{commit_type}: {summary}"`` — the one place every conventional-commit subject
    is assembled. Public: tr_commit_service uses
    it too, so a TR draft and a finalize auto-title are typed the same way."""
    return f"{commit_type}: {summary}"


def build_auto_commit_message(group_id: str) -> str:
    """Generate the finalize auto-commit subject from group metadata.

    Falls back to a conventional chore subject whenever metadata is incomplete or
    cannot be read, so finalize never fails because of commit-message generation.
    """
    from flowgate.delivery.gate.merge import review as _gs
    fallback = AUTO_COMMIT_MSG.format(group_id=group_id)
    try:
        group = db_groups.get_group(group_id)
        title = _gs._one_line_subject(group.get("title") if group else None)
        if not title:
            return fallback
        commit_type = derive_commit_type(group_id) or "chore"
        return conventional_subject(commit_type, title)
    except Exception:
        _log.warning("auto commit message generation failed for %s", group_id, exc_info=True)
        return fallback


def _translate_guard(text: str, source_title: str) -> bool:
    """Reject empty / non-English / echoed / boilerplate translations.

    A blacklist, not a whitelist — full hallucination detection is impossible; the
    user confirmation step is the final defense.
    """
    from flowgate.delivery.gate.merge import review as _gs
    if not text:
        return False
    if not _gs._is_ascii(text):
        return False
    if not any(ch.isalpha() for ch in text):
        return False
    if text.lower() == (source_title or "").lower():
        return False
    stripped = text.strip(" .,!?:;\"'").strip()
    if stripped.lower() in BOILERPLATE_BLACKLIST:
        return False
    return True


def _try_translate(project_id: str, title: str) -> Optional[str]:
    """Translate a group title to an English subject fragment, or None on any failure.

    Never raises: translation is best-effort and must not fail finalize.
    """
    from flowgate.delivery.gate.merge import review as _gs
    try:
        cfg = _gs.db_git.get_config(project_id)
        url = ((cfg or {}).get("translate_url") or "").strip()
        if not url:
            return None                       # unset = disabled (normal path, no log)
        import requests  # lazy: keeps the module import light
        resp = requests.post(
            url.rstrip("/") + "/translate",
            json={
                "q": title, "source": TRANSLATE_SOURCE,
                "target": TRANSLATE_TARGET, "format": "text",
            },
            timeout=TRANSLATE_TIMEOUT_SEC,
        )
        if resp.status_code != 200:
            _log.warning("translate server returned %s for %s", resp.status_code, project_id)
            return None
        translated = _gs.normalize_subject(resp.json().get("translatedText"))
        if _translate_guard(translated, title):
            return translated
        _log.info("translate result rejected by guard: %r", translated)
        return None
    except Exception:
        _log.warning("translate call failed for %s", project_id, exc_info=True)
        return None


def resolve_commit_message(group_id: str) -> tuple[str, str]:
    """Resolve the suggested finalize commit subject and its source.

    Fallback chain: approved-TR draft (tr_draft) → ASCII title (auto_title) →
    translated title (translated) → fixed English phrase (fallback). Side-effect
    free; called by both the GET state query and POST finalize. Wrapped so an
    unexpected error still yields a conventional fallback (finalize never breaks).
    """
    from flowgate.delivery.gate.merge import review as _gs
    fallback = (AUTO_COMMIT_MSG.format(group_id=group_id), "fallback")
    try:
        # 1) latest approved-TR commit-message draft
        draft = db_documents.get_latest_tr_commit_message(group_id, DRAFT_ACCEPT_STATUSES)
        if draft:
            subject = _gs.normalize_subject(draft)
            if 0 < len(subject) <= COMMIT_SUBJECT_MAX:
                return (subject, "tr_draft")
            # abnormal stored value (empty / oversized) → silently fall through

        project_id = _gs._project_of_group(group_id)
        group = db_groups.get_group(group_id)
        title = _gs.normalize_subject(group.get("title") if group else None)
        ctype = derive_commit_type(group_id) or "chore"

        if title:
            # 2) ASCII title → existing auto-generation rule
            if _gs._is_ascii(title):
                subject = conventional_subject(ctype, title)
                if len(subject) <= COMMIT_SUBJECT_MAX:
                    return (subject, "auto_title")
            else:
                # 3) non-ASCII title → translate
                translated = _try_translate(project_id, title)
                if translated:
                    subject = conventional_subject(ctype, translated)
                    if len(subject) <= COMMIT_SUBJECT_MAX:
                        return (subject, "translated")

        # 4) fixed English phrase
        return (FIXED_FALLBACK_SUBJECT.format(commit_type=ctype), "fallback")
    except Exception:
        _log.warning("commit message resolution failed for %s", group_id, exc_info=True)
        return fallback


# Not a cap on how many new files the finalize commit stages, but on how many paths ride one
# command line. The 0382 incident brought 261 at once, and hitting the Windows command-line
# length limit would fail the finalize itself. It is split across several calls.
_ADD_PATHSPEC_CHUNK = 50


# Cap on how much excluded debris rides the result and the event. The screen announces the
# count first, so the total count is always exact and only the list is truncated.
FINALIZE_ARTIFACT_LIST_MAX = 200


def _stage_worker_edits(wt_path: Path,
                        untracked: Optional[Sequence[str]] = None) -> tuple[list[str], bool]:
    """Stage a worktree's leftover edits under the tool-debris rule — the shared half.

    Returns ``(excluded_artifacts, has_staged)``. Two callers use it and they must not
    drift apart: the finalize absorb commit below, and the TR commit point
    (``create_tr_commit``, the design K2). 0382 happened because one rule lived in two
    places — the screen hid what the check caught — so the exclusion decision is made
    exactly once, here, and both commits inherit it.

    * ``git add -u`` stages every tracked change, **including deletions**. That matters:
      the cleanup of already-committed debris has to be committable through this same
      path, and a filter that also dropped deletions would make those files unremovable.
    * new files are added by explicit pathspec, so a rule-matching one is never staged in
      the first place (no ``reset`` dance, nothing half-staged on failure).

    ``has_staged`` is false when the index came out empty — a worktree dirty ONLY because
    of debris. That is the gate doing its job, not a failure, and each caller decides what
    to do with it (finalize skips the commit; the TR path reports ``artifacts_only``).

    ``untracked``: the caller's listing of the same tree, taken under the lock it holds;
    the tree is not listed again.
    """
    from flowgate.delivery.gate.merge import review as _gs
    kept, artifacts = path_exclusion_rules.partition_paths(
        _worktree_untracked_paths(wt_path) if untracked is None else sorted(untracked)
    )
    proc = _gs._run_git(["add", "-u"], cwd=wt_path)
    if proc.returncode != 0:
        raise GitServiceError(500, "git_error", "Git command failed", diagnostic=_gs._last_line(proc.stderr))
    for index in range(0, len(kept), _ADD_PATHSPEC_CHUNK):
        chunk = kept[index:index + _ADD_PATHSPEC_CHUNK]
        proc = _gs._run_git(["add", "--", *chunk], cwd=wt_path)
        if proc.returncode != 0:
            raise GitServiceError(500, "git_error", "Git command failed", diagnostic=_gs._last_line(proc.stderr))
    staged = _gs._run_git(["diff", "--cached", "--quiet"], cwd=wt_path)
    return artifacts, staged.returncode != 0


def _absorb_worker_edits(
    wt_path: Path, subject: str, author_env: Optional[dict]
) -> list[str]:
    """Commit the worker's leftover edits — WITHOUT swallowing tool debris.

    (proposal 1). This used to be a bare ``git add -A``. It has
    no filter, so whatever sat in the worktree went in: commit ``0f502ce`` carries 5
    real files and 261 ``server/.test-tmp-*`` leftovers, and nobody could have caught
    it because the explorer hides exactly those paths (§2-3). One unfiltered line
    turned a local mess into permanent repository state on 11 branches.

    The gate is deliberately narrow — it only refuses to *add new untracked debris*:

    * ``git add -u`` stages every tracked change, **including deletions**. That
      matters: the follow-up cleanup of the already-committed 261 files has to be
      committable through this same path, and a filter that also dropped deletions
      would make those files unremovable.
    * new files are added by explicit pathspec, so a rule-matching one is never
      staged in the first place (no ``reset`` dance, nothing half-staged on failure).

    Excluded paths are RETURNED, never silently dropped — the caller puts them in the
    finalize result and the SSE event so the screen can say "N temporary artifacts excluded
    from the commit". Silently correct is how this bug survived; visible is the fix.

    Returns the excluded paths (sorted). Raises GitServiceError on a git failure.
    """
    from flowgate.delivery.gate.merge import review as _gs
    artifacts, has_staged = _stage_worker_edits(wt_path)
    if artifacts:
        _log.info(
            "finalize: excluding %d tool artifact(s) from the absorb commit in %s",
            len(artifacts), wt_path,
        )

    # A worktree dirty ONLY because of debris now has an empty index, and
    # `git commit` on an empty index exits non-zero ("nothing to commit"). That is
    # not a failure — it is the gate doing its job — so skip the commit instead of
    # turning a clean finalize into a 500.
    if not has_staged:
        return artifacts

    proc = _gs._run_git(
        [*_gs._GIT_IDENT, "commit", "-m", subject], cwd=wt_path, author_env=author_env
    )
    if proc.returncode != 0:
        raise GitServiceError(500, "git_error", "Git command failed", diagnostic=_gs._last_line(proc.stderr))
    return artifacts


def _artifact_payload(
    artifacts: Sequence[str], staged_new_file_count: int = 0,
) -> dict:
    """Finalize visibility for both excluded and accepted untracked files."""
    return {
        "excluded_artifact_count": len(artifacts),
        "excluded_artifacts": list(artifacts[:FINALIZE_ARTIFACT_LIST_MAX]),
        "staged_new_file_count": staged_new_file_count,
    }


# ── TR commit point ────────

# tr_commit_lock_wait_sec = 0. The approval does NOT queue behind a
# finalize: approvals happen many times an hour and a 5-second lock wait would make
# one finalize stall every approval in the project. Giving up costs nothing — the
# changes stay in the worktree for the next TR commit or the absorb commit, and the
# ledger records that this round was skipped for `git_busy`.
TR_COMMIT_LOCK_WAIT_SEC = 0


def create_tr_commit(group_id: str, subject: str, *,
                     before_commit: Optional[Callable[[Path], Optional[str]]] = None,
                     prepare: Optional[Callable[[Path], tuple]] = None) -> dict:
    """Commit the group worktree's pending work as one TR's commit point.

    Called right after a TR approval has committed, so it must **never
    raise and never block**: every refusal is a ``skipped_reason`` from the closed set
    fixed, and the approval stands either way. Returns::

        {committed, commit (7-char), commit_sha (40-char), subject,
         skipped_reason, excluded_artifacts, committed_paths}

    The scope is the worktree, not the document's reported file list — see
    tr_commit_service for why trusting that list would let one TR's commit carry (and
    a later rewind revert) another TR's work.

    The gates mirror the cancel side's G2~G9 in the same order, so the
    two halves of this feature never disagree about what "this group has git" means.

    ``prepare(wt_path) -> (skip_reason, subject, untracked)`` runs under the lock right
    before staging: a skip_reason ends the attempt as that skip, a subject replaces the
    given one, and an untracked listing is staged instead of listing the tree again.

    ``subject`` may be a whole message, its body after the first line; the ``subject``
    returned is that first line.
    """
    from flowgate.delivery.gate.merge import review as _gs
    blank = {
        "committed": False, "commit": None, "commit_sha": None, "subject": None,
        "skipped_reason": "commit_failed", "excluded_artifacts": [],
        "committed_paths": [],
    }

    def skip(reason: str, artifacts: Optional[Sequence[str]] = None) -> dict:
        return {**blank, "skipped_reason": reason,
                "excluded_artifacts": list(artifacts or [])}

    try:
        claim = _gs.get_branch_merge_group_claim(group_id)
        if claim is not None:
            return skip("branch_merge_claim_active")
    except Exception:
        return skip("branch_merge_claim_query_failed")
    project_id = _gs._project_of_group(group_id)
    if not project_id:
        return skip("git_inactive")
    try:
        cfg = _gs.db_git.get_config(project_id)
        if cfg is None or not cfg.get("enabled"):
            return skip("git_inactive")
        if not _gs.git_available():
            return skip("git_inactive")
        state = _gs.db_git.get_state(group_id)
        if state is None:
            return skip("git_inactive")
        if not state.get("worktree_registered") or not state.get("branch"):
            return skip("no_worktree")
        project_name = _gs._project_name(project_id)
        if not project_name:
            return skip("no_worktree")
    except Exception:
        _log.warning("tr commit precheck failed for %s", group_id, exc_info=True)
        return skip("commit_failed")

    # D 3.10: the Group's G, one attempt (TR_COMMIT_LOCK_WAIT_SEC = 0). A commit
    # on the Group's own branch creates no ref, so no M.
    lock = _acquire_group_lock(project_id, group_id, "tr_commit", no_wait=True)
    if lock is None:
        return skip("git_busy")
    try:
        try:
            if _gs.get_branch_merge_group_claim(group_id) is not None:
                return skip("branch_merge_claim_active")
        except Exception:
            return skip("branch_merge_claim_query_failed")
        wt_path = _gs.src_root(project_name, state["branch"])
        if not wt_path.is_dir():
            return skip("no_worktree")
        if before_commit is not None:
            # e.g. a user_stop attempt's kept changes brought into the group worktree first.
            reason = before_commit(wt_path)
            if reason:
                return skip(reason)
        untracked = None
        if prepare is not None:
            reason, prepared_subject, untracked = prepare(wt_path)
            if reason:
                return skip(reason)
            subject = prepared_subject or subject

        return _commit_worktree(wt_path, subject, cfg, group_id, untracked=untracked)
    except Exception:
        _log.warning("tr commit point failed for group %s", group_id, exc_info=True)
        return skip("commit_failed")
    finally:
        _release_group_lock(lock)


def _commit_worktree(wt_path: Path, subject: str, cfg: dict, owner: str, *,
                     body: Optional[str] = None, expected_parent: Optional[str] = None,
                     untracked: Optional[Sequence[str]] = None) -> dict:
    """Shared staging/exclusions/commit/HEAD flow. The caller owns its G or W lock.

    What follows the first line of ``subject`` is a paragraph of its own before ``body``, so trailers in ``body`` stay
    the last paragraph."""
    from flowgate.delivery.gate.merge import review as _gs
    def skip(reason, artifacts=None):
        return _attempt_skip(reason, artifacts)

    artifacts, has_staged = _stage_worker_edits(wt_path, untracked)
    if not has_staged:
        # K3 / the plan: "changed nothing" and "changed only debris" are
        # two different sentences on screen, so they stay two different codes.
        return skip("artifacts_only" if artifacts else "no_changes", artifacts)

    # -z keeps paths raw: git quotes non-ASCII names in the plain form, and a
    # quoted path would never match the document's reported list.
    listing = _gs._run_git(
        ["diff", "--cached", "--name-only", "-z"], cwd=wt_path,
        timeout=_gs.GIT_READ_TIMEOUT_SEC,
    )
    if expected_parent is not None and listing.returncode:
        return skip("commit_failed", artifacts)
    committed_paths = sorted(p for p in (listing.stdout or "").split("\0") if p)

    subject, message_body = commit_style.split(subject)
    paragraphs = [text for text in (message_body, body) if text]
    proc = _gs._run_git(
        [*_gs._GIT_IDENT, "commit", *([commit_style.KEEP_LINES] if message_body else []), "-m", subject,
         *(arg for text in paragraphs for arg in ("-m", text))],
        cwd=wt_path, author_env=_author_env_from_cfg(cfg),
    )
    if proc.returncode != 0:
        _log.warning(
            "tr commit failed for %s: %s", owner, _gs._last_line(proc.stderr)
        )
        return skip("commit_failed", artifacts)

    head = _gs._run_git(["rev-parse", "HEAD"], cwd=wt_path, timeout=_gs.GIT_READ_TIMEOUT_SEC)
    full = (head.stdout or "").strip() or None
    if expected_parent is not None:
        parent = _gs._rev_parse(wt_path, "HEAD^")
        if head.returncode or not full or parent != expected_parent:
            return skip("head_verification_failed", artifacts)
    return {
        "committed": True,
        "commit": full[:7] if full else None,
        "commit_sha": full,
        "subject": subject,
        "skipped_reason": None,
        "excluded_artifacts": list(artifacts),
        "committed_paths": committed_paths,
    }


def _attempt_skip(reason: str, artifacts=None) -> dict:
    return {"committed": False, "commit": None, "commit_sha": None, "subject": None,
            "skipped_reason": reason, "excluded_artifacts": list(artifacts or []), "committed_paths": []}


def create_attempt_commit(project_id: str, wt_path: Path, branch: str, input_commit: str,
                          attempt_id: str, doc_id: str, subject: str, *, ref: Optional[str] = None) -> dict:
    """only the supplied attempt worktree; W, never the group's G.

    The Graph caller freezes execution requests and token writes before entering.
    A commit trailer recovers the Git-before-DB crash window without another commit.
    Unexpected history is refused rather than attributed to this attempt.

    ``ref`` is a ref-layout attempt's dedicated ref (``branch`` is then only
    its W key): the tree's HEAD must be detached at the ref or ahead of it, and the
    verified result (a new or a recovered commit) moves the ref (``update-ref`` from
    the tip read under W). A ref left behind by a lost update is moved on the retry.
    """
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.infra.git.locks import manager as lock_manager
    ctx, key = lock_manager.new_context("req"), None
    try:
        cfg = _gs.db_git.get_config(project_id)
        if not cfg or not cfg.get("enabled") or not _gs.git_available():
            return _attempt_skip("git_inactive")
        outcome = lock_manager.acquire(
            "W", project_id, target_key=branch, holder_kind="attempt_commit",
            mode=lock_manager.NO_WAIT, ctx=ctx)
        if not outcome.ok:
            return _attempt_skip("git_busy")
        key = outcome.lock_key
        if not wt_path.is_dir() or not _gs._worktree_link_ok(wt_path):
            return _attempt_skip("no_worktree")
        tip = None
        if ref is None:
            actual = _gs._run_git(["symbolic-ref", "--short", "HEAD"], cwd=wt_path)
            if actual.returncode or actual.stdout.strip() != branch:
                return _attempt_skip("attempt_branch_mismatch")
        else:
            detached = _gs._run_git(["symbolic-ref", "-q", "HEAD"], cwd=wt_path)
            tip = _gs._rev_parse(wt_path, ref + "^{commit}")
            if detached.returncode != 1 or not tip:
                return _attempt_skip("attempt_ref_mismatch")
        # Input must be the exact pinned commit, not a caller-supplied moving ref.
        if not re.fullmatch(r"[0-9a-f]{40,64}", input_commit or ""):
            return _attempt_skip("attempt_input_invalid")
        head = _gs._rev_parse(wt_path, "HEAD")
        if not head:
            return _attempt_skip("head_verification_failed")
        if tip is not None and tip != head and not _gs._is_ancestor(wt_path, tip, head):
            return _attempt_skip("attempt_ref_mismatch")

        def moved(result: dict) -> dict:
            # the ref follows the verified result; a skip keeps it where it was.
            sha = result.get("commit_sha")
            if tip is None or not result.get("committed") or not sha or sha == tip:
                return result
            proc = _gs._run_git(["update-ref", "-m", "flowgate: attempt commit", ref, sha, tip], cwd=wt_path)
            return result if proc.returncode == 0 else _attempt_skip("attempt_ref_update_failed")
        trailer = (f"FlowGate-Attempt: {attempt_id}\n"
                   f"FlowGate-Input: {input_commit}\n"
                   f"FlowGate-Document: {doc_id}")
        if head != input_commit:
            message = _gs._run_git(["show", "-s", "--format=%B", head], cwd=wt_path)
            parent = _gs._rev_parse(wt_path, "HEAD^")
            if message.returncode or parent != input_commit or not all(
                    line in message.stdout.splitlines() for line in trailer.splitlines()):
                return _attempt_skip("attempt_head_mismatch")
            listing = _gs._run_git(["diff", "--name-only", "-z", input_commit, head], cwd=wt_path)
            if listing.returncode:
                return _attempt_skip("head_verification_failed")
            return moved({"committed": True, "commit": head[:7], "commit_sha": head,
                          "subject": message.stdout.splitlines()[0], "skipped_reason": None,
                          "excluded_artifacts": [], "committed_paths": sorted(filter(None, listing.stdout.split("\0"))),
                          "recovered": True})
        return moved(_commit_worktree(wt_path, subject, cfg, attempt_id,
                                      body=trailer, expected_parent=input_commit))
    except Exception:
        _log.warning("attempt commit failed for %s", attempt_id, exc_info=True)
        return _attempt_skip("commit_failed")
    finally:
        if key:
            lock_manager.release(ctx, key)


# the cancel commit's body always names the reverted commit in full, so
# `git log --grep` finds the pair from either side.
_CANCEL_TRAILER = "FlowGate: TR commit cancel for {code} (group {group_id})."


# K11 — the same idea for the other direction. A distinct wording, because a reader
# grepping the log has to be able to tell a cancel from the restore that undid it.
_REAPPLY_TRAILER = "FlowGate: TR commit reapply for {code} (group {group_id})."


def cancel_subject(commit_subject: Optional[str]) -> str:
    """``Revert "<original subject>"`` clipped to the shared subject cap.

    Clipping puts the ellipsis INSIDE the quotes so the result still reads as one
    quoted title rather than a truncated sentence.
    """
    from flowgate.delivery.gate.merge import review as _gs
    original = _gs._one_line_subject(commit_subject or "")
    quoted = f'Revert "{original}"'
    if len(quoted) <= COMMIT_SUBJECT_MAX:
        return quoted
    keep = COMMIT_SUBJECT_MAX - len('Revert ""') - 1
    return f'Revert "{original[:max(keep, 0)]}…"'


def cancel_body(commit_sha: str, doc_code: str, group_id: str) -> str:
    return (
        f"This reverts commit {commit_sha}.\n\n"
        + _CANCEL_TRAILER.format(code=doc_code, group_id=group_id)
    )


def reapply_subject(commit_subject: Optional[str]) -> str:
    """``Reapply "<original subject>"`` — the forward restore's commit.

    Same clipping rule as :func:`cancel_subject`, ellipsis inside the quotes, so a step
    that went commit → revert → restore reads as three lines of one sentence in the log.
    Named after the ORIGINAL TR, not after the cancel commit it technically reverts:
    "Revert \"Revert \"...\"\"" is what git would have written by itself and it
    tells a reader nothing.
    """
    from flowgate.delivery.gate.merge import review as _gs
    original = _gs._one_line_subject(commit_subject or "")
    quoted = f'Reapply "{original}"'
    if len(quoted) <= COMMIT_SUBJECT_MAX:
        return quoted
    keep = COMMIT_SUBJECT_MAX - len('Reapply ""') - 1
    return f'Reapply "{original[:max(keep, 0)]}…"'


def reapply_body(
    cancel_sha: str, original_sha: str, doc_code: str, group_id: str
) -> str:
    """The reapply commit's body — it names BOTH ends of the round trip.

    The first line is the one git's own tooling looks for, and it has to name the commit
    actually being reverted (the cancel). The original TR commit is named on its own line
    underneath, so one ``git log --grep`` on either sha pulls the whole triple — the TR
    commit, the cancel that undid it, the reapply that put it back.
    """
    lines = [f"This reverts commit {cancel_sha}.", ""]
    if original_sha:
        lines.append(f"Restores the TR commit {original_sha}.")
        lines.append("")
    lines.append(_REAPPLY_TRAILER.format(code=doc_code, group_id=group_id))
    return "\n".join(lines)


def cancel_blocking_dirty(wt_path: Path) -> bool:
    """Does this worktree hold changes a revert would get mixed up with?

    NOT the finalize ``_dirty()``: that one calls any untracked file dirty, and the TR
    commit path *deliberately leaves tool debris behind* (0382), so every group would
    permanently look dirty and no cancel would ever run. What actually mixes with a
    revert is a tracked-file edit or a new file the exclusion rules would have kept —
    and the exclusion rule used here is the same function the commit side uses, so a
    path can never be "not committed but still blocking".
    """
    from flowgate.delivery.gate.merge import review as _gs
    proc = _gs._run_git(
        ["status", "--porcelain", "--untracked-files=no"],
        cwd=wt_path, timeout=_gs.GIT_READ_TIMEOUT_SEC,
    )
    if proc.returncode != 0 or (proc.stdout or "").strip():
        return True
    kept, _artifacts = path_exclusion_rules.partition_paths(
        _worktree_untracked_paths(wt_path)
    )
    return bool(kept)


def cancel_dirty_paths(wt_path: Path) -> Optional[list[str]]:
    """The paths :func:`cancel_blocking_dirty` calls dirty — tracked changes (a conflicted
    entry included) and the new files the exclusion rules keep — or None when Git cannot
    say. What an interrupted Graph Time Machine step may claim as its own
    (``open_cancel_session``'s ``owned_dirt``) is judged path by path against this list.
    """
    from flowgate.delivery.gate.merge import review as _gs
    proc = _gs._run_git(
        ["status", "--porcelain=v1", "-z", "--no-renames", "--untracked-files=no"],
        cwd=wt_path, timeout=_gs.GIT_READ_TIMEOUT_SEC,
    )
    if proc.returncode != 0:
        return None
    paths = [entry[3:] for entry in (proc.stdout or "").split("\0") if len(entry) > 3]
    kept, _artifacts = path_exclusion_rules.partition_paths(
        _worktree_untracked_paths(wt_path)
    )
    return paths + list(kept)


def _merge_commit_subject(branch: str, base_branch: str) -> str:
    """the `--no-ff` merge commit must NOT reuse the
    work subject. Back when a work branch held exactly ONE absorb commit carrying
    finalize_subject(), wrapping that single commit in a merge commit of the SAME
    memoized subject made origin show identical title+diff twice ("same code committed
    twice"). A conventional Merge subject makes the pair read as a normal work-commit +
    merge-commit instead of a duplicate.

    That "exactly one commit" premise is gone: since the earlier change every TR
    approval leaves its own commit point on the branch and the absorb commit only
    picks up what is left over. The rule above still stands — with several
    commits on the branch the duplicate-title collision is even less likely — but the
    old sentence stated a fact that no longer holds, and leaving it would have the next
    reader reason from a premise the code abandoned. `--no-ff` (the two-parent
    topology) is deliberately kept so unmerge's `^2` restore
    still resolves the merged work branch."""
    return f"Merge branch '{branch}' into '{base_branch}'"


def _ledger_group_by_merge_sha(project_id: str, full_sha: str) -> Optional[str]:
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.delivery.gate.merge.finalize.target import merged_on_project_base
    matches: list[str] = []
    for row in _gs.db_git.list_states_of_project_any(project_id):
        if row.get("status") != "merged" or not row.get("merge_commit"):
            continue
        # a merge that landed on a non-base target never maps to a
        # base commit, so the base unmerge list can never offer it (fail closed).
        if not merged_on_project_base(row):
            continue
        if full_sha.lower().startswith(str(row["merge_commit"]).lower()):
            matches.append(row["group_id"])
    return matches[0] if len(matches) == 1 else None
