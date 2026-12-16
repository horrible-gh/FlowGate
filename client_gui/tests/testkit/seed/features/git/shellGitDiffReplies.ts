// The server replies the Git tab of the Designer shell reads for a Flow with one changed file: the project Git status, the
// changes and the diff of a Flow worktree, its worktree status, the manual merge view and the merge result, and the AI providers.
import { apiFake, type RecordedRequest, type RouteHandle } from '@testkit/network/apiFake'

/** The Flow whose Git tab the specs open: `Designer v0.2` of the project Alpha. */
export const GIT_FLOW_ID = 'p.ui.0001'

/** The file the worktree lists as changed, and the one the comparison with the target `release` lists. */
export const WORKTREE_FILE = 'src/app.ts'
export const RELEASE_FILE = 'src/rel.ts'

/** The server's worktree status of a Flow: one modified, unstaged file. */
function worktreeStatusBody(groupId: string) {
  return {
    group_id: groupId,
    branch: `flow_${groupId}`,
    head: 'h1',
    worktree_available: true,
    worktree_token: 'wt-1',
    index_token: 'ix-1',
    git_state: { status: 'none' },
    floor: { work_base_ref: 'v0.2', work_base_state: 'verified' },
    committed: { commit_count: 0, changed_file_count: 0 },
    files: [
      {
        path: WORKTREE_FILE,
        in_head: true,
        staged: null,
        unstaged: 'M',
        untracked: false,
        class: 'normal',
        can_stage: true,
        can_unstage: false,
        can_revert: true,
        can_remove: false,
        insertions: 1,
        deletions: 1,
      },
    ],
    counts: { changed: 1, staged: 0, unstaged: 1, untracked: 0, excluded_new_untracked: 0, hidden: 0, managed_dirty: 0, unsupported: 0 },
    ownership: { available: true, reason: null },
    blockers: [],
  }
}

const side = (content: string) => ({ exists: true, binary: false, truncated: false, size: content.length, content })
const groupOf = (request: RecordedRequest, index: number) => decodeURIComponent(request.path.split('/')[index] ?? '')

export interface ShellGitDiffOptions {
  /** The project's pending Git rows (a conflicting merge, for one). */
  pending?: unknown[]
}

export interface ShellGitDiffRoutes {
  /** The file diff reads of a Flow; each carries its `path` (and `base`) in the query. */
  diffs: RouteHandle
  /** The change list reads of a Flow; one carries `base`. */
  changes: RouteHandle
}

/**
 * Answer the Git reads of the shell for the Flow worktrees of any group. The change list against the target `release`
 * holds one file; every other list is empty. Register it after `prepareShell`: it replaces the status and change replies.
 */
export function serveShellGitDiff(options: ShellGitDiffOptions = {}): ShellGitDiffRoutes {
  apiFake.on('GET /api/v1/projects/:project/git/status', apiFake.ok({
    ok: true,
    status: { enabled: true, base_branch: 'v0.2', base_branch_configured: true, slots: [], pending: options.pending ?? [] },
  }))
  const changes = apiFake.on('GET /api/v1/projects/:project/git/groups/:group/changes', (request) => apiFake.ok({
    data: {
      group_id: groupOf(request, 7),
      branch: 'flow',
      commit: 'c0ffee',
      base_branch: request.query.base ?? 'v0.2',
      changes: request.query.base === 'release' ? [{ path: RELEASE_FILE, status: 'M' }] : [],
    },
  }))
  const diffs = apiFake.on('GET /api/v1/projects/:project/git/groups/:group/diff', (request) => apiFake.ok({
    data: {
      group_id: groupOf(request, 7),
      branch: 'flow',
      commit: null,
      base_branch: request.query.base ?? 'v0.2',
      merge_base: 'f1',
      path: request.query.path,
      status: 'M',
      old: side('const a = 1\nshared\n'),
      new: side('const a = 2\nshared\n'),
    },
  }))
  apiFake.on('GET /api/v1/groups/:group/git/worktree/status', (request) => apiFake.ok({ ok: true, result: worktreeStatusBody(groupOf(request, 4)) }))
  apiFake.on('GET /api/v1/groups/:group/git/manual-merge', apiFake.ok({
    ok: true,
    result: {
      can_merge: false,
      blocked: [],
      default_target: 'v0.2',
      targets: [
        { name: 'v0.2', kind: 'base', eligible: true, is_work_base: true },
        { name: 'release', kind: 'local', eligible: true, is_work_base: false },
      ],
      ahead_of_target: 0,
    },
  }))
  apiFake.on('GET /api/v1/groups/:group/git/merge-result', apiFake.ok({ ok: true, result: { results: [], push_candidates: 0 } }))
  apiFake.on('GET /api/v1/groups/:group/git/merge/:merge/conflicts', apiFake.ok({ ok: true, merge_id: 7, files: [{ path: 'src/conflict.ts', conflict_count: 1 }] }))
  apiFake.on('GET /api/v1/ai-invoke/providers', apiFake.ok({ ok: true, providers: [{ id: 'opus' }], default_provider_id: 'opus' }))
  return { diffs, changes }
}
