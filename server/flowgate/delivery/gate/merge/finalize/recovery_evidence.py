"""Git evidence a merge recovery reads before it acts: the recorded target workspace, the preserved refs and
their parents, and the one approved commit of a candidate; plus the isolated-index snapshot of the pending
working bytes an abort preserves.

Split out of ``recovery.py``, which imports these names back. This module never imports ``recovery``.
"""
from __future__ import annotations

from flowgate.infra.git import preserve
from flowgate.delivery.gate.merge.finalize import target as merge_target
from flowgate.delivery.gate.merge import session_claim
from flowgate.infra.git.credentials import GitServiceError


def gs():
    from flowgate.delivery.gate.merge import review as git_service
    return git_service


def refs_of(context):
    entries = []
    if context.get('preserve_ref'):
        entries.append({'ref': context['preserve_ref'], 'sha': context.get('preserve_sha'),
                        'parents': context.get('preserve_parents')})
    entries.extend(context.get('preserve_history') or [])
    entries.extend(context.get('integration_commits') or [])
    if context.get('abort_snapshot'):
        entries.append(context['abort_snapshot'])
    return [{'ref': e.get('ref'), 'sha': e.get('sha'),
             'parents': e.get('parents') or (context.get('recovery_preserve_parents') or {}).get(e.get('ref'))}
            for e in entries if isinstance(e, dict)]


def read_git(root, args, *, optional=False):
    p = gs()._run_git(args, cwd=root, timeout=gs().GIT_LOCAL_TIMEOUT_SEC)
    if optional and p.returncode == 1:
        return None
    if p.returncode:
        raise GitServiceError(500, 'recovery_probe_failed', 'Git evidence could not be read',
                              details={'probe': args[0], 'returncode': p.returncode,
                                       'detail': gs()._reconcile_detail(p.stderr)})
    return (p.stdout or '').strip()


def rev(root, ref, optional=False):
    return read_git(root, ['rev-parse', '--verify', '--quiet', ref], optional=optional)


def checked_target(session):
    target = merge_target.resolve_session_target(session)
    if target.root is None or not target.root.exists():
        raise GitServiceError(409, 'recovery_workspace_missing', 'the recorded workspace is unavailable')
    if merge_target.workspace_ownership(target) != merge_target.OWN_OWNED:
        raise GitServiceError(409, 'recovery_owner_mismatch', 'workspace ownership does not match')
    branch = read_git(target.root, ['symbolic-ref', '-q', 'HEAD'], optional=True)
    # Managed integration workspaces may have a detached HEAD; their owner marker is
    # authoritative, but a shared checkout must still be on its pinned branch.
    if branch != 'refs/heads/' + target.target_branch and not (branch is None and target.managed_workspace and not target.is_project_base):
        raise GitServiceError(409, 'recovery_branch_mismatch', 'the pinned target branch changed')
    return target


def verify_refs(root, entries):
    result = []
    for entry in entries:
        ref, sha = entry.get('ref'), entry.get('sha')
        if not ref or not ref.startswith(preserve.preserve_ref_namespace()) or not gs()._is_sha40(sha):
            raise GitServiceError(409, 'recovery_preserve_invalid', 'preservation evidence is incomplete')
        actual = rev(root, ref, optional=True)
        parents = read_git(root, ['rev-list', '--parents', '-n', '1', sha]).split()[1:]
        if actual != sha or not entry.get('parents') or parents != entry['parents']:
            raise GitServiceError(409, 'recovery_preserve_invalid', 'preserved ref or parents do not match')
        result.append({**entry, 'verification': 'verified'})
    return result


