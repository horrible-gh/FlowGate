import { describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { rawWorktreeStatus } from '@testkit/seed/features/git/rawWorktreeAnswers'
import { settle } from '@testkit/time/settle'
import {
  GitRequestError,
  fetchWorktreeStatus,
  stageWorktree,
  unstageWorktree,
  worktreeErrorOf,
} from '@/features/git/api'

const G = 'p.m.0001'
const SERVER_TEXT = 'server text never kept'
const STATUS = 'GET /api/v1/groups/:g/git/worktree/status'
const STAGE = 'POST /api/v1/groups/:g/git/worktree/stage'
const UNSTAGE = 'POST /api/v1/groups/:g/git/worktree/unstage'

/** An answer of a change: its result is what the server sends for stage / unstage. */
const changeAnswer = (overrides: Record<string, unknown> = {}) =>
  apiFake.ok({
    ok: true,
    result: { applied: ['src\\a.ts'], applied_hidden_count: 0, skipped: { managed: 1, hidden: 2, excluded_new: 3, unsupported: 4 }, status: rawWorktreeStatus(), status_error: null, ...overrides },
  })

/** The last request the app sent, after the pending requests had their turn. */
async function lastRequest() {
  await settle()
  return apiFake.requests[apiFake.requests.length - 1]
}

describe('worktree status', () => {
  it('maps every field, keeps the server counts as they are and lists only well-formed files', async () => {
    apiFake.on(STATUS, apiFake.ok({ ok: true, result: rawWorktreeStatus() }))
    const status = await fetchWorktreeStatus(G)
    expect(await lastRequest()).toMatchObject({ method: 'GET', path: '/api/v1/groups/p.m.0001/git/worktree/status' })
    expect(status).toEqual({
      groupId: G,
      branch: 'flowgate_v02_0008',
      head: 'h1',
      worktreeAvailable: true,
      worktreeToken: 'wt-1',
      indexToken: 'ix-1',
      gitState: { status: 'waiting', rootWfDone: true, finalApprovalBound: false },
      floor: {
        workBaseRef: 'v0.2',
        scopeBaseSha: 'f1',
        workBaseSha: 'f1',
        workBaseSyncSha: null,
        workBaseState: 'verified',
        error: null,
      },
      committed: { commitCount: 2, changedFileCount: 3 },
      files: [
        {
          path: 'src/a.ts',
          inHead: true,
          staged: 'M',
          unstaged: null,
          untracked: false,
          fileClass: 'normal',
          protectedReason: null,
          unsupported: null,
          canStage: true,
          canUnstage: true,
          canRevert: true,
          canRemove: false,
          insertions: null,
          deletions: null,
        },
        {
          path: 'docs/n.md',
          inHead: false,
          staged: null,
          unstaged: null,
          untracked: true,
          fileClass: 'excluded',
          protectedReason: 'excluded_new',
          unsupported: null,
          canStage: false,
          canUnstage: false,
          canRevert: false,
          canRemove: false,
          insertions: null,
          deletions: null,
        },
      ],
      // Server values: staged 2 with one listed staged file, hidden 1 — not recounted.
      counts: {
        changed: 2,
        staged: 2,
        unstaged: 0,
        untracked: 1,
        excludedNewUntracked: 4,
        hidden: 1,
        managedDirty: 0,
        unsupported: 0,
      },
      ownership: { available: true, reason: null },
      blockers: [{ code: 'session_open', operations: ['stage', 'commit'] }],
    })
  })

  it('hidden-only stage: no listed file, the counts still say what is staged', async () => {
    apiFake.on(STATUS, apiFake.ok({ ok: true, result: rawWorktreeStatus({ files: [], counts: { changed: 0, staged: 1, hidden: 1 } }) }))
    const status = await fetchWorktreeStatus(G)
    expect(status.files).toEqual([])
    expect(status.counts).toMatchObject({ changed: 0, staged: 1, hidden: 1 })
    // Not sent = unknown, never 0.
    expect(status.counts.unstaged).toBeNull()
    expect(status.counts.managedDirty).toBeNull()
  })

  it('an unknown letter is no letter; unknown class / reason strings are kept as is', async () => {
    apiFake.on(
      STATUS,
      apiFake.ok({
        ok: true,
        result: rawWorktreeStatus({ files: [{ path: 'x.ts', staged: 'R', unstaged: '?', class: 'future_class', protected_reason: 'future', can_stage: 'yes' }] }),
      }),
    )
    const [file] = (await fetchWorktreeStatus(G)).files
    expect(file).toMatchObject({ staged: null, unstaged: null, fileClass: 'future_class', protectedReason: 'future', canStage: false })
  })

  it('a floor 409 in the body keeps its code and allowed details only, never the message', async () => {
    apiFake.on(
      STATUS,
      apiFake.ok({
        ok: true,
        result: rawWorktreeStatus({
          committed: null,
          floor: {
            work_base_ref: 'v0.2',
            error: {
              code: 'group_work_base_diverged',
              message: SERVER_TEXT,
              details: { reason: 'diverged', paths: ['secret/x'], diagnostic: SERVER_TEXT },
            },
          },
        }),
      }),
    )
    const status = await fetchWorktreeStatus(G)
    expect(status.committed).toBeNull()
    expect(status.floor).toMatchObject({ workBaseRef: 'v0.2', scopeBaseSha: null, workBaseState: null })
    expect(status.floor.error?.code).toBe('group_work_base_diverged')
    expect(status.floor.error?.details.reason).toBe('diverged')
    expect(Object.keys(status.floor.error?.details ?? {}).sort()).toEqual(
      ['cause', 'count', 'counts', 'jobId', 'latestMergeId', 'mergeId', 'protectedUncommitted', 'pushVia', 'reason', 'sessionKind', 'targetFastForwarded'].sort(),
    )
    expect(JSON.stringify(status)).not.toContain(SERVER_TEXT)
    expect(JSON.stringify(status)).not.toContain('secret/x')
  })

  it('no workspace: available false, no tokens, empty lists', async () => {
    apiFake.on(
      STATUS,
      apiFake.ok({
        ok: true,
        result: {
          group_id: G,
          branch: null,
          head: null,
          worktree_available: false,
          worktree_token: null,
          index_token: null,
          git_state: { status: 'none' },
          floor: {},
          committed: null,
          files: [],
          counts: {},
          ownership: { available: false, reason: null },
          blockers: [{ code: 'worktree_unavailable', operations: ['stage'] }],
        },
      }),
    )
    const status = await fetchWorktreeStatus(G)
    expect(status).toMatchObject({ worktreeAvailable: false, worktreeToken: null, indexToken: null, files: [], committed: null })
    expect(status.blockers).toEqual([{ code: 'worktree_unavailable', operations: ['stage'] }])
  })
})

describe('stage and unstage', () => {
  it('selected paths with the screen token; the refreshed status comes back as a model', async () => {
    apiFake.on(STAGE, changeAnswer())
    const result = await stageWorktree(G, { paths: ['src\\a.ts'] }, 'wt-1')
    expect(await lastRequest()).toMatchObject({ method: 'POST', path: '/api/v1/groups/p.m.0001/git/worktree/stage' })
    expect((await lastRequest()).body).toEqual({ paths: ['src/a.ts'], worktree_token: 'wt-1' })
    expect(result.applied).toEqual(['src/a.ts'])
    expect(result.skipped).toEqual({ managed: 1, hidden: 2, excludedNew: 3, unsupported: 4 })
    expect(result.status?.files[0].path).toBe('src/a.ts')
    expect(result.statusError).toBeNull()
  })

  it('all: only `all: true` goes out — no paths; no token when none is given', async () => {
    apiFake.on(UNSTAGE, changeAnswer({ applied: [], applied_hidden_count: 1 }))
    const result = await unstageWorktree(G, { all: true }, null)
    expect(await lastRequest()).toMatchObject({ method: 'POST', path: '/api/v1/groups/p.m.0001/git/worktree/unstage' })
    expect((await lastRequest()).body).toEqual({ all: true })
    expect(result).toMatchObject({ applied: [], appliedHiddenCount: 1 })
  })

  it('a change that worked but whose status refresh failed: null status with the server code', async () => {
    apiFake.on(
      STAGE,
      changeAnswer({ status: null, status_error: 'ownership_unavailable' }),
      changeAnswer({ status: null, status_error: undefined, skipped: undefined }),
    )
    await expect(stageWorktree(G, { all: true }, 'wt-1')).resolves.toMatchObject({ status: null, statusError: 'ownership_unavailable' })
    await expect(stageWorktree(G, { all: true }, 'wt-1')).resolves.toMatchObject({
      status: null,
      statusError: 'status_unavailable',
      skipped: { managed: 0, hidden: 0, excludedNew: 0, unsupported: 0 },
    })
  })

  it('worktree_changed is a GitRequestError; details keep the allowed keys only', async () => {
    apiFake.on(
      STAGE,
      httpError(409, { ok: false, error: { code: 'worktree_changed', message: SERVER_TEXT, details: { reason: 'token', paths: [{ path: 'x', reason: 'managed' }] } } }),
    )
    const error = await stageWorktree(G, { paths: ['x'] }, 'wt-0').catch((e) => e)
    expect(error).toBeInstanceOf(GitRequestError)
    expect(error.message).toBe('worktree_changed')
    const failure = worktreeErrorOf(error)
    expect(failure).toMatchObject({ code: 'worktree_changed', httpStatus: 409, network: false })
    expect(failure.details.reason).toBe('token')
    expect(JSON.stringify(failure)).not.toContain(SERVER_TEXT)
    expect(JSON.stringify(failure)).not.toContain('managed')
  })

  it('403 stays a code (forbidden) the screen can keep', async () => {
    apiFake.on(STAGE, httpError(403, { ok: false, error: { code: 'forbidden', message: SERVER_TEXT } }))
    const failure = worktreeErrorOf(await stageWorktree(G, { all: true }, null).catch((e) => e))
    expect(failure).toMatchObject({ code: 'forbidden', httpStatus: 403 })
  })
})
