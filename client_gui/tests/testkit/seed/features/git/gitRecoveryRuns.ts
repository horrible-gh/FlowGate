// Server replies for the Graph run reads and gate recoveries, and an in-memory source with a recorded abort failure, for the Git recovery specs.
import { apiFake } from '@testkit/network/apiFake'
import { mountPanel, type GitFake } from '@testkit/seed/features/git/gitPanelScreen'
import { conflictSession, createGitSourceFake, gitStatus, pendingRow } from '@testkit/seed/features/git/gitSourceFake'
import type { GitSource } from '@/features/git'
import type { GitConflictSession } from '@/features/git/types'

/** A run as the server sends it (`run_id`, `node_runs`); the gate objects keep the server's field names. */
export interface RawRun {
  run_id: string
  status: string
  node_runs: Record<string, unknown>[]
}

/** A held decision on node g1: the merge conflict is parked, cancelable, not retryable. */
export function gateNode(recovery: Record<string, unknown> = {}, gate: Record<string, unknown> = {}) {
  return {
    node_key: 'g1',
    status: 'open',
    attempt_id: 'a1',
    gate: {
      decision_in_progress: true,
      can_decide: false,
      settings_locked: true,
      archived: false,
      recovery_reset_required: false,
      git_active: false,
      parked: true,
      decision: {
        decision_id: 'd1',
        status: 'failed',
        frozen_sha: '97473b26aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',
        effects: [{ phase: 'merge', status: 'failed' }],
      },
      job: { job_id: 'j1', status: 'recovery_required', phase: 'merge', phase_note: 'gate_conflict', last_error_code: 'merge_conflict' },
      recovery: {
        decision_id: 'd1',
        decision_version: 7,
        status: 'conflict',
        retryable: false,
        cancelable: true,
        resolvable: false,
        evidence_version: 4,
        evidence_refs: [],
        phase: 'merge',
        error_code: 'merge_conflict',
        ...recovery,
      },
      ...gate,
    },
  }
}

/** The merge session is closed: the decision's error is `merge_conflict_aborted` and the server still calls it retryable. */
export function closedNode() {
  return gateNode(
    { status: 'failed', retryable: true, error_code: 'merge_conflict_aborted' },
    {
      job: { job_id: 'j1', status: 'recovery_required', phase: 'merge', phase_note: 'gate_failed', last_error_code: 'merge_conflict_aborted' },
    },
  )
}

export function rawRun(runId: string, nodes: Record<string, unknown>[] = [gateNode()]): RawRun {
  return { run_id: runId, status: 'idle', node_runs: nodes }
}

/**
 * Serves the run read of each Flow (`runs`, keyed by Flow id) and the gate recovery of any run in it. A recovery
 * empties the nodes of its run, and is logged in `order` as `gate:<action>:<run id>`.
 */
export function serveRuns(runs: Record<string, RawRun>, order: string[]): void {
  apiFake.on('GET /api/v1/flows/:flow/runs/current', (request) => {
    const flowId = decodeURIComponent(request.path.split('/').filter(Boolean)[3]!)
    return apiFake.ok({ run: runs[flowId] ?? null })
  })
  apiFake.on('POST /api/v1/runs/:run/nodes/:node/gate-decisions/:decision/:action', (request) => {
    const parts = request.path.split('/').filter(Boolean)
    const runId = decodeURIComponent(parts[3]!)
    const action = parts[8]!
    order.push(`gate:${action}:${runId}`)
    const flowId = Object.keys(runs).find((key) => runs[key]!.run_id === runId)
    if (!flowId) return apiFake.ok({ run: null })
    runs[flowId] = { ...runs[flowId]!, node_runs: [] }
    return apiFake.ok({ run: runs[flowId] })
  })
}

export const ABORT_REASON = "error: Entry 'src/f1.ts' not uptodate. Cannot merge."
export const abortFailure = { trigger: 'user_abort', reason: ABORT_REASON, returncode: 128, at: '2026-11-19T10:09:58+09:00' }
export const ADMIN_LIST_GROUP = 'p.m.0031'

const forcePreview = {
  mergeId: 7,
  workspace: 'D:\\ws\\feature_v0.2.0-57fd',
  targetBranch: 'feature/v0.2.0',
  head: '81d1e0a916d65e39736164399eff1f2ae1c47185',
  baselineHead: '81d1e0a916d65e39736164399eff1f2ae1c47185',
  headMatchesBaseline: true,
  discardedPaths: ['a.ts', 'b.ts'],
  abortFailure,
  groupBranchUntouched: true,
}

/**
 * The source of a conflict whose abort was refused and recorded. `admin` decides whether the list of failed sessions
 * has an entry (another group's session); the overrides replace members.
 */
export function forceCleanupSource(admin: boolean, overrides: Partial<GitSource> = {}) {
  const conflicts: GitConflictSession = Object.assign(conflictSession(), { abortFailure })
  return createGitSourceFake({ status: gitStatus({ pending: [pendingRow()] }), conflicts }, {
    fetchForceCleanupPreview: async () => forcePreview,
    forceCleanup: async () => ({
      status: 'aborted',
      forced: true,
      workspace: forcePreview.workspace,
      targetBranch: forcePreview.targetBranch,
      resetHead: forcePreview.head,
      discardedPaths: forcePreview.discardedPaths,
      branchPreserved: true,
    }),
    fetchAbortFailures: async () =>
      admin
        ? [{ mergeId: 451, groupId: ADMIN_LIST_GROUP, kind: 'merge', targetBranch: 'feature/v0.2.0', abortFailure, touchedAt: null }]
        : [],
    ...overrides,
  })
}

/** Mount against the run routes registered by serveRuns, rather than replacing them with an empty run. */
export function mountRecoveryPanel(fake: GitFake, props: Record<string, unknown> = {}) {
  return mountPanel(fake, props, undefined, false)
}
