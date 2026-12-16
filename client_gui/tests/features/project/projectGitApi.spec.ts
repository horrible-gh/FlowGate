import { describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { forbidden, notFound, serverError } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'
import {
  fetchBaseFileDiff,
  fetchFlowAiActivity,
  fetchMergeReviewFileDiff,
  fetchProjectGitStatus,
} from '@/features/project/api'

describe('fetchProjectGitStatus', () => {
  it('normalizes Base and slots; a slot is writable only when the server says so', async () => {
    const route = apiFake.on('GET /api/v1/projects/p/git/status', apiFake.ok({
      ok: true,
      status: {
        enabled: true,
        base_branch: ' v0.2 ',
        base_branch_configured: true,
        slots: [
          { group_id: 'p.m.0001', branch: 'flow-1', status: 'active', writable: true },
          { group_id: 'p.m.0002', branch: null, status: 'active' },
        ],
      },
    }))
    const status = await fetchProjectGitStatus('p')
    await settle()
    expect(route.requests.map((r) => r.path)).toEqual(['/api/v1/projects/p/git/status'])
    expect(status).toEqual({
      enabled: true,
      baseBranch: 'v0.2',
      slots: [
        { groupId: 'p.m.0001', branch: 'flow-1', status: 'active', writable: true },
        { groupId: 'p.m.0002', branch: null, status: 'active', writable: false },
      ],
      // additive fields: empty when the server sends none.
      pending: [],
      baseDirty: { files: [], mergeInProgress: false, aiRun: false },
      baseUntracked: { files: [], truncated: false, total: null },
    })
  })

  // what the Designer Git part reads from the same status answer.
  it('normalizes pending rows, Base dirty and untracked without the project default action', async () => {
    apiFake.on('GET /api/v1/projects/p/git/status', apiFake.ok({
      ok: true,
      status: {
        enabled: true,
        base_branch: 'v0.2',
        base_branch_configured: true,
        slots: [],
        pending: [
          {
            group_id: 'p.m.0001',
            status: 'conflict',
            default_action: 'merge',
            merge_id: 7,
            ac_doc_id: 'p.m.0001.0009-AC',
            review_state: 'resolved_pending_review',
            reconciliation_kind: null,
            final_approval_bound: true,
          },
          { group_id: 'p.m.0002', status: 'waiting', default_action: 'merge', merge_id: null, ac_doc_id: null },
        ],
        base_dirty: { dirty: true, files: ['a\\b.ts'], merge_in_progress: { merge_id: 7 }, ai_run: null },
        base_untracked: { count: 200, files: ['n.md'], truncated: true },
      },
    }))
    const status = await fetchProjectGitStatus('p')
    expect(status?.pending).toEqual([
      {
        groupId: 'p.m.0001',
        status: 'conflict',
        mergeId: 7,
        acDocId: 'p.m.0001.0009-AC',
        reviewState: 'resolved_pending_review',
        finalApprovalBound: true,
        plan: null,
      },
      { groupId: 'p.m.0002', status: 'waiting', mergeId: null, acDocId: null, reviewState: null, finalApprovalBound: false, plan: null },
    ])
    expect(JSON.stringify(status)).not.toContain('default')
    expect(status?.baseDirty).toEqual({ files: ['a/b.ts'], mergeInProgress: true, aiRun: false })
    // count is the capped list length and is not carried, so the total stays null.
    expect(status?.baseUntracked).toEqual({ files: ['n.md'], truncated: true, total: null })
  })

  it('tells a pending row without a plan apart from a server without plan fields, and reads the untracked total', async () => {
    apiFake.on('GET /api/v1/projects/p/git/status', apiFake.ok({
      status: {
        enabled: true,
        slots: [],
        pending: [
          { group_id: 'a', status: 'waiting', planned_action: null, planned_target_branch: null },
          { group_id: 'b', status: 'waiting', planned_action: 'merge', planned_target_branch: ' main ' },
        ],
        base_untracked: { files: [], truncated: true, total: 250 },
      },
    }))
    const status = await fetchProjectGitStatus('p')
    expect(status?.pending.map((row) => row.plan)).toEqual([
      { action: null, targetBranch: null },
      { action: 'merge', targetBranch: 'main' },
    ])
    expect(status?.baseUntracked.total).toBe(250)
  })

  it('keeps the transport error as cause so a 403 can be told apart', async () => {
    apiFake.on('GET /api/v1/projects/p/git/status', forbidden())
    const error = await fetchProjectGitStatus('p').catch((e) => e)
    expect(error.message).toBe('Failed to load the project Git status.')
    // the cause is the transport error itself; its 403 response is what tells the refusal apart.
    expect(error.cause).toMatchObject({ response: { status: 403 } })
  })

  it.each([null, undefined, '', '  '])('reports an unconfigured Base (%j) as null, never a default branch', async (base) => {
    apiFake.on('GET /api/v1/projects/p/git/status', apiFake.ok({ status: { enabled: false, base_branch: base, slots: [] } }))
    expect((await fetchProjectGitStatus('p'))?.baseBranch).toBeNull()
  })

  // server project_git_status answers an unset/blank stored Base with its legacy
  // "main" fallback and base_branch_configured=false. That "main" is not the Project Base.
  it.each([
    ['the server main fallback', { base_branch: 'main', base_branch_configured: false }],
    ['a server that does not say', { base_branch: 'main' }],
    ['a null flag', { base_branch: 'v0.2', base_branch_configured: null }],
  ])('does not trust base_branch from %s', async (_label, fields) => {
    apiFake.on('GET /api/v1/projects/p/git/status', apiFake.ok({ ok: true, status: { enabled: true, ...fields, slots: [] } }))
    expect((await fetchProjectGitStatus('p'))?.baseBranch).toBeNull()
  })

  it('returns null without a status payload and normalizes errors', async () => {
    apiFake.on('GET /api/v1/projects/p/git/status', apiFake.ok({ ok: true }), serverError())
    await expect(fetchProjectGitStatus('p')).resolves.toBeNull()
    await expect(fetchProjectGitStatus('p')).rejects.toThrow('Failed to load the project Git status.')
  })
})

describe('fetchFlowAiActivity', () => {
  it('is active only for a live run', async () => {
    const idle = { active: false, runId: null, status: null, actionScope: null }
    const route = apiFake.on(
      'GET /api/v1/ai-invoke/active',
      apiFake.ok({ ok: true, active: true, status: 'running', run_id: 'r1', action_scope: 'resolve_conflict' }),
      apiFake.ok({ ok: true, active: true, status: 'finished', run_id: 'r1' }),
      apiFake.ok({ ok: true, active: false }),
    )
    await expect(fetchFlowAiActivity('g')).resolves.toEqual({ active: true, runId: 'r1', status: 'running', actionScope: 'resolve_conflict' })
    await expect(fetchFlowAiActivity('g')).resolves.toEqual(idle)
    await expect(fetchFlowAiActivity('g')).resolves.toEqual(idle)
    await settle()
    expect(route.requests.map((r) => r.query)).toEqual([{ group_id: 'g' }, { group_id: 'g' }, { group_id: 'g' }])
  })

  // the Flow tabs ask the resolver's progress with the same read (opt-in).
  it('asks and carries the conflict progress only when asked', async () => {
    const route = apiFake.on(
      'GET /api/v1/ai-invoke/active',
      apiFake.ok({ ok: true, active: true, status: 'running', run_id: 'r1', action_scope: 'resolve_conflict', conflict_progress: { done: 1, total: 46 } }),
      apiFake.ok({ ok: true, active: true, status: 'running', run_id: 'r1', action_scope: 'resolve_conflict', conflict_progress: null }),
      apiFake.ok({ ok: true, active: false, conflict_progress: { done: 1, total: 2 } }),
    )
    await expect(fetchFlowAiActivity('g', { conflictProgress: true })).resolves.toEqual(
      { active: true, runId: 'r1', status: 'running', actionScope: 'resolve_conflict', conflictProgress: { done: 1, total: 46 } },
    )
    await settle()
    expect(route.requests[0]!.query).toEqual({ group_id: 'g', conflict_progress: '1' })
    // No count from the server (other run, unreadable session, older server) reads as "not known".
    await expect(fetchFlowAiActivity('g', { conflictProgress: true })).resolves.toMatchObject({ active: true, conflictProgress: null })
    await expect(fetchFlowAiActivity('g', { conflictProgress: true })).resolves.toMatchObject({ active: false, conflictProgress: null })
  })

  // F179: the conflict screens ask for the resolver the server goes on with between two runs (opt-in).
  it('asks for the continued conflict resolve only when asked', async () => {
    const route = apiFake.on(
      'GET /api/v1/ai-invoke/active',
      apiFake.ok({ ok: true, active: true, status: 'running', run_id: 'r1', action_scope: 'resolve_conflict' }),
      apiFake.ok({ ok: true, active: true, status: 'running', run_id: 'r1', action_scope: 'resolve_conflict' }),
      apiFake.ok({ ok: true, active: true, status: 'running', run_id: 'r1', action_scope: 'resolve_conflict' }),
    )
    await fetchFlowAiActivity('g', { conflictResolve: true })
    await fetchFlowAiActivity('g', { conflictProgress: true, conflictResolve: true })
    await fetchFlowAiActivity('g')
    await settle()
    expect(route.requests.map((r) => r.query)).toEqual([
      { group_id: 'g', conflict_resolve: '1' },
      { group_id: 'g', conflict_progress: '1', conflict_resolve: '1' },
      { group_id: 'g' },
    ])
  })

  it('normalizes errors for the Flow AI activity read', async () => {
    apiFake.on('GET /api/v1/ai-invoke/active', serverError())
    await expect(fetchFlowAiActivity('g')).rejects.toThrow('Failed to load the Flow AI activity.')
  })
})

describe('fetchBaseFileDiff / fetchMergeReviewFileDiff', () => {
  const side = { exists: true, binary: false, truncated: false, size: 3, content: 'abc' }

  it('reads one Base checkout file with the server status letter', async () => {
    const route = apiFake.on('GET /api/v1/projects/p/git/diff', apiFake.ok({
      ok: true,
      data: { group_id: null, branch: 'v0.2', base_branch: 'v0.2', commit: 'c1', path: 'src\\a.ts', status: 'A', old: { ...side, exists: false }, new: side },
    }))
    await expect(fetchBaseFileDiff('p', 'src/a.ts')).resolves.toEqual({
      branch: 'v0.2',
      commit: 'c1',
      path: 'src/a.ts',
      status: 'A',
      old: { ...side, exists: false },
      new: side,
    })
    await settle()
    expect(route.requests[0]!.query).toEqual({ path: 'src/a.ts' })
  })

  it('reads one file of the frozen review candidate', async () => {
    const route = apiFake.on('GET /api/v1/groups/p.m.0001/git/merge/7/review-diff', apiFake.ok({
      ok: true,
      data: { group_id: 'p.m.0001', merge_id: 7, path: 'a.ts', status: 'M', old: side, new: side },
    }))
    await expect(fetchMergeReviewFileDiff('p.m.0001', 7, 'a.ts')).resolves.toEqual({
      groupId: 'p.m.0001',
      mergeId: 7,
      path: 'a.ts',
      status: 'M',
      old: side,
      new: side,
    })
    await settle()
    expect(route.requests[0]!.query).toEqual({ path: 'a.ts' })
  })

  it('normalizes errors and keeps the cause (a hidden path is a 404)', async () => {
    apiFake.on('GET /api/v1/projects/p/git/diff', notFound())
    const error = await fetchBaseFileDiff('p', '.env').catch((e) => e)
    expect(error.message).toBe('Failed to load the file diff.')
    expect(error.cause).toMatchObject({ response: { status: 404 } })
  })
})
