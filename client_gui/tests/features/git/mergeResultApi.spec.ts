import { describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { httpError, networkError } from '@testkit/network/httpErrors'
import { rawWorktreeStatus } from '@testkit/seed/features/git/rawWorktreeAnswers'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import {
  commitWorktree,
  fetchManualMerge,
  fetchMergeResults,
  fetchRefs,
  fetchWorktreeStatus,
  pushMergeResult,
  removeWorktreeFiles,
  requestManualMerge,
  revertWorktree,
  stageWorktree,
  suggestWorktreeCommitMessage,
  unstageWorktree,
  worktreeErrorOf,
} from '@/features/git/api'

const G = 'p.m.0001'
const SERVER_TEXT = 'server text never kept'
const RESULTS = 'GET /api/v1/groups/:g/git/merge-result'
const PUSH_RESULT = 'POST /api/v1/groups/:g/git/merge-result/push'
const resultReply = (result: Record<string, unknown>) => apiFake.ok({ ok: true, result })

const row = (overrides: Record<string, unknown> = {}) => ({
  merge_id: 11,
  target: { target_branch: 'v0.2', target_kind: 'branch', is_project_base: true, managed_workspace: false, unmerge_supported: false },
  merge_commit: 'a'.repeat(40),
  pushed: false,
  recovered: true,
  completed_at: '2026-10-16T10:21:00+09:00',
  remote: { measured: true, remote_branch_missing: false, local_ahead_count: 1, contains_merge_commit: false },
  push_available: true,
  push_blocked_reason: null,
  ...overrides,
})

/** The last request the app sent, after the pending requests had their turn. */
async function lastRequest() {
  await settle()
  return apiFake.requests[apiFake.requests.length - 1]
}

describe('merge results, follow-up push and fetch-refs', () => {
  it('results: one row per target; a row without id or target is dropped', async () => {
    apiFake.on(RESULTS, resultReply({ group_status: 'none', results: [row(), row({ merge_id: null }), row({ target: null })], push_candidates: 1, group_blocker: null }))
    const view = await fetchMergeResults(G)
    expect(await lastRequest()).toMatchObject({ method: 'GET', path: '/api/v1/groups/p.m.0001/git/merge-result' })
    expect(view).toEqual({
      groupStatus: 'none',
      results: [
        {
          mergeId: 11,
          target: { targetBranch: 'v0.2', isProjectBase: true },
          mergeCommit: 'a'.repeat(40),
          pushed: false,
          recovered: true,
          completedAt: '2026-10-16T10:21:00+09:00',
          remote: { measured: true, remoteBranchMissing: false, localAheadCount: 1, containsMergeCommit: false },
          pushAvailable: true,
          pushBlockedReason: null,
        },
      ],
      pushCandidates: 1,
      groupBlocker: null,
    })
  })

  it('an unmeasured remote reads as unmeasured, not as published', async () => {
    apiFake.on(RESULTS, resultReply({ results: [row({ remote: { measured: false }, push_available: false, push_blocked_reason: 'unmeasured' })] }))
    const [result] = (await fetchMergeResults(G)).results
    expect(result.remote).toEqual({ measured: false, remoteBranchMissing: null, localAheadCount: null, containsMergeCommit: null })
    expect(result).toMatchObject({ pushAvailable: false, pushBlockedReason: 'unmeasured' })
  })

  it('push: only the record id and its merge commit go out, never a branch', async () => {
    apiFake.on(
      PUSH_RESULT,
      resultReply({
        pushed_ref: 'refs/heads/v0.2',
        pushed_head: 'b'.repeat(40),
        target_branch: 'v0.2',
        is_project_base: true,
        merge_id: 11,
        merge_commit: 'a'.repeat(40),
        already_published: true,
        phase: 'done',
        job_id: 'job-2',
      }),
    )
    const result = await pushMergeResult(G, 11, 'aaaaaaa')
    expect((await lastRequest()).body).toEqual({ merge_id: 11, merge_commit: 'aaaaaaa' })
    expect(result).toEqual({
      pushedRef: 'refs/heads/v0.2',
      pushedHead: 'b'.repeat(40),
      targetBranch: 'v0.2',
      isProjectBase: true,
      mergeId: 11,
      mergeCommit: 'a'.repeat(40),
      alreadyPublished: true,
      jobId: 'job-2',
      phase: 'done',
    })
  })

  it('stale_target keeps the newer record id', async () => {
    apiFake.on(PUSH_RESULT, httpError(409, { ok: false, error: { code: 'stale_target', message: SERVER_TEXT, details: { reason: 'superseded', merge_id: 11, latest_merge_id: 12 } } }))
    const failure = worktreeErrorOf(await pushMergeResult(G, 11, 'aaaaaaa').catch((e) => e))
    expect(failure.details).toMatchObject({ reason: 'superseded', mergeId: 11, latestMergeId: 12 })
  })

  it('fetch-refs: the project path with the group id; the group remote state comes back', async () => {
    apiFake.on(
      'POST /api/v1/projects/:p/git/fetch-refs',
      resultReply({
        fetched: true,
        base_branch: 'v0.2',
        ahead_count: 1,
        behind_count: 0,
        group: {
          group_id: G,
          work_base: { work_base_ref: 'v0.2', branch: 'v0.2', remote_branch_missing: false, ahead_count: 1, behind_count: 2 },
          results: [{ merge_id: 11, target: row().target, remote: row().remote, push_available: true, push_blocked_reason: null }],
          push_candidates: 1,
          group_blocker: null,
        },
      }),
    )
    const result = await fetchRefs('p', G)
    expect(await lastRequest()).toMatchObject({ method: 'POST', path: '/api/v1/projects/p/git/fetch-refs' })
    expect((await lastRequest()).body).toEqual({ group_id: G })
    expect(result).toEqual({
      fetched: true,
      baseBranch: 'v0.2',
      aheadCount: 1,
      behindCount: 0,
      group: {
        groupId: G,
        workBaseRef: 'v0.2',
        workBase: { branch: 'v0.2', remoteBranchMissing: false, aheadCount: 1, behindCount: 2 },
        results: [
          {
            mergeId: 11,
            target: { targetBranch: 'v0.2', isProjectBase: true },
            remote: { measured: true, remoteBranchMissing: false, localAheadCount: 1, containsMergeCommit: false },
            pushAvailable: true,
            pushBlockedReason: null,
          },
        ],
        pushCandidates: 1,
        groupBlocker: null,
      },
    })
  })

  it('fetch-refs without a group: empty body, no group part', async () => {
    apiFake.on('POST /api/v1/projects/:p/git/fetch-refs', resultReply({ fetched: true, base_branch: 'v0.2', ahead_count: null, behind_count: null, group: null }))
    await expect(fetchRefs('p', null)).resolves.toEqual({ fetched: true, baseBranch: 'v0.2', aheadCount: null, behindCount: null, group: null })
    expect((await lastRequest()).body).toEqual({})
  })
})

describe('failure shapes', () => {
  it('an HTTP 200 `ok: false` fails like a 4xx; a network failure is marked as one', async () => {
    // A GET that gets no answer is re-sent a few times before it fails; the connection check is answered as failing too.
    const clock = fakeClock()
    apiFake.on('GET /api/v1/groups/:g/git/worktree/status', apiFake.ok({ ok: false, error: { code: 'invalid_state', message: SERVER_TEXT, details: { session_kind: 'merge' } } }))
    const failure = worktreeErrorOf(await fetchWorktreeStatus(G).catch((e) => e))
    expect(failure).toMatchObject({ code: 'invalid_state', httpStatus: 200, network: false, details: { sessionKind: 'merge' } })

    apiFake.on('GET /auth/connection-check', networkError())
    apiFake.on(RESULTS, networkError())
    const pending = fetchMergeResults(G).catch((e) => e)
    await clock.advance(60_000)
    const network = worktreeErrorOf(await pending)
    expect(network).toMatchObject({ code: 'ERR_NETWORK', httpStatus: null, network: true })
    await restoreConnection(clock)
    clock.restore()
  })
})

describe('source guards of the Group worktree section', () => {
  it('holds no branch name and calls no finalize / push / fetch / base contract', async () => {
    // Every answer only has to let the call finish; the check is on what the calls sent.
    apiFake.on('* /api/v1/groups/:g/git/*', apiFake.ok({ ok: true, result: rawWorktreeStatus() }))
    apiFake.on('* /api/v1/projects/:p/git/*', apiFake.ok({ ok: true, result: { fetched: true } }))
    const calls = [
      fetchWorktreeStatus(G),
      stageWorktree(G, { all: true }, null),
      unstageWorktree(G, { all: true }, null),
      commitWorktree(G, 'm', null),
      revertWorktree(G, ['a.ts'], null),
      removeWorktreeFiles(G, ['n.md'], null),
      suggestWorktreeCommitMessage(G, 'opus'),
      fetchManualMerge(G, null),
      requestManualMerge(G, null, false),
      fetchMergeResults(G),
      pushMergeResult(G, 11, 'aaaaaaa'),
      fetchRefs('p', G),
    ]
    await Promise.all(calls.map((call) => call.catch(() => undefined)))
    await settle()
    expect(apiFake.requests).toHaveLength(calls.length)
    for (const request of apiFake.requests) {
      expect(request.path).not.toMatch(/\/finalize|\/git\/push|\/git\/fetch(?!-)|base-(commit|revert|remove)/)
      expect(JSON.stringify([request.path, request.query, request.body])).not.toMatch(/v0\.2|main/)
    }
  })
})
