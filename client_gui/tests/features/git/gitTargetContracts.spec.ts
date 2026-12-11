import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { checkApprove } from '@/features/document/api/check'
import { createGitSession, type GitSession } from '@/features/git/gitSession'
import { createGitWorktreeSession, type GitWorktreeSession } from '@/features/git/gitWorktreeSession'
import { createHttpGitSource } from '@/features/git/gitSource'
import {
  GIT_GROUP_ID,
  GIT_PROJECT_ID,
  type SourceCall,
  createGitSourceFake,
  gitError,
  gitStatus,
  manualSleep,
  pendingRow,
  resolvingRun,
} from '@testkit/seed/features/git/gitSourceFake'
import { createWorktreeSourceFake } from '@testkit/seed/features/git/worktreeSourceFake'
import { manualMergeView, mergeResultRow, mergeResults, worktreeStatus } from '@testkit/seed/features/git/worktreeData'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'

// Deliberately different project, display, merge and planned targets: the display read of the work base never
// changes the targets a merge, a Diff, a Fetch, a push or an approval sends.

const G = GIT_GROUP_ID
const P = GIT_PROJECT_ID
const FLOW = { groupId: G, name: 'A' }
const DISPLAY = 'feature/v0.2.0'
const DEFAULT = 'release/e8'
const CHOSEN = 'release/chosen'
const PLAN = 'release/finalize'
const MANUAL_MERGE = `/api/v1/groups/${G}/git/manual-merge`
const FINALIZE = `/api/v1/groups/${G}/git/finalize`
const MERGE_RESULT_PUSH = `/api/v1/groups/${G}/git/merge-result/push`
const PROJECT_PUSH = `/api/v1/projects/${P}/git/push`
const APPROVE = '/api/v1/documents/review_transitions/approve'
const MERGE_DONE = { status: 'merged', target_branch: CHOSEN, merge_id: 11, merge_commit: 'a'.repeat(40) }

// A server refusal the way the HTTP layer receives it.
const refusal = (status: number, code: string) => httpError(status, { ok: false, error: { code, message: 'server text never shown' } })

let sessions: Array<{ git: GitSession; wt: GitWorktreeSession }> = []

beforeEach(() => {
  setActivePinia(createPinia())
  apiFake.on(
    `GET ${MANUAL_MERGE}`,
    apiFake.ok({
      ok: true,
      result: {
        can_merge: true,
        default_target: DEFAULT,
        targets: [DEFAULT, CHOSEN].map((name) => ({ name, kind: 'local', eligible: true, blocked_reason: null, is_work_base: name === DEFAULT })),
        ahead_of_target: 1,
        merge_needed: true,
      },
    }),
  )
  apiFake.on(`POST ${MANUAL_MERGE}`, apiFake.ok({ ok: true, result: MERGE_DONE }))
  apiFake.on(`POST ${APPROVE}`, apiFake.ok({ approval: { approved: true } }))
  apiFake.on(`POST ${FINALIZE}`, apiFake.ok({ ok: true, result: MERGE_DONE }))
  apiFake.on(`POST ${MERGE_RESULT_PUSH}`, apiFake.ok({ ok: true, result: MERGE_DONE }))
  apiFake.on(`POST ${PROJECT_PUSH}`, apiFake.ok({ ok: true, result: MERGE_DONE }))
})

afterEach(() => {
  sessions.forEach((t) => {
    t.wt.dispose()
    t.git.dispose()
  })
  sessions = []
})

const flush = () => settle(5)
// The arguments of every call of one source method, in call order.
const callsOf = (fake: { calls: SourceCall[] }, method: string) => fake.calls.filter((call) => call.method === method).map((call) => call.args)
const countOf = (fake: { calls: SourceCall[] }, method: string) => callsOf(fake, method).length
// The requests of one method, as [path, body] pairs, in order.
const sent = (method: string) => apiFake.requests.filter((request) => request.method === method).map((request) => [request.path, request.body])
// The query objects of every GET of one path, in order.
const reads = (path: string) => apiFake.requests.filter((request) => request.method === 'GET' && request.path === path).map((request) => request.query)

