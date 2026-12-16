// In-memory GitWorktreeSource: stage, unstage, commit, revert and remove change its own status the way the server does and refuse what the server refuses.
import type { FlowChangeSet, FlowFileDiff, FlowWorkBase } from '@/features/project'
import type { GitWorktreeSource } from '@/features/git'
import type {
  ManualMergeView,
  MergeResultsView,
  RefsFetchResult,
  WorktreeCounts,
  WorktreeFile,
  WorktreeSelection,
  WorktreeStatus,
} from '@/features/git/types'
import { gitError, recordCalls } from '@testkit/seed/features/git/gitSourceFake'
import {
  fileDiff,
  flowWorkBase,
  manualMergeView,
  mergeResults,
  worktreeStatus,
} from '@testkit/seed/features/git/worktreeData'

export interface WorktreeFakeState {
  status: WorktreeStatus
  merge: ManualMergeView
  results: MergeResultsView
  targetChanges: Record<string, FlowChangeSet>
  /** Diffs of the Flow files by path (the diff tab detail); other paths get `fileDiff`. */
  fileDiffs: Record<string, FlowFileDiff>
  /** What the work base read of a Flow answers. */
  workBase: Partial<FlowWorkBase>
}

const clone = <T>(value: T): T => JSON.parse(JSON.stringify(value)) as T

// A listed row is the head, the index and the working file seen through letters: `staged` is head against index,
// `unstaged` is index against working file, `untracked` is a working file the index does not have. Every operation changes
// only the side the server changes, and a row with no change left is no longer listed. Hidden entries are never listed, so
// the fake only carries their counts.

/** What the server recomputes for a row it touched: why it is protected and what can be done with it. */
function classified(file: WorktreeFile): WorktreeFile {
  const unsupported = file.staged === 'U' ? 'unmerged' : file.staged === 'T' || file.unstaged === 'T' ? 'type_change' : null
  const protectedReason =
    file.fileClass === 'unverified'
      ? 'ownership_unavailable'
      : file.fileClass === 'managed'
        ? 'managed'
        : file.fileClass === 'excluded'
          ? file.inHead
            ? null
            : 'excluded_new'
          : file.fileClass === 'normal'
            ? null
            : file.protectedReason
  const mutable = protectedReason === null && unsupported === null
  return {
    ...file,
    unsupported,
    protectedReason,
    canStage: mutable,
    canUnstage: !!file.staged,
    canRevert: mutable && file.inHead,
    canRemove: mutable && !file.inHead,
  }
}

const hasChange = (file: WorktreeFile) => !!file.staged || !!file.unstaged || file.untracked
// An untracked new file under an exclusion rule is counted, not listed.
const listed = (file: WorktreeFile) => !(file.fileClass === 'excluded' && !file.inHead && file.untracked && !file.staged)

// Stage: the index takes the working file (a missing working file stages the deletion).
function staged(file: WorktreeFile): WorktreeFile | null {
  if (file.untracked) return { ...file, staged: file.inHead ? 'M' : 'A', unstaged: null, untracked: false }
  if (file.unstaged === 'D') return file.inHead ? { ...file, staged: 'D', unstaged: null } : null
  if (file.unstaged) return { ...file, staged: file.inHead ? 'M' : 'A', unstaged: null }
  return file
}

// Unstage: the index goes back to the head; the working file stays as it is.
function unstaged(file: WorktreeFile): WorktreeFile | null {
  if (!file.staged) return file
  if (!file.inHead) return file.unstaged === 'D' ? null : { ...file, staged: null, unstaged: null, untracked: true }
  const workingGone = file.staged === 'D' ? !file.untracked : file.unstaged === 'D'
  const work = workingGone ? 'D' : (file.unstaged ?? (file.staged === 'T' ? 'T' : 'M'))
  return { ...file, staged: null, unstaged: work, untracked: false }
}

// Commit: the head takes the whole index; the unstaged part of the same file stays.
function committed(file: WorktreeFile): WorktreeFile | null {
  if (!file.staged) return file
  if (file.staged === 'D') return file.untracked ? { ...file, inHead: false, staged: null } : null
  return { ...file, inHead: true, staged: null }
}

