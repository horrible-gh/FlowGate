import { describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { httpError, networkError } from '@testkit/network/httpErrors'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import {
  GitRequestError,
  abortMerge,
  approveReview,
  baseCommit,
  baseRemove,
  baseRevert,
  cancelAiRun,
  fetchConflicts,
  fetchProviders,
  fetchReview,
  finalizeGroup,
  gitErrorOf,
  pushBranch,
  rejectReview,
  resolveConflictFile,
  startConflictAi,
} from '@/features/git/api'

const G = 'p.m.0001'
const MERGE = 'groups/:g/git/merge/:m'

/** The last request the app sent, after the pending requests had their turn. */
async function lastRequest() {
  await settle()
  return apiFake.requests[apiFake.requests.length - 1]
}

describe('reads', () => {
  it('conflicts: files with marker counts, content and resolved state', async () => {
    apiFake.on(`GET /api/v1/${MERGE}/conflicts`, apiFake.ok({
      ok: true,
      merge_id: 7,
      branch: 'flow',
      base_branch: 'main',
      target_branch: 'v0.2',
      files: [{ path: 'a\\b.ts', content: '<<<<<<< x', conflict_count: 1 }, { path: 'c.ts', content: '', conflict_count: 0 }],
      resolved_paths: ['c.ts'],
      // The server's record of the last failed AI attempt.
      resolver_attempt: { run_id: 'r1', state: 'failed', code: 'conflict_side_dropped', path: 'c.ts', lines: ['x = 1'], line_count: 1, provider: 'opus', at: 't' },
    }))
    await expect(fetchConflicts(G, 7)).resolves.toEqual({
      mergeId: 7,
      branch: 'flow',
      baseBranch: 'main',
      targetBranch: 'v0.2',
      trConflict: false,
      graphMerge: false,
      files: [
        { path: 'a/b.ts', conflictCount: 1, content: '<<<<<<< x', resolved: false },
        { path: 'c.ts', conflictCount: 0, content: '', resolved: true },
      ],
      // the two additive answers (none here)
      abortFailure: null,
      resolverAttempt: { runId: 'r1', state: 'failed', code: 'conflict_side_dropped', path: 'c.ts', lines: ['x = 1'], lineCount: 1, provider: 'opus' },
      companionFiles: [],
    })
    expect(await lastRequest()).toMatchObject({ method: 'GET', path: '/api/v1/groups/p.m.0001/git/merge/7/conflicts' })
  })

  it('conflicts: a TR revert / reapply session is marked from kind and tr_conflict', async () => {
    apiFake.on(
      `GET /api/v1/${MERGE}/conflicts`,
      apiFake.ok({
        ok: true,
        merge_id: 9,
        kind: 'tr_revert',
        target_branch: null,
        tr_conflict: { doc_id: 'p.m.0001.0003-TR', review_state: 'open' },
        files: [{ path: 'a.ts', conflict_count: 1 }],
      }),
      apiFake.ok({ ok: true, merge_id: 9, kind: 'tr_reapply', files: [] }),
      apiFake.ok({ ok: true, merge_id: 9, kind: 'merge', tr_conflict: null, files: [] }),
    )
    await expect(fetchConflicts(G, 9)).resolves.toMatchObject({ mergeId: 9, trConflict: true })
    await expect(fetchConflicts(G, 9)).resolves.toMatchObject({ trConflict: true })
    await expect(fetchConflicts(G, 9)).resolves.toMatchObject({ trConflict: false })
  })

  it('conflicts: a graph_attempt_merge session is marked graphMerge', async () => {
    apiFake.on(
      `GET /api/v1/${MERGE}/conflicts`,
      apiFake.ok({ ok: true, merge_id: 12, kind: 'graph_attempt_merge', tr_conflict: { review_state: 'open' }, files: [] }),
      apiFake.ok({ ok: true, merge_id: 9, kind: 'tr_revert', tr_conflict: { review_state: 'open' }, files: [] }),
    )
    await expect(fetchConflicts(G, 12)).resolves.toMatchObject({ mergeId: 12, graphMerge: true, trConflict: true })
    await expect(fetchConflicts(G, 9)).resolves.toMatchObject({ graphMerge: false })
  })

  it('review: only what the card uses', async () => {
    apiFake.on(
      `GET /api/v1/${MERGE}/review`,
      apiFake.ok({
        ok: true,
        result: {
          review_state: 're_review',
          review_fingerprint: 'fp',
          changes: [{ path: 'a.ts', status: 'M', insertions: 1 }],
          resolver_provider: 'Opus',
          reconciliation_kind: 'push_rejected',
          last_error: { code: 'x', files: ['secret'] },
          can_approve: true,
          can_reject: false,
        },
      }),
    )
    await expect(fetchReview(G, 7)).resolves.toEqual({
      mergeId: 7,
      reviewState: 're_review',
      fingerprint: 'fp',
      changes: [{ path: 'a.ts', status: 'M' }],
      resolverProvider: 'Opus',
      reconciliationKind: 'push_rejected',
      canApprove: true,
      canReject: false,
    })
  })

  it('providers: ids and the default', async () => {
    apiFake.on('GET /api/v1/ai-invoke/providers', apiFake.ok({ ok: true, providers: [{ id: 'a', name: 'A' }, null, { id: '' }], default_provider_id: 'a' }))
    await expect(fetchProviders('p')).resolves.toEqual({ providerIds: ['a'], defaultProviderId: 'a', providers: [{ id: 'a', name: 'A' }] })
    expect(await lastRequest()).toMatchObject({ method: 'GET', path: '/api/v1/ai-invoke/providers' })
    expect((await lastRequest()).query).toEqual({ project: 'p' })
  })
})

describe('actions', () => {
  it('AI start is a single resolve_conflict run with merge_id, no provider, no auto', async () => {
    apiFake.on('POST /api/v1/ai-invoke/start', apiFake.ok({ ok: true, run_id: 'r1' }))
    await expect(startConflictAi(G, 7)).resolves.toBe('r1')
    expect((await lastRequest()).body).toEqual({
      project: 'p',
      module: 'm',
      group: '0001',
      action_scope: 'resolve_conflict',
      mode: 'single',
      merge_id: 7,
    })
  })

  it('AI start pins the picked provider', async () => {
    apiFake.on('POST /api/v1/ai-invoke/start', apiFake.ok({ ok: true, run_id: 'r2' }))
    await expect(startConflictAi(G, 7, 'prov-1')).resolves.toBe('r2')
    expect((await lastRequest()).body).toEqual({
      project: 'p',
      module: 'm',
      group: '0001',
      action_scope: 'resolve_conflict',
      mode: 'single',
      merge_id: 7,
      provider_id: 'prov-1',
      provider_pinned: true,
    })
  })

  it('direct resolve sends one file by chunks with complete, no auto', async () => {
    apiFake.on(`POST /api/v1/${MERGE}/resolve`, apiFake.ok({ ok: true, result: { status: 'conflict', remaining_conflicts: ['b.ts'] } }))
    await expect(resolveConflictFile(G, 7, 'a.ts', [{ chunk: 1, content: 'x\ny' }])).resolves.toEqual({ status: 'conflict', remaining: ['b.ts'] })
    expect((await lastRequest()).body).toEqual({
      files: [{ path: 'a.ts', chunks: [{ chunk: 1, content: 'x\ny' }] }],
      complete: true,
    })
  })

  it('cancel / abort paths', async () => {
    apiFake.on('POST /api/v1/ai-invoke/:run/cancel', apiFake.ok({ ok: true, status: 'finished' }))
    apiFake.on(`POST /api/v1/${MERGE}/abort`, apiFake.ok({ ok: true }))
    await expect(cancelAiRun('r 1')).resolves.toBe('finished')
    expect(await lastRequest()).toMatchObject({ path: '/api/v1/ai-invoke/r%201/cancel' })
    expect((await lastRequest()).body).toEqual({})
    await abortMerge(G, 7)
    expect(await lastRequest()).toMatchObject({ path: '/api/v1/groups/p.m.0001/git/merge/7/abort' })
    expect((await lastRequest()).body).toEqual({})
  })

  it('approve / reject bodies', async () => {
    apiFake.on(`POST /api/v1/${MERGE}/approve`, apiFake.ok({ ok: true, result: { status: 'commit_creation_failed', review_state: 're_review', errors: [{}, {}] } }))
    apiFake.on(`POST /api/v1/${MERGE}/reject`, apiFake.ok({ ok: true, result: { status: 'returned_to_resolver', resolver_run_id: 'r2' } }))
    await expect(approveReview(G, 7, 'uuid', 'fp')).resolves.toEqual({
      status: 'commit_creation_failed',
      reviewState: 're_review',
      reconciliationKind: null,
      errorCount: 2,
    })
    expect((await lastRequest()).body).toEqual({ attempt_id: 'uuid', review_fingerprint: 'fp' })
    await expect(rejectReview(G, 7, 'why', 'opus')).resolves.toEqual({ status: 'returned_to_resolver', resolverRunId: 'r2' })
    expect(await lastRequest()).toMatchObject({ path: '/api/v1/groups/p.m.0001/git/merge/7/reject' })
    expect((await lastRequest()).body).toEqual({ reason: 'why', provider_id: 'opus', provider_pinned: true })
  })

  it('finalize sends the explicit action; the target only for merge / merge_only', async () => {
    apiFake.on('POST /api/v1/groups/:g/git/finalize', apiFake.ok({ ok: true, result: { status: 'merged' } }))
    apiFake.on('POST /api/v1/projects/:p/git/push', apiFake.ok({ ok: true, result: { status: 'pushed' } }))
    await finalizeGroup(G, 'merge', 'main')
    expect((await lastRequest()).body).toEqual({ action: 'merge', git_target_branch: 'main' })
    await finalizeGroup(G, 'push', 'main')
    expect((await lastRequest()).body).toEqual({ action: 'push' })
    await finalizeGroup(G, 'merge_only', null)
    expect((await lastRequest()).body).toEqual({ action: 'merge_only' })
    await pushBranch('p', 'v0.2')
    expect(await lastRequest()).toMatchObject({ path: '/api/v1/projects/p/git/push', body: { branch: 'v0.2' } })
  })

  it('base commit sends paths, the message only when not blank', async () => {
    apiFake.on(
      'POST /api/v1/projects/:p/git/base-commit',
      apiFake.ok({ ok: true, result: { committed: true, remaining: [], remaining_untracked: ['x'] } }),
    )
    await expect(baseCommit('p', '  ', ['a.ts', 'n.md'])).resolves.toEqual({ committed: true, remaining: [], remainingUntracked: ['x'] })
    expect((await lastRequest()).body).toEqual({ paths: ['a.ts', 'n.md'] })
    await baseCommit('p', ' fix ', ['a.ts'])
    expect((await lastRequest()).body).toEqual({ paths: ['a.ts'], message: 'fix' })
  })

  it('base revert / remove: an ok:false answer with per-file results is a result, not a failure', async () => {
    apiFake.on(
      'POST /api/v1/projects/:p/git/base-revert',
      apiFake.ok({ ok: false, result: { results: [{ path: 'a.ts', result: 'error' }], remaining: ['a.ts'] } }),
    )
    await expect(baseRevert('p', ['a.ts'])).resolves.toEqual({ results: [{ path: 'a.ts', result: 'error' }], remaining: ['a.ts'] })
    expect((await lastRequest()).body).toEqual({ files: ['a.ts'] })
    apiFake.on(
      'POST /api/v1/projects/:p/git/base-remove',
      apiFake.ok({ ok: true, result: { results: [{ path: 'n.md', result: 'removed' }], remaining_untracked: [] } }),
    )
    await expect(baseRemove('p', ['n.md'])).resolves.toEqual({ results: [{ path: 'n.md', result: 'removed' }], remainingUntracked: [] })
    expect(await lastRequest()).toMatchObject({ path: '/api/v1/projects/p/git/base-remove', body: { files: ['n.md'] } })
  })
})

describe('errors', () => {
  it('4xx/5xx envelopes become GitRequestError with code and status', async () => {
    apiFake.on('POST /api/v1/groups/:g/git/finalize', httpError(500, { ok: false, error: { code: 'push_rejected', message: 'Git push was rejected' } }))
    const error = await finalizeGroup(G, 'merge', null).catch((e) => e)
    expect(error).toBeInstanceOf(GitRequestError)
    expect(gitErrorOf(error)).toMatchObject({ code: 'push_rejected', status: 500, network: false })
    expect(error.message).not.toContain('Git push was rejected')
  })

  it('an HTTP 200 ok:false envelope is a failure too', async () => {
    apiFake.on(`POST /api/v1/${MERGE}/abort`, apiFake.ok({ ok: false, error: { code: 'invalid_state' } }))
    const error = await abortMerge(G, 7).catch((e) => e)
    expect(gitErrorOf(error)).toMatchObject({ code: 'invalid_state', status: 200 })
  })

  it('a request without a response is a network failure', async () => {
    // A GET is re-sent a few times before it fails; the connection check then fails too until the test restores it.
    const clock = fakeClock()
    apiFake.on('GET /auth/connection-check', networkError())
    apiFake.on(`GET /api/v1/${MERGE}/review`, networkError())
    const error = fetchReview(G, 7).catch((e) => e)
    await clock.advance(60_000)
    expect(gitErrorOf(await error).network).toBe(true)
    await restoreConnection(clock)
    clock.restore()
  })

  it('reads the transport error a features/project loader keeps as cause', () => {
    const wrapped = Object.assign(new Error('Failed'), {
      cause: Object.assign(new Error('x'), { isAxiosError: true, response: { status: 403, data: { ok: false, error: { code: 'forbidden' } } } }),
    })
    expect(gitErrorOf(wrapped)).toMatchObject({ code: 'forbidden', status: 403 })
  })
})
