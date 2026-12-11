import { describe, expect, it } from 'vitest'
import { normalizeActiveRuns } from '@/features/notifications/notificationApi'
import { activeRunsBody, liveRun } from '@testkit/seed/features/notifications/notificationReplies'

describe('normalizeActiveRuns', () => {
  it('normalizes live and paused contracts without restoring finished cards and keeps chain progress', () => {
    const rows = normalizeActiveRuns({
      runs: [{ ...liveRun, chain_id: 'chain', chain_docs_target: 9, chain_docs_reached: 5 }],
      paused: [...activeRunsBody.paused, { group_id: 'p.m.1' }],
    })
    expect(rows).toHaveLength(2)
    expect(rows[0]).toMatchObject({ target: 9, reached: 5, phase: 'running', provider: 'Provider' })
    expect(rows[1]).toMatchObject({ phase: 'paused', runId: null, reached: 1 })
    expect(normalizeActiveRuns({ runs: [{ ...liveRun, status: 'finished' }, {}] })).toEqual([])
  })
})
