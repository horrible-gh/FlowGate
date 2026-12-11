import { afterEach, describe, expect, it } from 'vitest'
import { createGitSession, type GitSession } from '@/features/git/gitSession'
import {
  GIT_GROUP_ID,
  GIT_PROJECT_ID,
  conflictSession,
  createGitSourceFake,
  gitError,
  gitStatus,
  manualSleep,
  pendingRow,
  reportConflictSession,
  resolvingRun,
} from '@testkit/seed/features/git/gitSourceFake'
import { settle } from '@testkit/time/settle'

// Git session rules on an in-memory source: header, group cards and conflict actions.

type Fake = ReturnType<typeof createGitSourceFake>

let session: GitSession | null = null

afterEach(() => {
  session?.dispose()
  session = null
})

const flush = () => settle(5)

// The arguments of every call of one source method, in call order.
const callsOf = (fake: Fake, method: string) => fake.calls.filter((call) => call.method === method).map((call) => call.args)

async function open(fake: Fake, opts: { sleep?: (ms: number) => Promise<void> } = {}) {
  session = createGitSession({ source: fake.source, sleep: opts.sleep ?? manualSleep().sleep, now: () => new Date('2026-10-07T01:02:03Z') })
  session.setContext(GIT_PROJECT_ID, { groupId: GIT_GROUP_ID, name: '인증 오류 조사' })
  await flush()
  return session
}

describe('header and nothing to do', () => {
  it('shows no card and no badge when there is nothing to do', async () => {
    const s = await open(createGitSourceFake())
    expect(s.groupCard.value).toBeNull()
    expect(s.dirtyView.value).toBeNull()
    expect(s.badge.value).toBeNull()
    expect(s.workBranch.value).toBe('flowgate_v02_0008')
    expect(s.state.status?.baseBranch).toBe('v0.2')
  })

  it('prefers the Flow branch and falls back to the group slot', async () => {
    const fake = createGitSourceFake()
    session = createGitSession({ source: fake.source, sleep: manualSleep().sleep })
    session.setContext(GIT_PROJECT_ID, { groupId: GIT_GROUP_ID, name: 'f', branch: 'flow-branch' })
    await flush()
    expect(session.workBranch.value).toBe('flow-branch')
  })

  it('reads an unreadable status as unreadable and hides every card', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow()] }) })
    fake.once('loadStatus', async () => {
      throw gitError(404, 'not_found')
    })
    const s = await open(fake)
    expect(s.state.statusError).toBe('unreadable')
    expect(s.groupCard.value).toBeNull()
  })
})

describe('group cards', () => {
  it('a conflict without review state is the conflict card with its files', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow()] }) })
    const s = await open(fake)
    expect(s.groupCard.value).toBe('conflict')
    expect(callsOf(fake, 'fetchConflicts')).toContainEqual([GIT_GROUP_ID, 7])
    expect(s.state.conflict?.files).toHaveLength(5)
    expect(s.badge.value).toEqual({ tone: 'danger', text: '!' })
  })

  it('only the active Flow group counts', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow({ groupId: 'p.m.0002' })] }) })
    const s = await open(fake)
    expect(s.groupCard.value).toBeNull()
  })

  it('a running resolve_conflict run wins over the review state', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow({ reviewState: 'resolved_pending_review' })] }), ai: resolvingRun })
    const s = await open(fake)
    expect(s.groupCard.value).toBe('ai')
    expect(s.badge.value).toEqual({ tone: 'progress', text: '…' })
    expect(callsOf(fake, 'fetchReview')).toEqual([])
  })

  it.each(['resolved_pending_review', 're_review', 'applying', 'reconciling'])('%s is the review card', async (state) => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow({ reviewState: state })] }) })
    const s = await open(fake)
    expect(s.groupCard.value).toBe('review')
    expect(callsOf(fake, 'fetchReview')).toContainEqual([GIT_GROUP_ID, 7])
    expect(callsOf(fake, 'fetchProviders')).toContainEqual([GIT_PROJECT_ID])
    expect(s.badge.value?.tone).toBe('danger')
  })

  it.each(['open', 'resolved'])('a TR revert conflict (%s) is not a review', async (state) => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow({ reviewState: state })] }) })
    const s = await open(fake)
    expect(s.groupCard.value).toBe('unsupported')
    expect(callsOf(fake, 'fetchReview')).toEqual([])
    expect(s.badge.value).toEqual({ tone: 'danger', text: '!' })
  })

  it('a TR revert conflict as git/status sends it today (review_state null) is told by the conflicts kind', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow({ reviewState: null })] }), conflicts: reportConflictSession() })
    const s = await open(fake)
    expect(s.groupCard.value).toBe('unsupported')
    expect(s.conflictActionable.value).toBe(false)
    expect(s.badge.value).toEqual({ tone: 'danger', text: '!' })
    expect(callsOf(fake, 'fetchReview')).toEqual([])
    await s.startAi()
    await s.abortMerge()
    s.openConflictWindow('충돌 해결')
    expect(callsOf(fake, 'startConflictAi')).toEqual([])
    expect(callsOf(fake, 'abortMerge')).toEqual([])
    expect(s.state.windows).toHaveLength(0)
  })

  it('no conflict action before the conflicts answer says which kind of session it is', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow()] }) })
    let release: () => void = () => undefined
    fake.once('fetchConflicts', () => new Promise((resolve) => (release = () => resolve(conflictSession()))))
    const s = await open(fake)
    expect(s.groupCard.value).toBe('conflict')
    expect(s.conflictActionable.value).toBe(false)
    await s.startAi()
    await s.abortMerge()
    expect(callsOf(fake, 'startConflictAi')).toEqual([])
    expect(callsOf(fake, 'abortMerge')).toEqual([])
    release()
    await flush()
    expect(s.conflictActionable.value).toBe(true)
  })

  it('a conflicts read that fails leaves the conflict actions off', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow()] }) })
    fake.once('fetchConflicts', async () => {
      throw gitError(500, 'internal')
    })
    const s = await open(fake)
    expect(s.groupCard.value).toBe('conflict')
    expect(s.conflictActionable.value).toBe(false)
  })
})

