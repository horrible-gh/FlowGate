import { beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { forbidden } from '@testkit/network/httpErrors'
import { callsOf, click, confirmDialog, dialogMessage, GROUP, q, text } from '@testkit/seed/features/git/gitPanelScreen'
import {
  ADMIN_LIST_GROUP as OTHER,
  forceCleanupSource,
  gateNode,
  rawRun,
  serveRuns,
  type RawRun,
  mountRecoveryPanel,
} from '@testkit/seed/features/git/gitRecoveryRuns'

// A failed session of another group in the list: its approval is cancelled in that group's own run, and its card is the one shown.
let runs: Record<string, RawRun>
let order: string[]

const posts = () => apiFake.requests.filter((request) => request.method === 'POST')

beforeEach(() => {
  order = []
  runs = { [GROUP]: rawRun('r1', [gateNode()]) }
  serveRuns(runs, order)
})

/** The list item's forced cleanup on a panel whose own conflict is a different one (merge 7 of the shown group). */
async function openOtherDialog(overrides = {}) {
  const fake = forceCleanupSource(true, overrides)
  await mountRecoveryPanel(fake, { isAdmin: true })
  await click('git-abort-failure-force', 6)
  expect(callsOf(fake, 'fetchForceCleanupPreview')).toContainEqual([OTHER, 451])
  return fake
}

describe('a session of another group in the list', () => {
  beforeEach(() => {
    runs[OTHER] = rawRun('r9', [gateNode()])
  })

  it("reads that group's run, cancels the approval parked there, and leads to its check card", async () => {
    const fake = await openOtherDialog()
    // The dialog promises the cancel only because that group's approval was found.
    expect(dialogMessage()).toContain('이 승인도 취소합니다')
    expect(apiFake.requests.some((request) => request.method === 'GET' && request.path === `/api/v1/flows/${OTHER}/runs/current`)).toBe(true)
    expect(posts()).toHaveLength(0)
    await confirmDialog(6)
    expect(callsOf(fake, 'forceCleanup')).toContainEqual([OTHER, 451])
    // The other group's decision is cancelled in its own run (r9), not in the shown Flow's (r1).
    expect(posts().map((request) => request.path)).toEqual(['/api/v1/runs/r9/nodes/g1/gate-decisions/d1/cancel'])
    expect(posts()[0]!.body).toEqual({ request_id: expect.any(String), expected_decision_version: 7 })
    expect(order).toEqual(['gate:cancel:r9'])
    expect(text('git-abort-failure-done-text')).toContain('이전 승인을 취소했습니다')
    expect(text('git-abort-failure-done-text')).toContain('확인 카드에서 [승인]')
    const seen: unknown[] = []
    window.addEventListener('fg:select_gate_node', (event) => seen.push((event as CustomEvent).detail))
    await click('git-abort-failure-open-card', 6)
    expect(seen).toEqual([{ flowId: OTHER, nodeKey: 'g1' }])
  })

  it('a group with no approval parked on it: the dialog and the result say so, and nothing is cancelled', async () => {
    runs[OTHER] = rawRun('r9', [])
    const fake = await openOtherDialog()
    expect(dialogMessage()).not.toContain('이 승인도 취소합니다')
    expect(dialogMessage()).toContain('취소할 승인은 없습니다')
    await confirmDialog(6)
    expect(callsOf(fake, 'forceCleanup')).toContainEqual([OTHER, 451])
    expect(posts()).toHaveLength(0)
    expect(text('git-abort-failure-done-text')).toContain('취소할 승인은 없었습니다')
    expect(q('git-abort-failure-open-card')).toBeNull()
  })

  it('a run that cannot be read promises no cancel, and the result names the button that still does it', async () => {
    apiFake.on(`GET /api/v1/flows/${OTHER}/runs/current`, forbidden())
    const fake = await openOtherDialog()
    expect(dialogMessage()).not.toContain('이 승인도 취소합니다')
    expect(dialogMessage()).toContain('확인하지 못했습니다')
    await confirmDialog(6)
    expect(callsOf(fake, 'forceCleanup')).toContainEqual([OTHER, 451])
    expect(posts()).toHaveLength(0)
    expect(text('git-abort-failure-done-text')).toContain('[이 승인 취소]')
  })

  it('a refused cancel after the cleanup says the session is closed but the approval stays, and where to cancel it', async () => {
    const fake = await openOtherDialog()
    // After the cleanup the server no longer lets that decision be cancelled from here.
    runs[OTHER] = rawRun('r9', [gateNode({ cancelable: false, error_code: 'gate_decision_not_cancelable' })])
    await confirmDialog(6)
    expect(callsOf(fake, 'forceCleanup')).toContainEqual([OTHER, 451])
    expect(posts()).toHaveLength(0)
    const done = text('git-abort-failure-done-text')
    expect(done).toContain('이전 승인을 취소하지 못했습니다(gate_decision_not_cancelable)')
    expect(done).toContain('[이 승인 취소]')
    expect(q('git-abort-failure-open-card')).not.toBeNull()
  })
})

describe('the shown group own conflict with no approval parked', () => {
  it('does not promise a cancel either', async () => {
    runs[GROUP] = rawRun('r1', [])
    const fake = forceCleanupSource(true)
    await mountRecoveryPanel(fake, { isAdmin: true })
    await click('git-conflict-force', 6)
    expect(dialogMessage()).not.toContain('이 승인도 취소합니다')
    expect(dialogMessage()).toContain('취소할 승인은 없습니다')
    await confirmDialog(6)
    expect(callsOf(fake, 'forceCleanup')).toContainEqual([GROUP, 7])
    expect(posts()).toHaveLength(0)
  })
})