function setup(pending: ReturnType<typeof pendingRow>[] = []) {
  const http = createHttpGitSource()
  const wt = createWorktreeSourceFake(
    {
      workBase: { workBaseRef: DISPLAY, effectiveWorkBaseRef: DISPLAY },
      merge: manualMergeView({
        defaultTarget: DEFAULT,
        targets: [DEFAULT, CHOSEN].map((name) => ({ name, kind: 'local', eligible: true, blockedReason: null, isWorkBase: name === DEFAULT })),
      }),
      results: mergeResults({ results: [mergeResultRow({ target: { targetBranch: CHOSEN, isProjectBase: false } })] }),
    },
    {
      loadManualMerge: http.worktree!.loadManualMerge,
      manualMerge: http.worktree!.manualMerge,
      pushMergeResult: http.worktree!.pushMergeResult,
    },
  )
  const fake = createGitSourceFake({ status: gitStatus({ baseBranch: 'main', pending }) }, {
    worktree: wt.source,
    finalize: http.finalize,
    push: http.push,
  })
  const clock = manualSleep()
  const git = createGitSession({ source: fake.source, sleep: clock.sleep })
  const session = createGitWorktreeSession({ git, source: fake.source })
  sessions.push({ git, wt: session })
  return { wt, fake, git, session, clock }
}
type T = ReturnType<typeof setup>

async function open(t: T) {
  t.git.setContext(P, FLOW)
  await flush()
}

async function changeDisplay(t: T) {
  t.wt.db.workBase = { effectiveWorkBaseRef: 'display/changed' }
  await t.session.refreshWorkBase()
  expect(t.session.state.workBase).toBe('display/changed')
  expect(t.git.state.status?.baseBranch).toBe('main')
}

describe('target contracts across a display reread', () => {
  it.each([false, true])('the default and the user choice survive a display reread; the merge sends the chosen target with push=%s', async (push) => {
    const t = setup()
    await open(t)
    expect(t.session.state.workBase).toBe(DISPLAY)
    expect(t.session.state.merge?.defaultTarget).toBe(DEFAULT)
    expect(t.session.state.mergeTarget).toBe(DEFAULT)
    expect(reads(MANUAL_MERGE)).toContainEqual({})
    t.session.setMergeTarget(CHOSEN)
    await flush()
    expect(reads(MANUAL_MERGE).at(-1)).toEqual({ target: CHOSEN })
    t.session.setPushAfterMerge(push)
    const confirmation = t.session.mergeSnapshot()!
    expect(confirmation).toMatchObject({ target: CHOSEN, push })
    await changeDisplay(t)
    expect(t.session.state.mergeTarget).toBe(CHOSEN)
    expect(t.session.mergeSnapshot()).toEqual(confirmation)
    await t.session.merge(confirmation)
    await flush()
    expect(sent('POST')).toEqual([[MANUAL_MERGE, { target_branch: CHOSEN, push }]])
  })

  it('Diff, Fetch and recorded-result Push keep their own targets and add no display reads', async () => {
    const t = setup()
    await open(t)
    t.session.setMergeTarget(CHOSEN)
    await flush()
    await changeDisplay(t)
    const before = countOf(t.wt, 'loadWorkBase')
    t.session.toggleApply()
    t.session.toggleInfo('diff')
    await flush()
    expect(callsOf(t.wt, 'loadTargetChanges').at(-1)).toEqual([P, G, CHOSEN])
    await t.session.fetchRemote()
    await flush()
    expect(callsOf(t.wt, 'fetchRefs')).toContainEqual([P, G])
    expect(t.session.state.mergeTarget).toBe(CHOSEN)
    const confirmation = t.session.pushSnapshot()!
    expect(confirmation).toMatchObject({ target: CHOSEN, mergeId: 11 })
    await t.session.pushResult(confirmation)
    await flush()
    expect(sent('POST')).toContainEqual([MERGE_RESULT_PUSH, { merge_id: 11, merge_commit: 'a'.repeat(40) }])
    expect(countOf(t.wt, 'loadWorkBase')).toBe(before)
  })

  it.each(['merge', 'merge_only', 'push'] as const)('planned finalize action %s keeps its explicit target contract', async (action) => {
    const t = setup([pendingRow({ status: 'waiting', mergeId: null, plan: { action, targetBranch: PLAN } })])
    await open(t)
    await changeDisplay(t)
    expect(t.git.holdView.value?.targetBranch).toBe(PLAN)
    await t.git.applyNow()
    await flush()
    expect(sent('POST')).toEqual([[FINALIZE, action === 'push' ? { action } : { action, git_target_branch: PLAN }]])
  })

  it('project Push transport retains main before and after the display base changes', async () => {
    apiFake.on(`POST ${PROJECT_PUSH}`, refusal(500, 'push_rejected'), apiFake.ok({ ok: true, result: MERGE_DONE }))
    const t = setup()
    await open(t)
    await expect(t.fake.source.push(P, 'main')).rejects.toBeDefined()
    await changeDisplay(t)
    await t.fake.source.push(P, 'main')
    await flush()
    expect(sent('POST')).toEqual([
      [PROJECT_PUSH, { branch: 'main' }],
      [PROJECT_PUSH, { branch: 'main' }],
    ])
    expect(t.session.projectGit.value?.baseBranch).toBe('main')
  })

  it('a rejected finalize retries the stored planned target after a display change', async () => {
    apiFake.on(`POST ${FINALIZE}`, refusal(500, 'push_rejected'), apiFake.ok({ ok: true, result: MERGE_DONE }))
    const t = setup([pendingRow({ status: 'waiting', mergeId: null, plan: { action: 'merge', targetBranch: PLAN } })])
    await open(t)
    await t.git.applyNow()
    await flush()
    expect(t.git.state.pushFailure?.request).toMatchObject({ kind: 'finalize', targetBranch: PLAN })
    await changeDisplay(t)
    await t.git.retryApply()
    await flush()
    const body = { action: 'merge', git_target_branch: PLAN }
    expect(sent('POST')).toEqual([
      [FINALIZE, body],
      [FINALIZE, body],
    ])
  })

  it.each(['merge', 'merge_only', 'wait'] as const)('confirmation-card approval %s keeps the server-owned target payload', async (choice) => {
    const t = setup()
    await open(t)
    await changeDisplay(t)
    const docId = `${G}.0012-AC`
    await checkApprove({ docId, choice })
    expect(sent('POST')).toEqual([
      [APPROVE, choice === 'wait' ? { doc_id: docId, comment: null } : { doc_id: docId, comment: null, git_action: choice }],
    ])
  })
})