def verify_abort_preservation(session, context):
    """Read shared refs even after our linked workspace was successfully removed."""
    target = merge_target.resolve_session_target(session)
    # A released branch workspace keeps its tree: no marker means this attempt
    # already gave it back, exactly like a removed tree did.
    released = (target.managed_workspace and not target.is_project_base
                and merge_target.workspace_ownership(target) == merge_target.OWN_ABSENT)
    if target.root is not None and target.root.exists() and not released:
        checked_target(session)
        progress = context.get('abort_progress') or {}
        if progress.get('phase') in ('git_cleaned', 'workspace_released'):
            if (rev(target.root, 'HEAD') != progress.get('return_head')
                    or rev(target.root, 'MERGE_HEAD', optional=True)
                    or read_git(target.root, ['status', '--porcelain'])):
                raise GitServiceError(409, 'recovery_local_mismatch', 'local target changed after abort cleanup')
    elif not released:
        raise GitServiceError(409, 'recovery_workspace_missing', 'the recorded workspace is unavailable')
    root = gs()._base_root_of(gs()._session_project(session))
    if root is None or not root.exists():
        raise GitServiceError(409, 'recovery_workspace_missing', 'the shared preservation repository is unavailable')
    entries = refs_of(context)
    if not entries:
        raise GitServiceError(409, 'recovery_preserve_invalid', 'abort preservation is missing')
    return verify_refs(root, entries)


def recover_commit(session, context, target):
    """Identify one exact approved tree and its two parents; never guess the newest SHA."""
    s = gs()
    root = target.root
    head = rev(root, 'HEAD')
    mh = rev(root, 'MERGE_HEAD', optional=True)
    if context.get('merge_commit'):
        if mh:
            raise GitServiceError(409, 'recovery_local_mismatch', 'a committed candidate cannot own a new MERGE_HEAD')
        if context.get('snapshot_tree') and rev(root, context['merge_commit'] + '^{tree}') != context['snapshot_tree']:
            raise GitServiceError(409, 'recovery_candidate_mismatch', 'the committed tree is not the approved candidate')
        return mh
    if mh:
        if (head != (context.get('base_head') or (context.get('resolver_baseline') or {}).get('base_head'))
                or mh != (context.get('merge_head') or (context.get('resolver_baseline') or {}).get('merge_head'))):
            raise GitServiceError(409, 'recovery_candidate_mismatch', 'the pending merge inputs changed')
        return mh
    candidates = {head}
    if context.get('preserve_sha'):
        candidates.add(context['preserve_sha'])
    expected_ref = preserve.preserve_ref_name(int(session['merge_id']), int(context.get('preserve_round') or 0))
    pinned = rev(root, expected_ref, optional=True)
    if pinned:
        candidates.add(pinned)
    proven = []
    for sha in candidates:
        if not s._is_sha40(sha):
            continue
        check = preserve._check_commit(root, sha, context, expected_ref)
        tree = rev(root, sha + '^{tree}')
        if check is None and context.get('snapshot_tree') and tree == context['snapshot_tree']:
            proven.append(sha)
    if len(proven) != 1:
        raise GitServiceError(409, 'recovery_evidence_missing', 'one exact reviewed commit could not be proven')
    context['merge_commit'] = proven[0]
    context['apply_phase'] = 'committed_local'
    s.db_git.set_session_context(int(session['merge_id']), context)
    return None


def require_snapshotable_index(root):
    staged = set(read_git(root, ['diff', '--cached', '--name-only', '--diff-filter=ACDMRT', '-z']).split('\0')) - {''}
    unstaged = set(read_git(root, ['diff', '--name-only', '--diff-filter=ACDMRT', '-z']).split('\0')) - {''}
    if staged & unstaged:
        raise GitServiceError(409, 'recovery_unpreserved_index', 'staged and working versions differ; save both before abort')


def pending_tree(mid, root):
    """Snapshot tracked working bytes with an isolated index, including conflict markers.

    The real index and MERGE_HEAD are untouched. New untracked files are rejected by
    the caller. Tests set tempfile's root to the run scratch; no source artifacts.
    """
    import tempfile
    from pathlib import Path
    s = gs()
    with tempfile.TemporaryDirectory(prefix="fg-recovery-index-") as directory:
        env = {"GIT_INDEX_FILE": str(Path(directory) / "index")}
        for args in (["read-tree", "HEAD"], ["add", "-A"], ["write-tree"]):
            session_claim.require(mid, 'recovery_snapshot_index')
            p = s._run_git(args, cwd=root, author_env=env, timeout=s.GIT_LOCAL_TIMEOUT_SEC)
            session_claim.require(mid, 'after_recovery_snapshot_index')
            if p.returncode:
                raise GitServiceError(500, "recovery_snapshot_failed", s._reconcile_detail(p.stderr))
        return p.stdout.strip()
