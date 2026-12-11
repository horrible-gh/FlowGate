import { getRequest } from '@shared/api'
import { branchOrNull, countOrNull, loadError, projectGitPath, toSlashes } from './gitApiShared'
import type {
  BaseFileDiff,
  FlowAiActivity,
  FlowGitExecution,
  MergeReviewFileDiff,
  ProjectGitPendingPlan,
  ProjectGitPendingRow,
  ProjectGitStatus,
  ProjectGitUnpushed,
  ProjectGitUnpushedMerge,
} from './types'

// ── Flow file context ─────────────────────────────────────────
// Same server contracts the v0.1 Dashboard explorer reads (git/status, group tree,
// group changes/diff, ai-invoke/active); only the transport shapes and normalization live
// here. In-flight GET coalescing comes from `@shared/api` getRequest itself.

interface RawGitSlot {
  group_id: string
  branch?: string | null
  status?: string | null
  writable?: boolean
}

interface RawGitPendingRow {
  group_id: string
  status?: string | null
  merge_id?: number | null
  ac_doc_id?: string | null
  review_state?: string | null
  final_approval_bound?: boolean | null
  // S1 working names; absent on a server without S1.
  planned_action?: string | null
  planned_target_branch?: string | null
}

interface RawGitStatus {
  enabled?: boolean
  // The server fills an unset Base with its legacy main branch; base_branch_configured says
  // whether base_branch is the stored Project Base or that fallback.
  base_branch?: string | null
  base_branch_configured?: boolean | null
  slots?: RawGitSlot[] | null
  pending?: RawGitPendingRow[] | null
  base_dirty?: {
    files?: string[] | null
    merge_in_progress?: unknown
    ai_run?: unknown
  } | null
  base_untracked?: {
    files?: string[] | null
    truncated?: boolean | null
    // S2 working name; absent on a server without S2.
    total?: number | null
  } | null
  // Base against its remote (local refs only).
  ahead_count?: number | null
  behind_count?: number | null
  unpushed?: RawGitUnpushed | null
}

interface RawGitUnpushed {
  count?: number | null
  commit_count?: number | null
  measured?: boolean | null
  remote_branch_missing?: boolean | null
  local_commit_count?: number | null
  merges?: Array<RawGitUnpushedMerge | null> | null
}

interface RawGitUnpushedMerge {
  merge_commit?: string | null
  group_id?: string | null
  subject?: string | null
  merged_at?: string | null
  can_unmerge?: boolean | null
  blocked_reason?: string | null
}

// S1 is detected by the field being there at all, not by its value (0033-D §3.4).
function toPendingPlan(raw: RawGitPendingRow): ProjectGitPendingPlan | null {
  if (!('planned_action' in raw) && !('planned_target_branch' in raw)) return null
  return {
    action: branchOrNull(raw.planned_action),
    targetBranch: branchOrNull(raw.planned_target_branch),
  }
}

function toPendingRow(raw: RawGitPendingRow): ProjectGitPendingRow {
  return {
    groupId: raw.group_id,
    status: raw.status ?? '',
    mergeId: typeof raw.merge_id === 'number' ? raw.merge_id : null,
    acDocId: raw.ac_doc_id || null,
    reviewState: raw.review_state || null,
    finalApprovalBound: raw.final_approval_bound === true,
    plan: toPendingPlan(raw),
  }
}

const pathList = (files: string[] | null | undefined) =>
  (files ?? []).filter((f) => typeof f === 'string' && f).map(toSlashes)