interface Settled {
  files: WorktreeFile[]
  /** Rows that became an unlisted excluded new file. */
  unlisted: number
}

// Apply `step` to the chosen rows, reclassify what changed and drop rows with no change left.
function settleRows(files: WorktreeFile[], chosen: (file: WorktreeFile) => boolean, step: (file: WorktreeFile) => WorktreeFile | null): Settled {
  const result: WorktreeFile[] = []
  let unlisted = 0
  for (const file of files) {
    const next = chosen(file) ? step(file) : file
    if (next === file) result.push(file)
    else if (next && hasChange(next)) {
      if (listed(next)) result.push(classified(next))
      else unlisted += 1
    }
  }
  return { files: result, unlisted }
}

// Counts after a change: listed rows are recounted; what the server counted beyond the listed rows (hidden or unlisted
// entries) carries over, except the hidden staged entries a full unstage released.
function countsAfter(before: WorktreeStatus, after: Settled, releasedHiddenStage: number): WorktreeCounts {
  const of = (files: WorktreeFile[]) => ({
    staged: files.filter((f) => f.staged).length,
    unstaged: files.filter((f) => f.unstaged).length,
    untracked: files.filter((f) => f.untracked).length,
    managedDirty: files.filter((f) => f.fileClass === 'managed').length,
    unsupported: files.filter((f) => f.unsupported).length,
  })
  const was = of(before.files)
  const now = of(after.files)
  const beyond = (key: keyof typeof was) => Math.max(0, (before.counts[key] ?? 0) - was[key])
  return {
    changed: after.files.length,
    staged: now.staged + beyond('staged') - releasedHiddenStage,
    unstaged: now.unstaged + beyond('unstaged'),
    untracked: now.untracked + beyond('untracked') + after.unlisted,
    excludedNewUntracked: (before.counts.excludedNewUntracked ?? 0) + after.unlisted,
    hidden: before.counts.hidden ?? 0,
    managedDirty: now.managedDirty + beyond('managedDirty'),
    unsupported: now.unsupported + beyond('unsupported'),
  }
}

// Staged entries the server counted but did not list (hidden ones).
const unlistedStage = (status: WorktreeStatus) => Math.max(0, (status.counts.staged ?? 0) - status.files.filter((f) => f.staged).length)

const toSlashes = (paths: string[]) => paths.map((p) => p.replace(/\\/g, '/'))

/**
 * Make a GitWorktreeSource over the state `init` changes; hand `overrides` for methods to answer differently, and pair it
 * with `createGitSourceFake({}, { worktree: fake.source })`. The fingerprints follow the result: a changed index or head
 * gives a new `indexToken` and `worktreeToken`, a changed working file only a new `worktreeToken`, a no-op keeps both.
 * Generated tokens are `ix-2` / `wt-2`, and so on; the head of a commit is its `commitSha`. A call of any method is written
 * to `calls`, and `once` changes the answer of the next call.
 */
