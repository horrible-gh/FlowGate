import { afterEach, describe, expect, it } from 'vitest'
import { createGitSession, type GitSession } from '@/features/git/gitSession'
import {
  GIT_GROUP_ID,
  GIT_PROJECT_ID,
  createGitSourceFake,
  gitError,
  gitNetworkError,
  gitReview,
  gitStatus,
  manualSleep,
  pendingRow,
} from '@testkit/seed/features/git/gitSourceFake'
import { settle } from '@testkit/time/settle'

// Git session rules for the merge review, the apply on hold and a failed remote apply.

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

describe('merge review', () => {
  async function reviewSession(init: Parameters<typeof createGitSourceFake>[0] = {}) {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow({ reviewState: 'resolved_pending_review' })] }), ...init })
    const s = await open(fake)
    return { fake, s }
  }

  it('approve sends a UUID attempt id and the review fingerprint', async () => {
    const { fake, s } = await reviewSession()
    fake.db.status = gitStatus()
    await s.approve()
    const [gid, mid, attemptId, fingerprint] = callsOf(fake, 'approveReview')[0]
    expect([gid, mid, fingerprint]).toEqual([GIT_GROUP_ID, 7, 'fp-1'])
    expect(String(attemptId)).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/)
    expect(s.groupCard.value).toBeNull()
  })

  it('a network failure resends the same attempt id; any other answer gets a new one', async () => {
    const { fake, s } = await reviewSession()
    fake.once('approveReview', async () => {
      throw gitNetworkError()
    })
    await s.approve()
    expect(s.state.notices.review).toEqual({ code: 'network' })
    fake.once('approveReview', async () => ({ status: 're_review', reviewState: 're_review', reconciliationKind: 'push_rejected', errorCount: 0 }))
    await s.approve()
    const first = callsOf(fake, 'approveReview')[0][2]
    expect(callsOf(fake, 'approveReview')[1][2]).toBe(first)
    await s.approve()
    expect(callsOf(fake, 'approveReview')[2][2]).not.toBe(first)
  })

  it('re_review after a rejected push is not a remote apply failure record', async () => {
    const { fake, s } = await reviewSession()
    fake.once('approveReview', async () => ({ status: 're_review', reviewState: 're_review', reconciliationKind: 'push_rejected', errorCount: 0 }))
    fake.db.status = gitStatus({ pending: [pendingRow({ reviewState: 're_review' })] })
    fake.db.review = gitReview({ reviewState: 're_review', fingerprint: 'fp-2', reconciliationKind: 'push_rejected' })
    await s.approve()
    expect(s.state.pushFailure).toBeNull()
    expect(s.state.review?.fingerprint).toBe('fp-2')
    expect(s.groupCard.value).toBe('review')
  })

  it('an apply failure shows only the error count', async () => {
    const { fake, s } = await reviewSession()
    fake.once('approveReview', async () => ({ status: 'pre_commit_validation_failed', reviewState: 'resolved_pending_review', reconciliationKind: null, errorCount: 3 }))
    await s.approve()
    expect(s.state.notices.review).toEqual({ code: 'apply_failed', params: { n: 3 } })
  })

  it('stale_review re-reads the review and says the target changed', async () => {
    const { fake, s } = await reviewSession()
    fake.once('approveReview', async () => {
      throw gitError(409, 'stale_review')
    })
    const reads = callsOf(fake, 'fetchReview').length
    await s.approve()
    expect(s.state.notices.review).toEqual({ code: 'stale_review' })
    expect(callsOf(fake, 'fetchReview')).toHaveLength(reads + 1)
  })

  it('does not approve without can_approve', async () => {
    const { fake, s } = await reviewSession({ review: gitReview({ canApprove: false }) })
    await s.approve()
    expect(callsOf(fake, 'approveReview')).toEqual([])
  })

  it('reject sends the trimmed reason and the pinned default AI, then the AI card follows', async () => {
    const { fake, s } = await reviewSession()
    s.openReject(true)
    s.setRejectReason('  테스트를 지우면 안 됨  ')
    fake.db.ai = { active: true, runId: 'run-2', status: 'running', actionScope: 'resolve_conflict' }
    await s.reject()
    expect(callsOf(fake, 'rejectReview')).toContainEqual([GIT_GROUP_ID, 7, '테스트를 지우면 안 됨', 'opus'])
    expect(s.state.rejectOpen).toBe(false)
    expect(s.groupCard.value).toBe('ai')
  })

  it('reject validates the reason length on the client too', async () => {
    const { fake, s } = await reviewSession()
    s.setRejectReason('   ')
    await s.reject()
    s.setRejectReason('x'.repeat(4001))
    await s.reject()
    expect(callsOf(fake, 'rejectReview')).toEqual([])
    expect(s.state.notices.review).toEqual({ code: 'invalid_reason' })
  })

  it.each([
    ['no default', { providerIds: ['opus'], defaultProviderId: null }],
    ['a default outside the list', { providerIds: ['opus'], defaultProviderId: 'gone' }],
  ])('has no reject AI with %s (never the first one)', async (_label, providers) => {
    const { fake, s } = await reviewSession({ providers })
    expect(s.defaultProviderId.value).toBeNull()
    s.setRejectReason('reason')
    await s.reject()
    expect(callsOf(fake, 'rejectReview')).toEqual([])
  })

  it('polls while the review is applying', async () => {
    const clock = manualSleep()
    const fake = createGitSourceFake({
      status: gitStatus({ pending: [pendingRow({ reviewState: 'applying' })] }),
      review: gitReview({ reviewState: 'applying', canApprove: false, canReject: false }),
    })
    await open(fake, { sleep: clock.sleep })
    expect(clock.pending).toBe(1)
  })

  it('keeps polling a long reconciling past 20 minutes until it ends', async () => {
    const fake = createGitSourceFake({
      status: gitStatus({ pending: [pendingRow({ reviewState: 'reconciling' })] }),
      review: gitReview({ reviewState: 'reconciling', canApprove: false, canReject: false }),
    })
    let naps = 0
    const sleep = async () => {
      naps += 1
      if (naps === 700) {
        fake.db.status = gitStatus({ pending: [pendingRow({ reviewState: 'resolved_pending_review' })] })
        fake.db.review = gitReview()
      }
    }
    const s = await open(fake, { sleep })
    await flush()
    expect(naps).toBe(700)
    expect(s.groupCard.value).toBe('review')
    expect(s.state.review?.reviewState).toBe('resolved_pending_review')
  })
})