// an unmeasured Base keeps its counts null, never 0.
function toUnpushed(raw: RawGitUnpushed | null | undefined): ProjectGitUnpushed | null {
  if (!raw || typeof raw !== 'object') return null
  const measured = raw.measured === true
  return {
    count: measured ? countOrNull(raw.count) : null,
    commitCount: measured ? countOrNull(raw.commit_count) : null,
    measured,
    remoteBranchMissing: typeof raw.remote_branch_missing === 'boolean' ? raw.remote_branch_missing : null,
    localCommitCount: countOrNull(raw.local_commit_count),
    merges: (raw.merges ?? [])
      .filter((m): m is RawGitUnpushedMerge => !!m && !!branchOrNull(m.merge_commit))
      .map(
        (m): ProjectGitUnpushedMerge => ({
          mergeCommit: branchOrNull(m.merge_commit) as string,
          groupId: branchOrNull(m.group_id),
          subject: typeof m.subject === 'string' ? m.subject : null,
          mergedAt: branchOrNull(m.merged_at),
          canUnmerge: m.can_unmerge === true,
          blockedReason: branchOrNull(m.blocked_reason),
        }),
      ),
  }
}

function toGitStatus(raw: RawGitStatus): ProjectGitStatus {
  const untracked = raw.base_untracked ?? {}
  return {
    enabled: raw.enabled === true,
    // Only a Base the server confirms as configured counts. Its main-branch fallback for an
    // unset Base — or a server too old to say — is unresolved, never a comparison base.
    baseBranch: raw.base_branch_configured === true ? branchOrNull(raw.base_branch) : null,
    slots: (raw.slots ?? []).map((slot) => ({
      groupId: slot.group_id,
      branch: slot.branch ?? null,
      status: slot.status ?? '',
      writable: slot.writable === true,
    })),
    pending: (raw.pending ?? []).filter((row) => row && row.group_id).map(toPendingRow),
    baseDirty: {
      files: pathList(raw.base_dirty?.files),
      mergeInProgress: !!raw.base_dirty?.merge_in_progress,
      aiRun: !!raw.base_dirty?.ai_run,
    },
    baseUntracked: {
      files: pathList(untracked.files),
      truncated: untracked.truncated === true,
      total: typeof untracked.total === 'number' && Number.isFinite(untracked.total) ? untracked.total : null,
    },
    // only what the server sends; an absent field stays out of the model.
    ...('ahead_count' in raw ? { aheadCount: countOrNull(raw.ahead_count) } : {}),
    ...('behind_count' in raw ? { behindCount: countOrNull(raw.behind_count) } : {}),
    ...('unpushed' in raw ? { unpushed: toUnpushed(raw.unpushed) } : {}),
  }
}

/** GET /api/v1/projects/{pid}/git/status — null when the server has no status for it. */
export async function fetchProjectGitStatus(projectId: string): Promise<ProjectGitStatus | null> {
  try {
    const response = await getRequest<{ status?: RawGitStatus | null }>(`${projectGitPath(projectId)}/status`)
    const raw = response.data?.status
    return raw ? toGitStatus(raw) : null
  } catch (error) {
    throw loadError(error, 'Failed to load the project Git status.')
  }
}

/** GET /api/v1/ai-invoke/active?group_id= — whether an AI run currently owns the group. */
export async function fetchFlowAiActivity(groupId: string, options: { conflictProgress?: boolean; conflictResolve?: boolean } = {}): Promise<FlowAiActivity> {
  try {
    const response = await getRequest<{
      active?: boolean
      status?: string | null
      run_id?: string | null
      action_scope?: string | null
      conflict_progress?: { done?: unknown; total?: unknown } | null
    }>('/api/v1/ai-invoke/active', {
      group_id: groupId,
      ...(options.conflictProgress ? { conflict_progress: 1 } : {}),
      // F179: the conflict screens stay on the resolver between two runs the server goes on with.
      ...(options.conflictResolve ? { conflict_resolve: 1 } : {}),
    })
    const data = response.data ?? {}
    const active = data.active === true && data.status !== 'finished'
    const activity: FlowAiActivity = {
      active,
      runId: active ? data.run_id || null : null,
      status: active ? data.status || null : null,
      actionScope: active ? data.action_scope || null : null,
    }
    // flowgate.v02test.0066 (#36-1): only when asked, so every other reader keeps the same answer shape.
    if (options.conflictProgress) {
      const p = data.conflict_progress
      activity.conflictProgress = active && p && typeof p.done === 'number' && typeof p.total === 'number'
        ? { done: p.done, total: p.total } : null
    }
    return activity
  } catch (error) {
    throw loadError(error, 'Failed to load the Flow AI activity.')
  }
}

