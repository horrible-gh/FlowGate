// Group worktree answers of api.ts read into the model: error details, E1 status, E8 view, E10 rows and E12 refs.
import type { GitExecution } from './gitExecution'
import {
  call,
  countMap,
  flag,
  flagOrNull,
  gitErrorOf,
  idOrNull,
  int,
  isRecord,
  num,
  pathOrNull,
  records,
  str,
  strings,
  toSlashes,
  type Envelope,
} from './apiWire'
import type {
  ManualMergeBlock,
  ManualMergePreview,
  ManualMergeTarget,
  ManualMergeView,
  MergeResultRemote,
  MergeResultRow,
  MergeResultTarget,
  MergeResultsView,
  RefsFetchBranchState,
  RefsFetchGroup,
  RefsFetchGroupResult,
  WorktreeBlocker,
  WorktreeBodyError,
  WorktreeErrorDetails,
  WorktreeFile,
  WorktreeRequestFailure,
  WorktreeSelection,
  WorktreeStageLetter,
  WorktreeStatus,
  WorktreeStatusAfter,
  WorktreeWorkLetter,
} from './types'

/** Only the detail keys the screen reads (0066 D#2 §5-1); paths and texts are dropped. */
export function worktreeErrorDetails(value: unknown): WorktreeErrorDetails {
  const raw = isRecord(value) ? value : {}
  return {
    reason: str(raw.reason),
    jobId: idOrNull(raw.job_id),
    mergeId: int(raw.merge_id),
    latestMergeId: int(raw.latest_merge_id),
    sessionKind: str(raw.session_kind),
    targetFastForwarded: flagOrNull(raw.target_fast_forwarded),
    pushVia: str(raw.push_via),
    count: num(raw.count),
    counts: countMap(raw.counts),
    protectedUncommitted: num(raw.protected_uncommitted),
    cause: str(raw.cause),
  }
}

/** The code and the allowed details of what a Group worktree call threw. */
export function worktreeErrorOf(error: unknown): WorktreeRequestFailure {
  const normalized = gitErrorOf(error)
  return {
    code: normalized.code,
    httpStatus: normalized.status,
    network: normalized.network,
    details: worktreeErrorDetails(normalized.details),
  }
}

// An error the server put inside an answer body ({ code, message, details }).
export function bodyError(value: unknown): WorktreeBodyError | null {
  if (!isRecord(value)) return null
  const code = str(value.code)
  return code ? { code, details: worktreeErrorDetails(value.details) } : null
}

export type ResultEnvelope = Envelope & { result?: unknown }

export async function resultOf(request: () => Promise<{ data: ResultEnvelope; status?: number }>): Promise<Record<string, unknown>> {
  const data = await call(request)
  return isRecord(data.result) ? data.result : {}
}

export function executionOf(raw: Record<string, unknown>): GitExecution | null {
  const value = raw.execution
  if (!isRecord(value) || typeof value.jobId !== 'string' || !Array.isArray(value.steps)
    || !Array.isArray(value.completed) || typeof value.cursor !== 'number'
    || !['commit', 'merge', 'push'].includes(String(value.scope))
    || !['running', 'stopped', 'remaining', 'complete'].includes(String(value.status))) return null
  return value as unknown as GitExecution
}

const STAGE_LETTERS: readonly string[] = ['A', 'M', 'D', 'T', 'U']
const WORK_LETTERS: readonly string[] = ['M', 'D', 'T']

function toWorktreeFile(raw: Record<string, unknown>): WorktreeFile | null {
  const path = pathOrNull(raw.path)
  if (!path) return null
  const staged = str(raw.staged)
  const unstaged = str(raw.unstaged)
  return {
    path,
    inHead: flag(raw.in_head),
    staged: staged && STAGE_LETTERS.includes(staged) ? (staged as WorktreeStageLetter) : null,
    unstaged: unstaged && WORK_LETTERS.includes(unstaged) ? (unstaged as WorktreeWorkLetter) : null,
    untracked: flag(raw.untracked),
    fileClass: str(raw.class),
    protectedReason: str(raw.protected_reason),
    unsupported: str(raw.unsupported),
    canStage: flag(raw.can_stage),
    canUnstage: flag(raw.can_unstage),
    canRevert: flag(raw.can_revert),
    canRemove: flag(raw.can_remove),
    insertions: num(raw.insertions),
    deletions: num(raw.deletions),
  }
}

