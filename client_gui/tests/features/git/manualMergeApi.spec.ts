import { describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'
import { fetchManualMerge, requestManualMerge, worktreeErrorOf } from '@/features/git/api'

const G = 'p.m.0001'
const SERVER_TEXT = 'server text never kept'
const VIEW = 'GET /api/v1/groups/:g/git/manual-merge'
const MERGE = 'POST /api/v1/groups/:g/git/manual-merge'

const view = {
  can_merge: false,
  blocked: [
    { code: 'uncommitted_changes', message: SERVER_TEXT, details: { count: 4, counts: { staged: 1, hidden: 1 }, protected_uncommitted: 1 } },
    { code: 'graph_execution_active', message: SERVER_TEXT, details: { reason: 'graph_execution_handoff' } },
    { message: 'no code' },
  ],
  admission_basis: 'wf_done',
  approval: { ac_doc_id: 'p.m.0001.0009-AC', status: 'pending_review', final_approval_bound: true },
  default_target: 'v0.2',
  targets: [
    { name: 'v0.2', kind: 'base', eligible: true, blocked_reason: null, is_work_base: true, unmerge_supported: false },
    { name: 'origin-only', kind: 'local', eligible: false, blocked_reason: 'remote_only', is_work_base: false },
    { kind: 'local' },
  ],
  preview: {
    target_branch: 'v0.2',
    work_base_ref: 'v0.2',
    project_base_branch: 'v0.2',
    is_work_base: true,
    is_project_base: true,
    unmerge_supported: true,
    incoming_work_base_commits: null,
    warnings: [],
  },
  commit_count: 2,
  floor_error: null,
  ahead_of_target: 3,
  merge_needed: true,
  recovery: false,
  uncommitted: { blocking: 4, counts: { staged: 1, hidden: 1 }, protected_uncommitted: 1, reason: null },
  graph: { run_present: true, blocker: 'graph_execution_handoff', gate_open: true },
}

/** The last request the app sent, after the pending requests had their turn. */
async function lastRequest() {
  await settle()
  return apiFake.requests[apiFake.requests.length - 1]
}

describe('manual merge view and merge', () => {
  it('maps the verdict; a block keeps code, reason and allowed details, never the message', async () => {
    apiFake.on(VIEW, apiFake.ok({ ok: true, result: view }))
    const result = await fetchManualMerge(G, null)
    expect(await lastRequest()).toMatchObject({ method: 'GET', path: '/api/v1/groups/p.m.0001/git/manual-merge' })
    expect(result.canMerge).toBe(false)
    expect(result.blocked.map((b) => [b.code, b.reason])).toEqual([
      ['uncommitted_changes', null],
      ['graph_execution_active', 'graph_execution_handoff'],
    ])
    expect(result.blocked[0].details).toMatchObject({ count: 4, counts: { staged: 1, hidden: 1 }, protectedUncommitted: 1 })
    expect(result.targets).toEqual([
      { name: 'v0.2', kind: 'base', eligible: true, blockedReason: null, isWorkBase: true },
      { name: 'origin-only', kind: 'local', eligible: false, blockedReason: 'remote_only', isWorkBase: false },
    ])
    expect(result).toMatchObject({
      admissionBasis: 'wf_done',
      approval: { acDocId: 'p.m.0001.0009-AC', status: 'pending_review', finalApprovalBound: true },
      defaultTarget: 'v0.2',
      preview: { targetBranch: 'v0.2', isWorkBase: true, isProjectBase: true, warnings: [], error: null },
      commitCount: 2,
      floorError: null,
      aheadOfTarget: 3,
      mergeNeeded: true,
      recovery: false,
      uncommitted: { blocking: 4, counts: { staged: 1, hidden: 1 }, protectedUncommitted: 1, reason: null },
      graph: { runPresent: true, blocker: 'graph_execution_handoff', gateOpen: true },
    })
    expect(JSON.stringify(result)).not.toContain(SERVER_TEXT)
  })

  it('a chosen target goes out as the `target` query; a failed preview keeps its code only', async () => {
    apiFake.on(VIEW, apiFake.ok({ ok: true, result: { ...view, can_merge: 'true', preview: { error: { code: 'merge_target_not_found', message: SERVER_TEXT } }, ahead_of_target: null } }))
    const result = await fetchManualMerge(G, 'release')
    expect(await lastRequest()).toMatchObject({ method: 'GET', path: '/api/v1/groups/p.m.0001/git/manual-merge' })
    expect((await lastRequest()).query).toEqual({ target: 'release' })
    expect(result.canMerge).toBe(false)
    expect(result.aheadOfTarget).toBeNull()
    expect(result.preview?.error?.code).toBe('merge_target_not_found')
    expect(JSON.stringify(result)).not.toContain(SERVER_TEXT)
  })

  it('merge: push flag and the target the screen fixed; conflict paths are counted, not kept', async () => {
    apiFake.on(
      MERGE,
      apiFake.ok({
        ok: true,
        result: {
          action: 'merge',
          status: 'conflict',
          group_status: 'conflict',
          worktree_kept: true,
          merge_commit: null,
          merge_commit_sha: null,
          pushed: false,
          recovered: false,
          merge_id: 21,
          conflict_files: ['shared.txt'],
          hidden_conflict_count: 1,
          target_branch: 'release',
          unmerge_supported: false,
          excluded_artifact_count: 2,
          job_id: 'job-9',
        },
      }),
    )
    const result = await requestManualMerge(G, 'release', true)
    expect((await lastRequest()).body).toEqual({ push: true, target_branch: 'release' })
    expect(result).toEqual({
      status: 'conflict',
      groupStatus: 'conflict',
      worktreeKept: true,
      action: 'merge',
      targetBranch: 'release',
      mergeCommit: null,
      mergeCommitSha: null,
      pushed: false,
      recovered: false,
      mergeId: 21,
      conflictFileCount: 2,
      excludedArtifactCount: 2,
      jobId: 'job-9',
    })
    expect(JSON.stringify(result)).not.toContain('shared.txt')
  })

  it('merge into the default target sends no target; a queued job keeps its id', async () => {
    apiFake.on(MERGE, httpError(409, { ok: false, error: { code: 'git_busy', message: SERVER_TEXT, details: { job_id: 'job-3', phase: 'start' } } }))
    const failure = worktreeErrorOf(await requestManualMerge(G, null, false).catch((e) => e))
    expect((await lastRequest()).body).toEqual({ push: false })
    expect(failure).toMatchObject({ code: 'git_busy', details: { jobId: 'job-3' } })
  })

  it('nothing_to_merge details: reason, merge id, push_via, fast-forward flag', async () => {
    apiFake.on(
      MERGE,
      httpError(409, {
        ok: false,
        error: { code: 'nothing_to_merge', message: SERVER_TEXT, details: { reason: 'already_recorded', merge_id: 11, push_via: 'merge_result_push', target_fast_forwarded: true } },
      }),
    )
    const failure = worktreeErrorOf(await requestManualMerge(G, null, true).catch((e) => e))
    expect(failure.details).toMatchObject({ reason: 'already_recorded', mergeId: 11, pushVia: 'merge_result_push', targetFastForwarded: true })
  })
})