const GIT_RUN_STEPS: readonly string[] = ['commit', 'update', 'merge', 'push']
const GIT_RUN_STATUSES: readonly string[] = ['running', 'stopped', 'remaining', 'complete']

/** GET /api/v1/groups/{gid}/git/execution — the Flow's latest durable Git run; null = none yet (or not one we read). */
export async function fetchFlowGitExecution(groupId: string): Promise<FlowGitExecution | null> {
  try {
    const response = await getRequest<{ result?: { execution?: Record<string, unknown> | null } }>(
      `/api/v1/groups/${encodeURIComponent(groupId)}/git/execution`,
    )
    const raw = response.data?.result?.execution
    if (!raw || typeof raw.jobId !== 'string' || typeof raw.cursor !== 'number'
      || !GIT_RUN_STATUSES.includes(String(raw.status))
      || !Array.isArray(raw.steps) || !raw.steps.every((step) => GIT_RUN_STEPS.includes(String(step)))) return null
    const skipped = raw.skipped && typeof raw.skipped === 'object' ? (raw.skipped as Record<string, unknown>).update : null
    return {
      jobId: raw.jobId,
      status: raw.status as FlowGitExecution['status'],
      steps: raw.steps as FlowGitExecution['steps'],
      cursor: raw.cursor,
      error: typeof raw.error === 'string' ? raw.error : null,
      skipped: typeof skipped === 'string' ? { update: skipped } : {},
    }
  } catch (error) {
    throw loadError(error, 'Failed to load the Flow Git run.')
  }
}

// ── Base / merge review file diff ─────────────────────────────────

interface RawBaseFileDiff {
  branch?: string | null
  commit?: string | null
  path: string
  status: 'M' | 'A' | 'D'
  old: BaseFileDiff['old']
  new: BaseFileDiff['new']
}

/**
 * GET /api/v1/projects/{pid}/git/diff?path= — HEAD blob vs working tree of one Base
 * checkout file. `status` (A: not in HEAD / D: not on disk / M) is the server's answer; a
 * hidden or vanished path is a 404.
 */
export async function fetchBaseFileDiff(projectId: string, path: string): Promise<BaseFileDiff> {
  try {
    const response = await getRequest<{ data: RawBaseFileDiff }>(`${projectGitPath(projectId)}/diff`, { path })
    const data = response.data.data
    return {
      branch: branchOrNull(data.branch),
      commit: data.commit ?? null,
      path: toSlashes(data.path),
      status: data.status,
      old: data.old,
      new: data.new,
    }
  } catch (error) {
    throw loadError(error, 'Failed to load the file diff.')
  }
}

interface RawReviewFileDiff {
  path: string
  status: 'M' | 'A' | 'D'
  old: MergeReviewFileDiff['old']
  new: MergeReviewFileDiff['new']
}

/**
 * GET /api/v1/groups/{gid}/git/merge/{merge_id}/review-diff?path= — old/new of one file of
 * the frozen review candidate (not the working tree).
 */
export async function fetchMergeReviewFileDiff(
  groupId: string,
  mergeId: number,
  path: string,
): Promise<MergeReviewFileDiff> {
  try {
    const response = await getRequest<{ data: RawReviewFileDiff }>(
      `/api/v1/groups/${encodeURIComponent(groupId)}/git/merge/${encodeURIComponent(String(mergeId))}/review-diff`,
      { path },
    )
    const data = response.data.data
    return { groupId, mergeId, path: toSlashes(data.path), status: data.status, old: data.old, new: data.new }
  } catch (error) {
    throw loadError(error, 'Failed to load the file diff.')
  }
}