describe('apply on hold', () => {
  it('stage 1: method unknown, apply blocked, project default never used', async () => {
    const fake = createGitSourceFake({ status: gitStatus({ pending: [pendingRow({ status: 'waiting', mergeId: null })] }) })
    const s = await open(fake)
    expect(s.holdView.value).toMatchObject({ stage: 1, action: null, targetBranch: 'v0.2', blockReason: 'stage1' })
    await s.applyNow()
    expect(callsOf(fake, 'finalize')).toEqual([])
    expect(s.badge.value).toEqual({ tone: 'count', text: '1' })
  })

  it('stage 2 without a plan: undecided and blocked', async () => {
    const fake = createGitSourceFake({
      status: gitStatus({ pending: [pendingRow({ status: 'waiting', mergeId: null, plan: { action: null, targetBranch: null } })] }),
    })
    const s = await open(fake)
    expect(s.holdView.value).toMatchObject({ stage: 2, action: null, blockReason: 'no_plan' })
  })

  it('stage 2 with a plan sends the planned action and target explicitly', async () => {
    const fake = createGitSourceFake({
      status: gitStatus({ pending: [pendingRow({ status: 'waiting', mergeId: null, plan: { action: 'merge', targetBranch: 'main' } })] }),
    })
    const s = await open(fake)
    expect(s.holdView.value).toMatchObject({ stage: 2, action: 'merge', targetBranch: 'main', blockReason: null })
    await s.applyNow()
    expect(callsOf(fake, 'finalize')).toContainEqual([GIT_GROUP_ID, 'merge', 'main'])
  })

  it('stage 2 push sends no target branch', async () => {
    const fake = createGitSourceFake({
      status: gitStatus({ pending: [pendingRow({ status: 'waiting', mergeId: null, plan: { action: 'push', targetBranch: 'main' } })] }),
    })
    const s = await open(fake)
    await s.applyNow()
    expect(callsOf(fake, 'finalize')).toContainEqual([GIT_GROUP_ID, 'push', null])
  })

  it('final_approval_bound keeps apply off even with a plan', async () => {
    const fake = createGitSourceFake({
      status: gitStatus({
        pending: [pendingRow({ status: 'waiting', mergeId: null, finalApprovalBound: true, plan: { action: 'merge', targetBranch: null } })],
      }),
    })
    const s = await open(fake)
    expect(s.holdView.value?.blockReason).toBe('final_approval_bound')
  })
})

describe('remote apply failure', () => {
  async function failing() {
    const fake = createGitSourceFake({
      status: gitStatus({ pending: [pendingRow({ status: 'waiting', mergeId: null, plan: { action: 'merge', targetBranch: 'main' } })] }),
    })
    fake.once('finalize', async () => {
      throw gitError(500, 'push_rejected')
    })
    const s = await open(fake)
    await s.applyNow()
    return { fake, s }
  }

  it('push_rejected records the request, code, status and time', async () => {
    const { s } = await failing()
    expect(s.state.pushFailure).toEqual({
      request: { kind: 'finalize', groupId: GIT_GROUP_ID, action: 'merge', targetBranch: 'main' },
      code: 'push_rejected',
      httpStatus: 500,
      at: '2026-10-07T01:02:03.000Z',
      target: 'main',
    })
    expect(s.badge.value).toEqual({ tone: 'danger', text: '!' })
  })

  it('the retry action resends the recorded request as it was, even after the plan changed', async () => {
    const { fake, s } = await failing()
    fake.db.status = gitStatus({ pending: [pendingRow({ status: 'waiting', mergeId: null, plan: { action: 'push', targetBranch: null } })] })
    await s.refresh()
    await s.retryApply()
    expect(callsOf(fake, 'finalize').at(-1)).toEqual([GIT_GROUP_ID, 'merge', 'main'])
    expect(s.state.pushFailure).toBeNull()
  })

  it('another push_rejected keeps the record with a new time; another error keeps it with a notice', async () => {
    const { fake, s } = await failing()
    fake.once('finalize', async () => {
      throw gitError(409, 'git_busy')
    })
    await s.retryApply()
    expect(s.state.pushFailure?.code).toBe('push_rejected')
    expect(s.state.notices.push).toEqual({ code: 'git_busy' })
  })

  it('the record is project scoped: a Flow switch keeps it, a project switch drops it', async () => {
    const { s } = await failing()
    s.setContext(GIT_PROJECT_ID, { groupId: 'p.m.0002', name: 'other' })
    await flush()
    expect(s.state.pushFailure).not.toBeNull()
    s.setContext('q', null)
    await flush()
    expect(s.state.pushFailure).toBeNull()
  })
})
