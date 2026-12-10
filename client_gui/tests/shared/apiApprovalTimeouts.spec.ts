import { describe, expect, it } from 'vitest'
import { GIT_APPROVAL_TIMEOUT_MS } from '@shared/api'
import { probeTimeout } from '@testkit/seed/shared/timeoutProbe'
import { fakeClock } from '@testkit/time/fakeClock'

// A final approval that carries a git action runs the whole Git finalize inside the request, so only that request gets the
// Git finalize ceiling; a plain approval on the same path keeps the 30 second default. Each case sends the request to a
// server that never answers and checks, on the fake clock, that it is given up exactly at the limit.

const DEFAULT_LIMIT = 30_000
const GIT_LIMIT = 130_000
const ON_TIME = { giveUpBeforeLimit: false, giveUpAtLimit: true }
const APPROVE_URL = '/api/v1/documents/review_transitions/approve'

describe('the time limit of a final approval', () => {
  it('covers the whole Git budget of the server: fetch 120, fast-forward 30, merge 30 and push 120 seconds', () => {
    expect(GIT_APPROVAL_TIMEOUT_MS).toBeGreaterThan((120 + 30 + 30 + 120) * 1000)
  })

  it.each(['merge', 'merge_only', 'push', 'commit_push', 'stash'])(
    'gives an approval that carries the git action %s the Git finalize ceiling',
    async (action) => {
      const clock = fakeClock()
      const data = { doc_id: 'p.m.0001.0002-AC', comment: null, git_action: action }

      expect(await probeTimeout(clock, { method: 'post', url: APPROVE_URL, data }, GIT_APPROVAL_TIMEOUT_MS)).toEqual(ON_TIME)
    },
  )

  it.each([
    ['carries no git action', { doc_id: 'p.m.0001.0002-D', comment: null }],
    ['carries a null git action', { doc_id: 'p.m.0001.0002-AC', comment: null, git_action: null }],
    ['carries an empty git action', { doc_id: 'p.m.0001.0002-AC', comment: null, git_action: '' }],
  ])('keeps the 30 second default for an approval that %s', async (_case, data) => {
    const clock = fakeClock()

    expect(await probeTimeout(clock, { method: 'post', url: APPROVE_URL, data }, DEFAULT_LIMIT)).toEqual(ON_TIME)
  })

  it.each(['reject', 'mark_revised', 'approve_all'])('does not give the sibling transition %s the ceiling', async (transition) => {
    const clock = fakeClock()
    const url = `/api/v1/documents/review_transitions/${transition}`

    expect(await probeTimeout(clock, { method: 'post', url, data: { doc_id: 'x', git_action: 'merge' } }, DEFAULT_LIMIT))
      .toEqual(ON_TIME)
  })

  // The approval of a merge review publishes inside the request (every changed path checked, commit, push), so a ceiling
  // of 130 seconds abandoned approvals the server then went on to merge and push.
  it.each([
    '/api/v1/groups/flowgate.v02.0079/git/merge/27/approve',
    '/api/v1/projects/flowgate/git/merge/27/approve',
  ])('gives the merge review approval %s the Git finalize ceiling', async (url) => {
    const clock = fakeClock()
    const data = { attempt_id: 'a', review_fingerprint: 'fp' }

    expect(await probeTimeout(clock, { method: 'post', url, data }, GIT_APPROVAL_TIMEOUT_MS)).toEqual(ON_TIME)
  })

  it.each([
    '/api/v1/groups/flowgate.v02.0079/git/merge/27/reject',
    '/api/v1/groups/flowgate.v02.0079/git/merge/27/approve-preview',
  ])('keeps the other merge review route %s on the 130 second Git ceiling', async (url) => {
    const clock = fakeClock()

    expect(await probeTimeout(clock, { method: 'post', url, data: {} }, GIT_LIMIT)).toEqual(ON_TIME)
  })

  it('lets a limit set by the caller win over the ceiling of an approval', async () => {
    const clock = fakeClock()
    const data = { doc_id: 'x', git_action: 'merge' }

    expect(await probeTimeout(clock, { method: 'post', url: APPROVE_URL, data, timeout: 5_000 }, 5_000)).toEqual(ON_TIME)
  })
})
