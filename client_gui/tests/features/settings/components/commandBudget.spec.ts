import { describe, expect, it } from 'vitest'
import { amountText, budgetBar, concurrencyState, gb, limitTotal, overBudget, parseAmount, queueRows, queueTime } from '@/features/settings/components/commandBudget'
import { queueItem } from '@testkit/seed/features/settings/views/commandLimitsReplies'

describe('commandBudget bar arithmetic', () => {
  it('limit total is the sum of RAM times concurrency; a total over the budget runs past the budget mark', () => {
    expect(limitTotal([{ ram_mb: 3072, concurrency: 2 }, { ram_mb: 3072, concurrency: 2 }, { ram_mb: 2048, concurrency: 2 }])).toBe(16384)
    expect(budgetBar(16384, 16384, 0)).toMatchObject({ fitPct: 100, overPct: 0, budgetPct: 100, overMb: 0 })
    const over = budgetBar(16384, 20480, 4096)
    expect(over.overMb).toBe(4096)
    expect(over.budgetPct).toBe(80)
    expect(over.fitPct).toBe(80)
    expect(over.overPct).toBe(20)
    expect(over.heldPct).toBe(20)
  })

  it('GB has one decimal; concurrency 0 and 1 have names', () => {
    expect(gb(3072)).toBe('3')
    expect(gb(2662.4)).toBe('2.6')
    expect([concurrencyState(0), concurrencyState(1), concurrencyState(2)]).toEqual(['off', 'one', null])
  })
})

describe('commandBudget unknown budget, refused lines, amounts in a unit', () => {
  it('an unknown budget draws the limit total alone: no mark, nothing over', () => {
    expect(budgetBar(null, 16384, 4096)).toEqual({ fitPct: 100, overPct: 0, budgetPct: null, heldPct: 25, overMb: 0 })
  })

  it('a line is refused only when it may run and one command needs more than a known budget', () => {
    expect(overBudget({ ram_mb: 20480, concurrency: 1 }, 16384)).toBe(true)
    expect(overBudget({ ram_mb: 16384, concurrency: 1 }, 16384)).toBe(false)
    expect(overBudget({ ram_mb: 20480, concurrency: 0 }, 16384)).toBe(false)
    expect(overBudget({ ram_mb: 20480, concurrency: 2 }, null)).toBe(false)
  })

  it('the same amount reads in another unit; a typed decimal counts only when it is a whole MiB', () => {
    expect(amountText(512, 1024)).toBe('0.5')
    expect(amountText(500, 1024)).toBe('0.49')
    expect(parseAmount('0.5', 1024)).toBe(512)
    expect(parseAmount('2', 1024)).toBe(2048)
    expect(parseAmount('0.3', 1024)).toBeNull()
    expect(parseAmount('1.5', 1)).toBeNull()
    expect(parseAmount('abc', 1)).toBeNull()
  })
})

describe('queueRows one list from the lines', () => {
  it('merges every line oldest first; no time goes last; a repeated request shows once', () => {
    const a = queueItem('a', 'ai', 'queued', '2026-12-03T14:30:05+09:00')
    const b = queueItem('b', 'card', 'running', '2026-12-03T14:30:01+09:00', '2026-12-03T14:30:02+09:00')
    const c = queueItem('c', 'test', 'queued', null)
    const d = queueItem('d', 'selfcheck', 'queued', '2026-12-03T14:29:59+09:00')
    const rows = queueRows([
      { queue: { waiting: [a], running: [] } },
      { queue: { waiting: [c], running: [b] } },
      { queue: { waiting: [d, a], running: [] } },
      {},
    ])
    expect(rows.map((r) => r.request_id)).toEqual(['d', 'b', 'a', 'c'])
  })

  it('a time is shown as month-day and clock; none is empty', () => {
    expect(queueTime(null)).toBe('')
    expect(queueTime('2026-12-03T14:30:05+09:00')).toMatch(/^12-0[23] \d\d:\d\d:05$/)
    expect(queueTime('not a time')).toBe('not a time')
  })
})
