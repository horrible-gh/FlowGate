// Test data of the worktree part: a worktree status with its files, the manual merge view, merge results, a work base and a file diff.
import type { FlowFileDiff, FlowWorkBase } from '@/features/project'
import type {
  ManualMergeView,
  MergeResultRow,
  MergeResultsView,
  WorktreeErrorDetails,
  WorktreeFile,
  WorktreeStatus,
} from '@/features/git/types'
import { GIT_GROUP_ID, GIT_PROJECT_ID } from '@testkit/seed/features/git/gitSourceFake'

/** Detail values of an error with nothing set. */
export function noDetails(overrides: Partial<WorktreeErrorDetails> = {}): WorktreeErrorDetails {
  return {
    reason: null,
    jobId: null,
    mergeId: null,
    latestMergeId: null,
    sessionKind: null,
    targetFastForwarded: null,
    pushVia: null,
    count: null,
    counts: {},
    protectedUncommitted: null,
    cause: null,
    ...overrides,
  }
}

/** A listed worktree file: an existing path with an unstaged change, which can be staged. */
export function worktreeFile(path: string, overrides: Partial<WorktreeFile> = {}): WorktreeFile {
  return {
    path,
    inHead: true,
    staged: null,
    unstaged: 'M',
    untracked: false,
    fileClass: 'normal',
    protectedReason: null,
    unsupported: null,
    canStage: true,
    canUnstage: false,
    canRevert: true,
    canRemove: false,
    insertions: 1,
    deletions: 0,
    ...overrides,
  }
}

/** A worktree status whose counts follow `files` (give `counts` to state other server values). */
export function worktreeStatus(overrides: Partial<WorktreeStatus> = {}): WorktreeStatus {
  const { files: given, counts, ...rest } = overrides
  const files = given ?? [worktreeFile('src/a.ts')]
  return {
    groupId: GIT_GROUP_ID,
    branch: 'flowgate_v02_0008',
    head: 'h1',
    worktreeAvailable: true,
    worktreeToken: 'wt-1',
    indexToken: 'ix-1',
    gitState: { status: 'none', rootWfDone: false, finalApprovalBound: false },
    floor: {
      workBaseRef: 'v0.2',
      scopeBaseSha: 'f1',
      workBaseSha: 'f1',
      workBaseSyncSha: null,
      workBaseState: 'verified',
      error: null,
    },
    committed: { commitCount: 0, changedFileCount: 0 },
    ownership: { available: true, reason: null },
    blockers: [],
    ...rest,
    files,
    counts: counts ?? {
      changed: files.length,
      staged: files.filter((f) => f.staged).length,
      unstaged: files.filter((f) => f.unstaged).length,
      untracked: files.filter((f) => f.untracked).length,
      excludedNewUntracked: 0,
      hidden: 0,
      managedDirty: 0,
      unsupported: 0,
    },
  }
}

/** A manual merge view: the work base is the default target and the merge is admitted. */
export function manualMergeView(overrides: Partial<ManualMergeView> = {}): ManualMergeView {
  return {
    workBaseBehind: 0,
    canMerge: true,
    blocked: [],
    admissionBasis: 'wf_done',
    approval: { acDocId: null, status: null, finalApprovalBound: false },
    defaultTarget: 'v0.2',
    targets: [
      { name: 'v0.2', kind: 'base', eligible: true, blockedReason: null, isWorkBase: true },
      { name: 'release', kind: 'local', eligible: true, blockedReason: null, isWorkBase: false },
    ],
    preview: {
      targetBranch: 'v0.2',
      workBaseRef: 'v0.2',
      projectBaseBranch: 'v0.2',
      isWorkBase: true,
      isProjectBase: true,
      incomingWorkBaseCommits: null,
      warnings: [],
      error: null,
    },
    commitCount: 1,
    floorError: null,
    aheadOfTarget: 1,
    mergeNeeded: true,
    recovery: false,
    uncommitted: { blocking: 0, counts: {}, protectedUncommitted: 0, reason: null },
    graph: { runPresent: false, blocker: null, gateOpen: false },
    ...overrides,
  }
}

export function mergeResultRow(overrides: Partial<MergeResultRow> = {}): MergeResultRow {
  return {
    mergeId: 11,
    target: { targetBranch: 'v0.2', isProjectBase: true },
    mergeCommit: 'a'.repeat(40),
    pushed: false,
    recovered: false,
    completedAt: '2026-10-16T10:21:00+09:00',
    remote: { measured: true, remoteBranchMissing: false, localAheadCount: 1, containsMergeCommit: false },
    pushAvailable: true,
    pushBlockedReason: null,
    ...overrides,
  }
}

export function mergeResults(overrides: Partial<MergeResultsView> = {}): MergeResultsView {
  const results = overrides.results ?? []
  return {
    groupStatus: 'none',
    results,
    pushCandidates: results.filter((r) => r.pushAvailable).length,
    groupBlocker: null,
    ...overrides,
  }
}

/** The work base answer of a Flow in the project of the Git test data (effective ref `v0.2`). */
export function flowWorkBase(groupId: string = GIT_GROUP_ID, overrides: Partial<FlowWorkBase> = {}): FlowWorkBase {
  return {
    groupId,
    projectId: GIT_PROJECT_ID,
    gitEnabled: true,
    workBaseRef: 'v0.2',
    effectiveWorkBaseRef: 'v0.2',
    workBaseLocked: false,
    lockEvidence: [],
    workBaseEditable: true,
    reason: null,
    canEdit: true,
    ...overrides,
  }
}

/** A Flow file diff with one changed line: `old <path>` becomes `new <path>`. */
export function fileDiff(path: string, overrides: Partial<FlowFileDiff> = {}): FlowFileDiff {
  const side = (content: string) => ({ exists: true, binary: false, truncated: false, size: content.length, content })
  return {
    groupId: GIT_GROUP_ID,
    branch: 'flowgate_v02_0008',
    commit: null,
    baseBranch: 'v0.2',
    mergeBase: 'f1',
    path,
    status: 'M',
    old: side(`old ${path}\nsame\n`),
    new: side(`new ${path}\nsame\n`),
    ...overrides,
  }
}