describe('polling and write ordering', () => {
  it('project polling and changed status fingerprints never trigger another display read', async () => {
    const t = setup([pendingRow()])
    t.fake.db.ai = resolvingRun
    await open(t)
    expect(t.clock.pending).toBeGreaterThan(0)
    const initial = countOf(t.fake, 'loadStatus')
    const e1 = countOf(t.wt, 'loadStatus')
    t.clock.tick()
    await flush()
    expect(countOf(t.fake, 'loadStatus')).toBeGreaterThan(initial)
    t.fake.db.status = gitStatus({ baseBranch: 'main', pending: [pendingRow({ mergeId: 8 })] })
    t.clock.tick()
    await flush()
    expect(countOf(t.wt, 'loadStatus')).toBeGreaterThan(e1)
    t.session.refresh()
    await flush()
    expect(countOf(t.wt, 'loadWorkBase')).toBe(1)
    t.wt.once('loadWorkBase', async () => {
      throw gitError(404, 'not_found')
    })
    await t.session.refreshWorkBase()
    for (let n = 0; n < 5; n++) {
      t.clock.tick()
      await flush()
    }
    expect(countOf(t.wt, 'loadWorkBase')).toBe(2)
    expect(t.session.state.workBaseLoad).toBe('error')
  })

  it('display reread during a stage write leaves queuing and status ordering intact', async () => {
    const t = setup()
    await open(t)
    const old = deferred<ReturnType<typeof worktreeStatus>>()
    t.wt.once('loadStatus', () => old.promise)
    t.session.refresh()
    await flush()
    const stage = deferred<Awaited<ReturnType<typeof t.wt.source.stage>>>()
    t.wt.once('stage', () => stage.promise)
    const writing = t.session.stagePath('src/a.ts')
    expect(t.session.state.busy).toBe('stage')
    const e1 = countOf(t.wt, 'loadStatus')
    t.session.refresh()
    await flush()
    await changeDisplay(t)
    expect(t.session.state.busy).toBe('stage')
    expect(countOf(t.wt, 'loadStatus')).toBe(e1)
    t.wt.db.status = worktreeStatus({ worktreeToken: 'wt-new', indexToken: 'ix-new' })
    stage.resolve({
      applied: ['src/a.ts'],
      appliedHiddenCount: 0,
      skipped: { managed: 0, hidden: 0, excludedNew: 0, unsupported: 0 },
      status: t.wt.db.status,
      statusError: null,
    })
    await writing
    await flush()
    expect(countOf(t.wt, 'loadStatus')).toBe(e1 + 1)
    old.resolve(worktreeStatus({ worktreeToken: 'wt-stale' }))
    await flush()
    expect(t.session.state.status?.worktreeToken).toBe('wt-new')
    expect(t.session.state.workBase).toBe('display/changed')
  })
})
