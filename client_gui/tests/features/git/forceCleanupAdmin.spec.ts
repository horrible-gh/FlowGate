import { beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { createGitSourceFake, gitStatus, pendingRow } from '@testkit/seed/features/git/gitSourceFake'
import {
  GROUP,
  PROJECT,
  callsOf,
  click,
  confirmDialog,
  countOf,
  dialogButtons,
  dialogMessage,
  q,
  qa,
  text,
} from '@testkit/seed/features/git/gitPanelScreen'
import { mountRecoveryPanel, ABORT_REASON, ADMIN_LIST_GROUP, forceCleanupSource, gateNode, rawRun, serveRuns, type RawRun } from '@testkit/seed/features/git/gitRecoveryRuns'
import { settle } from '@testkit/time/settle'

// The forced cleanup of a merge that git refuses to abort is for administrators only; the list of failed sessions too.
let runs: Record<string, RawRun>
let order: string[]

beforeEach(() => {
  order = []
  runs = { [GROUP]: rawRun('r1', [gateNode()]) }
  serveRuns(runs, order)
})

const posts = () => apiFake.requests.filter((request) => request.method === 'POST')

describe('forced cleanup and the failed-cleanup list are for administrators', () => {
  it("shows git's reason and the next step on the card for everyone, and the forced cleanup only to an administrator", async () => {
    const fake = forceCleanupSource(false)
    await mountRecoveryPanel(fake, { isAdmin: false })
    expect(text('git-conflict-abort-reason')).toBe(ABORT_REASON)
    expect(text('git-conflict-abort-next')).toBe('다시 눌러도 같습니다. 관리자에게 [강제 정리]를 요청하세요.')
    expect(q('git-conflict-force')).toBeNull()
    // Not an administrator: not even the list request is made.
    expect(countOf(fake, 'fetchAbortFailures')).toBe(0)
    expect(q('git-abort-failures')).toBeNull()
  })

  it('an administrator gets the forced cleanup, and the dialog says what is put back before anything is sent', async () => {
    const fake = forceCleanupSource(true)
    await mountRecoveryPanel(fake, { isAdmin: true })
    expect(text('git-conflict-abort-next')).toContain('[강제 정리]로 작업공간을 되돌릴 수 있습니다')
    await click('git-conflict-force', 6)
    expect(callsOf(fake, 'fetchForceCleanupPreview')).toContainEqual([GROUP, 7])
    expect(countOf(fake, 'forceCleanup')).toBe(0)
    expect(dialogButtons()).toEqual(['돌아가기', '강제 정리'])
    const message = dialogMessage()
    expect(message).toContain('feature_v0.2.0-57fd')
    expect(message).toContain('feature/v0.2.0 HEAD(81d1e0a9)')
    expect(message).toContain('해결 중이던 내용 2개는 사라집니다')
    expect(message).toContain('그룹 브랜치와 그 커밋, 원래 승인 기록은 그대로입니다')
    await confirmDialog(6)
    expect(callsOf(fake, 'forceCleanup')).toContainEqual([GROUP, 7])
    // The approval parked on the closed session is cancelled, as after an abort.
    expect(order).toContain('gate:cancel:r1')
    expect(posts()).toHaveLength(1)
  })

  it('the back button of the dialog sends nothing', async () => {
    const fake = forceCleanupSource(true)
    await mountRecoveryPanel(fake, { isAdmin: true })
    await click('git-conflict-force', 6)
    qa('.ui-confirm-actions button')[0]!.click()
    await settle(6)
    expect(countOf(fake, 'forceCleanup')).toBe(0)
    expect(posts()).toHaveLength(0)
  })

  it('no recorded failure means no forced cleanup, even for an administrator', async () => {
    const fake = createGitSourceFake(
      { status: gitStatus({ pending: [pendingRow()] }) },
      { fetchAbortFailures: async () => [] },
    )
    await mountRecoveryPanel(fake, { isAdmin: true })
    expect(q('git-conflict-force')).toBeNull()
    expect(q('git-abort-failures')).toBeNull()
  })

  it('lists the sessions marked as failed to clean up, for an administrator, with the reason and the forced cleanup', async () => {
    const fake = forceCleanupSource(true)
    await mountRecoveryPanel(fake, { isAdmin: true })
    expect(callsOf(fake, 'fetchAbortFailures')).toContainEqual([PROJECT])
    expect(qa('[data-test="git-abort-failure-item"]')).toHaveLength(1)
    expect(text('git-abort-failure-item')).toContain('451 · p.m.0031 → feature/v0.2.0')
    expect(text('git-abort-failure-reason')).toBe(ABORT_REASON)
    await click('git-abort-failure-force', 6)
    expect(callsOf(fake, 'fetchForceCleanupPreview')).toContainEqual([ADMIN_LIST_GROUP, 451])
    await confirmDialog(6)
    expect(callsOf(fake, 'forceCleanup')).toContainEqual([ADMIN_LIST_GROUP, 451])
  })
})