describe('conflict actions', () => {
  it('the AI resolve action starts a resolve_conflict run and moves to the AI card', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow()] }) })
    const s = await open(fake)
    fake.db.ai = resolvingRun
    await s.startAi()
    // no AI picked = the server's default chain (null goes to the source).
    expect(callsOf(fake, 'startConflictAi')).toContainEqual([GIT_GROUP_ID, 7, null])
    expect(s.groupCard.value).toBe('ai')
  })

  it('a 409 on start says a run is already going and re-reads', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow()] }) })
    fake.once('startConflictAi', async () => {
      throw gitError(409, 'run_active')
    })
    const s = await open(fake)
    const reads = callsOf(fake, 'loadStatus').length
    await s.startAi()
    expect(s.state.notices.conflict).toEqual({ code: 'ai_running' })
    expect(callsOf(fake, 'loadStatus')).toHaveLength(reads + 1)
  })

  it('abort calls the merge abort and the status is read again', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow()] }) })
    const s = await open(fake)
    fake.db.status = gitStatus({ pending: [pendingRow({ status: 'waiting', mergeId: null })] })
    await s.abortMerge()
    expect(callsOf(fake, 'abortMerge')).toContainEqual([GIT_GROUP_ID, 7])
    expect(s.groupCard.value).toBe('hold')
  })

  it('abort errors are shown by code; git_busy has its own text', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow()] }) })
    fake.once('abortMerge', async () => {
      throw gitError(409, 'git_busy')
    })
    const s = await open(fake)
    await s.abortMerge()
    expect(s.state.notices.conflict).toEqual({ code: 'git_busy' })
  })

  it('an unknown code is the generic failure with the code, never the server message', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow()] }) })
    fake.once('abortMerge', async () => {
      throw gitError(500, 'odd_code')
    })
    const s = await open(fake)
    await s.abortMerge()
    expect(s.state.notices.conflict).toEqual({ code: 'failed', params: { code: 'odd_code' } })
  })

  it('a 403 disables every action afterwards', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow()] }) })
    fake.once('abortMerge', async () => {
      throw gitError(403, 'forbidden')
    })
    const s = await open(fake)
    await s.abortMerge()
    expect(s.state.notices.conflict).toEqual({ code: 'forbidden' })
    expect(s.canAct.value).toBe(false)
  })

  it('stop cancels the run from GET active; the AI end re-reads the conflicts', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow()] }), ai: resolvingRun })
    const s = await open(fake)
    const conflictReads = callsOf(fake, 'fetchConflicts').length
    fake.db.ai = { active: false, runId: null, status: null, actionScope: null }
    await s.cancelAi()
    expect(callsOf(fake, 'cancelAiRun')).toContainEqual(['run-1'])
    expect(s.groupCard.value).toBe('conflict')
    expect(callsOf(fake, 'fetchConflicts').length).toBeGreaterThan(conflictReads)
  })

  it('polls while the AI card is up and stops when the run ends', async () => {
    const clock = manualSleep()
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow()] }), ai: resolvingRun })
    const s = await open(fake, { sleep: clock.sleep })
    expect(clock.pending).toBe(1)
    const reads = callsOf(fake, 'loadStatus').length
    clock.tick()
    await flush()
    expect(callsOf(fake, 'loadStatus')).toHaveLength(reads + 1)
    fake.db.ai = { active: false, runId: null, status: null, actionScope: null }
    clock.tick()
    await flush()
    expect(s.groupCard.value).toBe('conflict')
    expect(clock.pending).toBe(0)
  })

  it('keeps polling past 20 minutes for as long as the run lasts', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow()] }), ai: resolvingRun })
    let naps = 0
    // 600 × 2.5 s = 25 minutes; the run ends only then.
    const sleep = async () => {
      naps += 1
      if (naps === 600) fake.db.ai = { active: false, runId: null, status: null, actionScope: null }
    }
    const s = await open(fake, { sleep })
    await flush()
    expect(naps).toBe(600)
    expect(callsOf(fake, 'loadStatus').length).toBeGreaterThan(600)
    expect(s.groupCard.value).toBe('conflict')
  })
})
