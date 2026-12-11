import { describe, expect, it } from 'vitest'
import { qaOpenItems } from '@/features/document/api/qa'
import { countLabel, notificationCounts } from '@/features/notifications/notificationCounts'
import { apiFake } from '@testkit/network/apiFake'

describe('complete project question snapshot and actionable counts', () => {
  it.each([0, 51, 120])('uses all %s questions, not feed document totals or history counts', async (count) => {
    const items = Array.from({ length: count }, (_, seq) => ({ doc_id: `p.m.${seq}.0001-T`, seq, title: 'Stored question', type_code: 'T' }))
    apiFake.on('GET /api/v1/q', apiFake.ok({ items, total: 3, badge_count: 999 }))

    const rows = await qaOpenItems('p')

    expect(apiFake.requests.at(-1)).toMatchObject({ method: 'GET', path: '/api/v1/q', query: { project_id: 'p' } })
    expect(rows).toEqual(items)
    const counts = notificationCounts([], rows)
    expect(counts).toEqual({ runs: 0, questions: count, bell: count })
    expect(countLabel(counts.bell)).toBe(count === 0 ? '' : count > 99 ? '99+' : String(count))
  })

  it('counts execution only while keeping waiting items in the bell', () => {
    const runs = ['running', 'queued_capacity', 'retrieving', 'paused', 'starting'].map((phase) => ({ key: phase, phase })) as never
    expect(notificationCounts(runs, null)).toEqual({ runs: 1, questions: null, bell: 5 })
    expect(countLabel(null)).toBe('')
    expect(countLabel(99)).toBe('99')
    expect(countLabel(100)).toBe('99+')
  })
})