export function toWorktreeStatus(raw: Record<string, unknown>, groupId: string): WorktreeStatus {
  const state = isRecord(raw.git_state) ? raw.git_state : {}
  const floor = isRecord(raw.floor) ? raw.floor : {}
  const committed = isRecord(raw.committed) ? raw.committed : null
  const counts = isRecord(raw.counts) ? raw.counts : {}
  const ownership = isRecord(raw.ownership) ? raw.ownership : {}
  return {
    groupId: str(raw.group_id) ?? groupId,
    branch: str(raw.branch),
    head: str(raw.head),
    worktreeAvailable: flag(raw.worktree_available),
    worktreeToken: str(raw.worktree_token),
    indexToken: str(raw.index_token),
    gitState: {
      status: str(state.status),
      rootWfDone: flag(state.root_wf_done),
      finalApprovalBound: flag(state.final_approval_bound),
    },
    floor: {
      workBaseRef: str(floor.work_base_ref),
      scopeBaseSha: str(floor.scope_base_sha),
      workBaseSha: str(floor.work_base_sha),
      workBaseSyncSha: str(floor.work_base_sync_sha),
      workBaseState: str(floor.work_base_state),
      error: bodyError(floor.error),
    },
    committed: committed
      ? { commitCount: num(committed.commit_count), changedFileCount: num(committed.changed_file_count) }
      : null,
    files: records(raw.files)
      .map(toWorktreeFile)
      .filter((f): f is WorktreeFile => f !== null),
    // Exactly the server values: not filled with 0, not recounted from `files`.
    counts: {
      changed: num(counts.changed),
      staged: num(counts.staged),
      unstaged: num(counts.unstaged),
      untracked: num(counts.untracked),
      excludedNewUntracked: num(counts.excluded_new_untracked),
      hidden: num(counts.hidden),
      managedDirty: num(counts.managed_dirty),
      unsupported: num(counts.unsupported),
    },
    ownership: { available: flag(ownership.available), reason: str(ownership.reason) },
    blockers: records(raw.blockers)
      .map((b) => ({
        code: str(b.code),
        operations: strings(b.operations),
        // session_open (flowgate.v02test.0068): carried only when the server names the session.
        ...(str(b.session_kind) !== null ? { sessionKind: str(b.session_kind) } : {}),
        ...(num(b.merge_id) !== null ? { mergeId: num(b.merge_id) } : {}),
      }))
      .filter((b): b is WorktreeBlocker => b.code !== null),
  }
}

// The refreshed E1 status of an E2–E6 answer; null with the server's code when it failed.
export function statusAfter(raw: Record<string, unknown>, groupId: string): WorktreeStatusAfter {
  const status = isRecord(raw.status) ? toWorktreeStatus(raw.status, groupId) : null
  return { status, statusError: status ? null : str(raw.status_error) ?? 'status_unavailable' }
}

// `paths` and `all` never go out together (the server refuses that with 422).
export function selectionBody(selection: WorktreeSelection, worktreeToken: string | null): Record<string, unknown> {
  const body: Record<string, unknown> = 'all' in selection ? { all: true } : { paths: selection.paths.map(toSlashes) }
  if (worktreeToken) body.worktree_token = worktreeToken
  return body
}

function toManualMergePreview(value: unknown): ManualMergePreview | null {
  if (!isRecord(value)) return null
  return {
    targetBranch: str(value.target_branch),
    workBaseRef: str(value.work_base_ref),
    projectBaseBranch: str(value.project_base_branch),
    isWorkBase: flag(value.is_work_base),
    isProjectBase: flag(value.is_project_base),
    incomingWorkBaseCommits: num(value.incoming_work_base_commits),
    warnings: strings(value.warnings),
    error: bodyError(value.error),
  }
}

