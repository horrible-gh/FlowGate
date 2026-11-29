// F81 (0035-T 할 일 3): a run keeps its #number when new runs come, also past the 30 runs the test view keeps.
import { describe, expect, it } from 'vitest'
import { TEST_SPEC_HISTORY_CAP, testSpecRunNumbers } from '@/features/designer/inspector/features/testSpec/testSpecModel'
import { reportRunNumber } from '@/features/designer/inspector/features/testSpec/windows/reportWindowModel'

const run = (n: number) => ({ runId: `r${n}`, createdAt: `2026-11-01T00:00:${String(n).padStart(2, '0')}Z`, startedAt: null })
/** Runs `from`..`to`, newest first (the server's order). */
const listed = (from: number, to: number) => Array.from({ length: to - from + 1 }, (_, i) => run(to - i))
/** Every run id 1..`to`, oldest first (the document read's whole history, reversed). */
const order = (to: number) => Array.from({ length: to }, (_, i) => `r${i + 1}`)

describe('run numbers', () => {
  it('a list shorter than the cap is every run: creation order, and a new run does not move the earlier ones', () => {
    expect(testSpecRunNumbers(listed(1, 3)).get('r2')).toBe(2)
    expect(testSpecRunNumbers(listed(1, 4)).get('r2')).toBe(2)
    expect(testSpecRunNumbers(listed(1, 4)).get('r4')).toBe(4)
  })

  it('the 31st run: with the whole order the second run stays #2 on the card (and the model helper reportRunNumber, which no window draws today, agrees)', () => {
    expect(TEST_SPEC_HISTORY_CAP).toBe(30)
    expect(testSpecRunNumbers(listed(1, 30), order(30)).get('r2')).toBe(2)
    const after = listed(2, 31)
    expect(after).toHaveLength(30)
    expect(testSpecRunNumbers(after, order(31)).get('r2')).toBe(2)
    expect(testSpecRunNumbers(after, order(31)).get('r31')).toBe(31)
    expect(reportRunNumber(after, 'r2', order(31))).toBe(2)
  })

  it('a full list without the whole order (or with an order missing a listed run) gets no number, never a shifted one', () => {
    expect(testSpecRunNumbers(listed(2, 31)).size).toBe(0)
    expect(testSpecRunNumbers(listed(2, 31), order(30)).size).toBe(0)
    expect(reportRunNumber(listed(2, 31), 'r2')).toBeNull()
  })
})