export function createWorktreeSourceFake(init: Partial<WorktreeFakeState> = {}, overrides: Partial<GitWorktreeSource> = {}) {
  const db: WorktreeFakeState = {
    status: worktreeStatus(),
    merge: manualMergeView(),
    results: mergeResults(),
    targetChanges: {},
    fileDiffs: {},
    workBase: {},
    ...init,
  }
  let generation = 1
  let commits = 0

  const admit = (token: { worktree?: string | null; index?: string | null }) => {
    if (!db.status.worktreeAvailable) throw gitError(409, 'invalid_state')
    if (token.worktree != null && token.worktree !== db.status.worktreeToken) throw gitError(409, 'worktree_changed')
    if (token.index != null && token.index !== db.status.indexToken) throw gitError(409, 'worktree_changed')
  }
  const rowOf = (path: string) => db.status.files.find((f) => f.path === path)

  // Store the new state; `index` means the index or head changed, `work` that a working file changed.
  const store = (after: Settled, change: { index: boolean; work: boolean }, fields: Partial<WorktreeStatus> = {}, releasedHiddenStage = 0) => {
    const before = db.status
    const next: WorktreeStatus = {
      ...before,
      ...fields,
      files: after.files,
      counts: countsAfter(before, after, releasedHiddenStage),
    }
    if (change.index || change.work) {
      generation += 1
      next.worktreeToken = `wt-${generation}`
      if (change.index) next.indexToken = `ix-${generation}`
    }
    db.status = next
    return clone(next)
  }

  const changeIndex = (selection: WorktreeSelection, worktreeToken: string | null, unstage: boolean) => {
    admit({ worktree: worktreeToken })
    const before = db.status
    const all = 'all' in selection
    const paths = all ? [] : toSlashes(selection.paths)
    const refused = paths.some((path) => {
      const row = rowOf(path)
      return !row || (unstage ? !row.staged : !row.canStage)
    })
    if (refused) throw gitError(409, 'path_protected')
    const chosen = (f: WorktreeFile) => (all ? (unstage ? !!f.staged : f.canStage) : paths.includes(f.path))
    // The index changes only for rows whose index differs from the side it takes.
    const index = before.files.some((f) => chosen(f) && (unstage ? !!f.staged : !!f.unstaged || f.untracked))
    const released = unstage && all ? unlistedStage(before) : 0
    const skipped = { managed: 0, hidden: 0, excludedNew: 0, unsupported: 0 }
    if (all && !unstage) {
      skipped.hidden = before.counts.hidden ?? 0
      skipped.excludedNew = before.counts.excludedNewUntracked ?? 0
      for (const f of before.files.filter((row) => !row.canStage)) {
        if (f.unsupported) skipped.unsupported += 1
        else if (f.fileClass === 'managed') skipped.managed += 1
        else skipped.excludedNew += 1
      }
    }
    const applied = before.files.filter(chosen).map((f) => f.path)
    const after = settleRows(before.files, chosen, unstage ? unstaged : staged)
    const status = store(after, { index: index || released > 0, work: false }, {}, released)
    return { applied, appliedHiddenCount: released, skipped, status, statusError: null }
  }

  const changeFiles = (paths: string[], worktreeToken: string | null, remove: boolean) => {
    admit({ worktree: worktreeToken })
    const selected = toSlashes(paths)
    const rows = selected.map(rowOf)
    if (rows.some((row) => row && (row.inHead ? !row.canRevert : !row.canRemove))) throw gitError(409, 'path_protected')
    if (remove && rows.some((row) => row?.inHead)) throw gitError(422, 'existing_path_use_revert')
    if (!remove && rows.some((row) => row && !row.inHead)) throw gitError(422, 'new_path_use_remove')
    const chosen = (f: WorktreeFile) => selected.includes(f.path)
    const touched = db.status.files.filter(chosen)
    // Revert puts index and working file back to the head, remove drops both: the index changes only where something was
    // staged, the working file wherever it differed or existed.
    const index = touched.some((f) => !!f.staged)
    const work = touched.some((f) => (remove ? f.unstaged !== 'D' : true))
    const status = store(settleRows(db.status.files, chosen, () => null), { index, work })
    const done = remove ? 'removed' : 'reverted'
    return {
      results: selected.map((path) => ({ path, result: touched.some((f) => f.path === path) ? done : 'not_changed' })),
      status,
      statusError: null,
    }
  }

  const methods = {
    loadStatus: async () => clone(db.status),
    stage: async (_gid: string, selection: WorktreeSelection, worktreeToken: string | null = null) => changeIndex(selection, worktreeToken, false),
    unstage: async (_gid: string, selection: WorktreeSelection, worktreeToken: string | null = null) => changeIndex(selection, worktreeToken, true),
    commit: async (_gid: string, message: string, indexToken: string | null = null) => {
      admit({ index: indexToken })
      const subject = message.trim()
      if (!subject) throw gitError(422, 'commit_message_required')
      const before = db.status
      const stagedRows = before.files.filter((f) => f.staged)
      const hiddenStage = unlistedStage(before)
      if (!stagedRows.length && !hiddenStage) throw gitError(422, 'nothing_staged')
      if (stagedRows.some((f) => f.staged === 'U' || f.staged === 'T')) throw gitError(409, 'index_entry_unsupported')
      if (hiddenStage || stagedRows.some((f) => f.protectedReason === 'managed' || f.protectedReason === 'excluded_new')) {
        throw gitError(409, 'staged_protected_paths')
      }
      commits += 1
      const commitSha = `c${commits}`.padEnd(40, 'c')
      const committedPaths = stagedRows.map((f) => f.path)
      const range = before.committed
      const status = store(
        settleRows(before.files, (f) => !!f.staged, committed),
        // A new head is a new index fingerprint, and the worktree fingerprint contains it.
        { index: true, work: false },
        {
          head: commitSha,
          // Display only; assumes the committed paths were not in the range yet.
          committed: range && {
            commitCount: (range.commitCount ?? 0) + 1,
            changedFileCount: (range.changedFileCount ?? 0) + committedPaths.length,
          },
        },
      )
      return {
        commitSha,
        commit: commitSha.slice(0, 7),
        subject,
        committedPaths,
        committedCount: committedPaths.length,
        status,
        statusError: null,
      }
    },
    revert: async (_gid: string, paths: string[], worktreeToken: string | null = null) => changeFiles(paths, worktreeToken, false),
    remove: async (_gid: string, paths: string[], worktreeToken: string | null = null) => changeFiles(paths, worktreeToken, true),
    suggestCommitMessage: async (_gid: string, providerId: string) => ({
      suggested: 'feat(git): draft subject',
      providerId,
      stagedCount: db.status.counts.staged,
      inputTruncated: false,
      head: db.status.head,
      indexToken: db.status.indexToken,
    }),
    loadManualMerge: async () => clone(db.merge),
    manualMerge: async (_gid: string, target: string | null, push: boolean) => ({
      status: 'merged',
      groupStatus: 'none',
      worktreeKept: true,
      action: push ? 'merge' : 'merge_only',
      targetBranch: target ?? db.merge.defaultTarget,
      mergeCommit: 'aaaaaaa',
      mergeCommitSha: 'a'.repeat(40),
      pushed: push,
      recovered: false,
      mergeId: 11,
      conflictFileCount: 0,
      excludedArtifactCount: 0,
      jobId: 'job-1',
    }),
    loadMergeResults: async () => clone(db.results),
    pushMergeResult: async (_gid: string, mergeId: number, mergeCommit: string) => {
      const row = db.results.results.find((r) => r.mergeId === mergeId)
      return {
        pushedRef: row ? `refs/heads/${row.target.targetBranch}` : null,
        pushedHead: mergeCommit,
        targetBranch: row?.target.targetBranch ?? null,
        isProjectBase: row?.target.isProjectBase ?? false,
        mergeId,
        mergeCommit,
        alreadyPublished: false,
        jobId: 'job-2',
        phase: 'done',
      }
    },
    fetchRefs: async (): Promise<RefsFetchResult> => ({ fetched: true, baseBranch: 'v0.2', aheadCount: 0, behindCount: 0, group: null }),
    loadTargetChanges: async (_pid: string, groupId: string, target: string): Promise<FlowChangeSet> =>
      clone(db.targetChanges[target] ?? { groupId, branch: 'flowgate_v02_0008', commit: 'h1', baseBranch: target, changes: [] }),
    loadFileDiff: async (_pid: string, groupId: string, path: string, compareBase: string | null): Promise<FlowFileDiff> =>
      clone(db.fileDiffs[path] ?? fileDiff(path, { groupId, baseBranch: compareBase ?? db.status.floor.workBaseRef ?? 'v0.2' })),
    loadWorkBase: async (groupId: string): Promise<FlowWorkBase> => flowWorkBase(groupId, clone(db.workBase)),
    ...overrides,
  } satisfies GitWorktreeSource
  return { db, ...recordCalls<GitWorktreeSource>(methods) }
}