export function toManualMergeView(raw: Record<string, unknown>): ManualMergeView {
  const approval = isRecord(raw.approval) ? raw.approval : {}
  const uncommitted = isRecord(raw.uncommitted) ? raw.uncommitted : null
  const graph = isRecord(raw.graph) ? raw.graph : null
  return {
    canMerge: flag(raw.can_merge),
    blocked: records(raw.blocked)
      .map((b) => {
        const error = bodyError(b)
        return error ? { code: error.code, reason: error.details.reason, details: error.details } : null
      })
      .filter((b): b is ManualMergeBlock => b !== null),
    admissionBasis: str(raw.admission_basis),
    approval: {
      acDocId: str(approval.ac_doc_id),
      status: str(approval.status),
      finalApprovalBound: flag(approval.final_approval_bound),
    },
    defaultTarget: str(raw.default_target),
    targets: records(raw.targets)
      .map((t) => ({
        name: str(t.name),
        kind: str(t.kind),
        eligible: flag(t.eligible),
        blockedReason: str(t.blocked_reason),
        isWorkBase: flag(t.is_work_base),
      }))
      .filter((t): t is ManualMergeTarget => t.name !== null),
    preview: toManualMergePreview(raw.preview),
    commitCount: num(raw.commit_count),
    floorError: bodyError(raw.floor_error),
    ...('work_base_behind' in raw ? { workBaseBehind: num(raw.work_base_behind) } : {}),
    aheadOfTarget: num(raw.ahead_of_target),
    aheadCommits: num(raw.ahead_commits),
    aheadMerges: num(raw.ahead_merges),
    contentChanges: flagOrNull(raw.content_changes),
    mergeNeeded: flag(raw.merge_needed),
    recovery: flag(raw.recovery),
    uncommitted: uncommitted
      ? {
          blocking: num(uncommitted.blocking),
          counts: countMap(uncommitted.counts),
          protectedUncommitted: num(uncommitted.protected_uncommitted),
          reason: str(uncommitted.reason),
        }
      : null,
    graph: graph
      ? { runPresent: flagOrNull(graph.run_present), blocker: str(graph.blocker), gateOpen: flagOrNull(graph.gate_open) }
      : null,
  }
}

function toMergeResultTarget(value: unknown): MergeResultTarget | null {
  if (!isRecord(value)) return null
  const targetBranch = str(value.target_branch)
  return targetBranch ? { targetBranch, isProjectBase: flag(value.is_project_base) } : null
}

function toMergeResultRemote(value: unknown): MergeResultRemote {
  const raw = isRecord(value) ? value : {}
  return {
    measured: flag(raw.measured),
    remoteBranchMissing: flagOrNull(raw.remote_branch_missing),
    localAheadCount: num(raw.local_ahead_count),
    containsMergeCommit: flagOrNull(raw.contains_merge_commit),
  }
}

export function toMergeResultsView(raw: Record<string, unknown>): MergeResultsView {
  return {
    groupStatus: str(raw.group_status),
    results: records(raw.results)
      .map((r): MergeResultRow | null => {
        const mergeId = int(r.merge_id)
        const target = toMergeResultTarget(r.target)
        if (mergeId === null || !target) return null
        return {
          mergeId,
          target,
          mergeCommit: str(r.merge_commit),
          pushed: flag(r.pushed),
          recovered: flag(r.recovered),
          completedAt: str(r.completed_at),
          remote: toMergeResultRemote(r.remote),
          pushAvailable: flag(r.push_available),
          pushBlockedReason: str(r.push_blocked_reason),
        }
      })
      .filter((r): r is MergeResultRow => r !== null),
    pushCandidates: num(raw.push_candidates) ?? 0,
    groupBlocker: str(raw.group_blocker),
  }
}

function toBranchState(raw: Record<string, unknown>): RefsFetchBranchState {
  return {
    branch: str(raw.branch),
    remoteBranchMissing: flagOrNull(raw.remote_branch_missing),
    aheadCount: num(raw.ahead_count),
    behindCount: num(raw.behind_count),
  }
}

export function toRefsFetchGroup(value: unknown): RefsFetchGroup | null {
  if (!isRecord(value)) return null
  const groupId = str(value.group_id)
  if (!groupId) return null
  const workBase = isRecord(value.work_base) ? value.work_base : {}
  return {
    groupId,
    workBaseRef: str(workBase.work_base_ref),
    workBase: toBranchState(workBase),
    results: records(value.results)
      .map((r): RefsFetchGroupResult | null => {
        const mergeId = int(r.merge_id)
        const target = toMergeResultTarget(r.target)
        if (mergeId === null || !target) return null
        return {
          mergeId,
          target,
          remote: toMergeResultRemote(r.remote),
          pushAvailable: flag(r.push_available),
          pushBlockedReason: str(r.push_blocked_reason),
        }
      })
      .filter((r): r is RefsFetchGroupResult => r !== null),
    pushCandidates: num(value.push_candidates) ?? 0,
    groupBlocker: str(value.group_blocker),
  }
}
