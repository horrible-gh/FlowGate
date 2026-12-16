// Server JSON of a Group worktree status answer, before the Git api maps it to the client model.
import { GIT_GROUP_ID } from '@testkit/seed/features/git/gitSourceFake'

/** A status answer as the server sends it (snake_case); `overrides` replace top-level fields. */
export function rawWorktreeStatus(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    group_id: GIT_GROUP_ID,
    branch: 'flowgate_v02_0008',
    head: 'h1',
    worktree_available: true,
    worktree_token: 'wt-1',
    index_token: 'ix-1',
    git_state: { status: 'waiting', root_wf_done: true, final_approval_bound: false },
    floor: {
      work_base_ref: 'v0.2',
      work_base_sha: 'f1',
      work_base_sync_sha: null,
      work_base_state: 'verified',
      scope_base_sha: 'f1',
      error: null,
    },
    committed: { commit_count: 2, changed_file_count: 3 },
    files: [
      {
        path: 'src\\a.ts',
        in_head: true,
        staged: 'M',
        unstaged: null,
        untracked: false,
        insertions: null,
        deletions: null,
        class: 'normal',
        protected_reason: null,
        unsupported: null,
        can_stage: true,
        can_unstage: true,
        can_revert: true,
        can_remove: false,
      },
      // A row that leaves out every permission: none of them may read as allowed.
      { path: 'docs/n.md', in_head: false, staged: null, unstaged: null, untracked: true, class: 'excluded', protected_reason: 'excluded_new' },
      { path: '', staged: 'M' },
    ],
    counts: {
      changed: 2,
      staged: 2,
      unstaged: 0,
      untracked: 1,
      excluded_new_untracked: 4,
      hidden: 1,
      managed_dirty: 0,
      unsupported: 0,
    },
    ownership: { available: true, reason: null },
    blockers: [{ code: 'session_open', operations: ['stage', 'commit'] }, { operations: ['stage'] }],
    ...overrides,
  }
}
